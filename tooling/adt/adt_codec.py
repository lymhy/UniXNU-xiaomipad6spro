# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pure-Python Apple Device Tree (ADT) binary codec, validator, and identity updater.

Follows the UniXNU / XNU binary ADT wire layout (`<II` node header + `<32sI` property
records aligned to 4-byte boundaries) and implements bit-for-bit identical FNV-1a
Wi-Fi MAC derivation to `UniXNU-sheng/package/ShengEthernet.cpp` (`radioAddress`).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import struct
import sys
from typing import Iterable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import RepoError


FNV1A_64_OFFSET = 0xCBF29CE484222325
FNV1A_64_PRIME = 0x100000001B3
ADT_TEMPLATE_BIT = 0x80000000


def derive_wifi_mac_from_ecid(ecid: int) -> bytes:
    """Derive 6-byte locally administered unicast MAC matching ShengEthernet.cpp.

    Matches `radioAddress()` in `UniXNU-sheng/package/ShengEthernet.cpp`:
      - Hash the 8 little-endian bytes of `/chosen/unique-chip-id` (`uint64_t`)
        using 64-bit FNV-1a (`0xcbf29ce484222325`, prime `0x100000001b3`).
      - Extract the 6 least-significant bytes of `h` in little-endian byte order.
      - Set bit 1 (locally administered) and clear bit 0 (unicast): `(m[0] & 0xfe) | 0x02`.
    """
    if ecid <= 0 or ecid > 0xFFFFFFFFFFFFFFFF:
        raise RepoError(f"Invalid 64-bit unique-chip-id (ECID): {ecid:#x}")
    h = FNV1A_64_OFFSET
    for i in range(8):
        h = ((h ^ ((ecid >> (8 * i)) & 0xFF)) * FNV1A_64_PRIME) & 0xFFFFFFFFFFFFFFFF
    m = bytearray((h >> (8 * i)) & 0xFF for i in range(6))
    m[0] = (m[0] & 0xFE) | 0x02
    return bytes(m)


@dataclass
class AdtProperty:
    name: str
    data: bytes
    template: bool = False


@dataclass
class AdtNode:
    properties: list[AdtProperty] = field(default_factory=list)
    children: list[AdtNode] = field(default_factory=list)

    @property
    def name(self) -> str:
        raw = self.get_prop("name")
        if raw is None:
            return ""
        return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")

    def get_prop(self, key: str) -> bytes | None:
        for prop in self.properties:
            if prop.name == key:
                return prop.data
        return None

    def set_prop(self, key: str, data: bytes, *, template: bool = False) -> None:
        encoded_key = key.encode("utf-8")
        if len(encoded_key) > 31:
            raise RepoError(f"ADT property name exceeds 31 bytes: {key}")
        for prop in self.properties:
            if prop.name == key:
                prop.data = data
                prop.template = template
                return
        self.properties.append(AdtProperty(key, data, template=template))

    def child(self, name: str) -> AdtNode | None:
        for ch in self.children:
            if ch.name == name:
                return ch
        return None

    def ensure_child(self, name: str) -> AdtNode:
        existing = self.child(name)
        if existing is not None:
            return existing
        node = AdtNode(properties=[AdtProperty("name", name.encode("utf-8") + b"\0")])
        self.children.append(node)
        return node


def _parse_node(blob: memoryview, offset: int) -> tuple[AdtNode, int]:
    if offset + 8 > len(blob):
        raise RepoError(f"Truncated ADT node header at offset {offset}")
    prop_count, child_count = struct.unpack_from("<II", blob, offset)
    cursor = offset + 8
    props: list[AdtProperty] = []
    for _ in range(prop_count):
        if cursor + 36 > len(blob):
            raise RepoError(f"Truncated ADT property header at offset {cursor}")
        raw_name, raw_len = struct.unpack_from("<32sI", blob, cursor)
        cursor += 36
        template = bool(raw_len & ADT_TEMPLATE_BIT)
        length = raw_len & ~ADT_TEMPLATE_BIT
        padded = (length + 3) & ~3
        if cursor + padded > len(blob):
            raise RepoError(f"Truncated ADT property payload at offset {cursor} (need {padded})")
        name = raw_name.split(b"\0", 1)[0].decode("utf-8")
        data = bytes(blob[cursor : cursor + length])
        props.append(AdtProperty(name=name, data=data, template=template))
        cursor += padded
    children: list[AdtNode] = []
    for _ in range(child_count):
        child_node, cursor = _parse_node(blob, cursor)
        children.append(child_node)
    return AdtNode(properties=props, children=children), cursor


def parse_adt(blob: bytes) -> AdtNode:
    root, end = _parse_node(memoryview(blob), 0)
    if end != len(blob):
        raise RepoError(f"Trailing bytes after ADT root: parsed {end} of {len(blob)} bytes")
    return root


def serialize_adt(node: AdtNode) -> bytes:
    out = bytearray()
    out += struct.pack("<II", len(node.properties), len(node.children))
    for prop in node.properties:
        raw_name = prop.name.encode("utf-8")
        if len(raw_name) > 31:
            raise RepoError(f"ADT property name exceeds 31 bytes: {prop.name}")
        raw_len = len(prop.data) | (ADT_TEMPLATE_BIT if prop.template else 0)
        out += struct.pack("<32sI", raw_name, raw_len)
        out += prop.data
        pad = (-len(prop.data)) % 4
        if pad:
            out += b"\0" * pad
    for ch in node.children:
        out += serialize_adt(ch)
    return bytes(out)


def find_node(root: AdtNode, path: str) -> AdtNode | None:
    clean = path.strip("/")
    if not clean:
        return root
    cur = root
    for seg in clean.split("/"):
        cur = cur.child(seg)  # type: ignore[assignment]
        if cur is None:
            return None
    return cur


def ensure_node(root: AdtNode, path: str) -> AdtNode:
    clean = path.strip("/")
    if not clean:
        return root
    cur = root
    for seg in clean.split("/"):
        cur = cur.ensure_child(seg)
    return cur


def _decode_cstr(raw: bytes | None) -> str | None:
    if raw is None:
        return None
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def make_minimal_adt() -> AdtNode:
    """Create a minimal empty ADT tree for unit tests and synthetic fixtures."""
    root = AdtNode(properties=[AdtProperty("name", b"device-tree\0")])
    root.ensure_child("product")
    root.ensure_child("chosen")
    root.ensure_child("defaults")
    return root


def inspect_adt_identity(root: AdtNode) -> dict[str, object]:
    product = find_node(root, "/product")
    chosen = find_node(root, "/chosen")
    defaults = find_node(root, "/defaults")

    ecid_raw = chosen.get_prop("unique-chip-id") if chosen else None
    ecid = struct.unpack("<Q", ecid_raw[:8])[0] if ecid_raw and len(ecid_raw) >= 8 else None

    chip_raw = chosen.get_prop("chip-id") if chosen else None
    chip_id = struct.unpack("<I", chip_raw[:4])[0] if chip_raw and len(chip_raw) >= 4 else None

    mac_raw = chosen.get_prop("mac-address-wifi0") if chosen else None
    wifi_mac = mac_raw.hex() if mac_raw is not None else None
    expected_mac = derive_wifi_mac_from_ecid(ecid).hex() if ecid else None

    maxvnodes_raw = defaults.get_prop("kern.maxvnodes") if defaults else None
    maxvnodes = struct.unpack("<I", maxvnodes_raw[:4])[0] if maxvnodes_raw and len(maxvnodes_raw) >= 4 else None

    syscfg_raw = chosen.get_prop("syscfg-v2-data") if chosen else None

    return {
        "serial_number": _decode_cstr(root.get_prop("serial-number")),
        "mlb_serial": _decode_cstr(root.get_prop("mlb-serial-number")),
        "model": _decode_cstr(root.get_prop("model")),
        "product_name": _decode_cstr(product.get_prop("product-name")) if product else None,
        "product_description": _decode_cstr(product.get_prop("product-description")) if product else None,
        "product_soc_name": _decode_cstr(product.get_prop("product-soc-name")) if product else None,
        "unique_chip_id": f"0x{ecid:016x}" if ecid is not None else None,
        "chip_id": f"0x{chip_id:x}" if chip_id is not None else None,
        "mac_address_wifi0": wifi_mac,
        "expected_wifi_mac_from_ecid": expected_mac,
        "wifi_mac_matches_ecid": (wifi_mac is not None and expected_mac is not None and wifi_mac == expected_mac),
        "system_uuid": _decode_cstr(chosen.get_prop("system-uuid")) if chosen else None,
        "syscfg_v2_data": syscfg_raw.hex() if syscfg_raw is not None else None,
        "kern_maxvnodes": maxvnodes,
    }


def apply_identity_to_adt(root: AdtNode, resolved: dict) -> AdtNode:
    """Apply resolved compile-time identity and RAM-tier metadata to an ADT tree in-place."""
    ident = resolved["identity"]
    ram = resolved["ram"]

    root.set_prop("serial-number", ident["serial_number"].encode("ascii") + b"\0")
    if ident.get("mlb_serial"):
        root.set_prop("mlb-serial-number", ident["mlb_serial"].encode("ascii") + b"\0")

    product = ensure_node(root, "/product")
    product.set_prop("product-name", ident["product_name"].encode("utf-8") + b"\0")
    product.set_prop("product-description", ident["product_description"].encode("utf-8") + b"\0")
    product.set_prop("product-soc-name", ident["product_soc_name"].encode("utf-8") + b"\0")

    chosen = ensure_node(root, "/chosen")
    ecid_int = int(ident["unique_chip_id"], 16)
    chip_int = int(ident["chip_id"], 16)
    chosen.set_prop("unique-chip-id", struct.pack("<Q", ecid_int))
    chosen.set_prop("chip-id", struct.pack("<I", chip_int))
    chosen.set_prop("mac-address-wifi0", bytes.fromhex(ident["wifi_mac_hex"]))
    if ident.get("syscfg_v2_data"):
        chosen.set_prop("syscfg-v2-data", bytes.fromhex(ident["syscfg_v2_data"]))
    if ident.get("platform_uuid"):
        chosen.set_prop("system-uuid", ident["platform_uuid"].upper().encode("ascii") + b"\0")

    defaults = ensure_node(root, "/defaults")
    defaults.set_prop("kern.maxvnodes", struct.pack("<I", int(ram["kern_maxvnodes"])))
    defaults.set_prop("vmm-present", struct.pack("<I", 1))
    return root


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or update ADT device identity")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_ins = sub.add_parser("inspect", help="Inspect identity properties in an ADT binary")
    p_ins.add_argument("adt", type=Path)
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.cmd == "inspect":
        import json

        tree = parse_adt(args.adt.read_bytes())
        print(json.dumps(inspect_adt_identity(tree), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
