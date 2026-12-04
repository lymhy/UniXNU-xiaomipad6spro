#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""7-gate automated verifier before RAM boot or boot_a deployment."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.adt.adt_codec import inspect_adt_identity, parse_adt
from tooling.common import RepoError, load_toml, sha256_file
from tooling.config.resolve_profile import resolve_profile
from tooling.firmware.build_uefi import verify_fvmain_build
from tooling.firmware.pack_triboot import verify_triboot_image

BOOT_IMG_MAX_BYTES = 202_375_168


def check_unixnu_toml_safety(toml_path: Path, resolved: dict) -> None:
    doc = load_toml(toml_path)
    entries = doc.get("entry", [])
    if not entries:
        raise RepoError(f"{toml_path}: no [[entry]] entries found")
    first = entries[0]
    args_str = str(first.get("args", ""))
    if "data-reset=" in args_str:
        raise RepoError(f"FATAL: default entry {first.get('id')!r} contains data-reset=!")
    args_len = len(args_str.encode("utf-8"))
    if args_len >= 1000:
        raise RepoError(f"Default entry boot-args length ({args_len} B) >= 1000 B limit")
    if resolved["macos"].get("platform_sleep", False) is False and "platform-sleep=1" in args_str.split():
        raise RepoError("Default entry contains forbidden platform-sleep=1")


def check_adt_matches_resolved(adt_path: Path, resolved: dict) -> dict[str, object]:
    ident = resolved["identity"]
    ram = resolved["ram"]
    info = inspect_adt_identity(parse_adt(adt_path.read_bytes()))
    if info["serial_number"] != ident["serial_number"]:
        raise RepoError(f"ADT serial-number {info['serial_number']!r} != {ident['serial_number']!r}")
    if info["unique_chip_id"] != ident["unique_chip_id"]:
        raise RepoError(f"ADT unique-chip-id {info['unique_chip_id']!r} != {ident['unique_chip_id']!r}")
    if info["mac_address_wifi0"] != ident["wifi_mac_hex"]:
        raise RepoError(f"ADT mac-address-wifi0 {info['mac_address_wifi0']!r} != {ident['wifi_mac_hex']!r}")
    if ident["wifi_mac_source"] == "auto-fnv1a" and not info["wifi_mac_matches_ecid"]:
        raise RepoError("ADT mac-address-wifi0 does not match FNV-1a(unique-chip-id)")
    if info["kern_maxvnodes"] != int(ram["kern_maxvnodes"]):
        raise RepoError(f"ADT kern.maxvnodes {info['kern_maxvnodes']} != {ram['kern_maxvnodes']}")
    return info


def run_all_gates(
    *,
    resolved: dict,
    boot_img: Path | None = None,
    payload_img: Path | None = None,
    esp_root: Path | None = None,
    gpu_addon: Path | None = None,
    trust_cache: Path | None = None,
    adt_path: Path | None = None,
    uefi_dir: Path | None = None,
    root_layout_h: Path | None = None,
    triboot: bool = False,
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []

    # Gate 1: boot.img header + size + optional triboot selector trailer
    if boot_img is not None:
        raw = boot_img.read_bytes()
        if raw[:8] != b"ANDROID!" or len(raw) > BOOT_IMG_MAX_BYTES:
            raise RepoError(f"Gate 1 FAIL: bad boot.img header or size ({len(raw)} B)")
        if triboot:
            tmeta = verify_triboot_image(raw)
            results.append({"gate": "Gate 1 (boot.img + triboot)", "status": "PASS", "detail": f"bytes={len(raw)} sel={tmeta['selector_offset']:#x}"})
        else:
            results.append({"gate": "Gate 1 (boot.img)", "status": "PASS", "detail": f"bytes={len(raw)} sha256={sha256_file(boot_img)[:16]}"})

    # Gate 2: dual/tri-boot root layout label check
    if root_layout_h is not None and resolved["storage"]["mode"] in ("dualboot", "triboot"):
        want = resolved["storage"]["macos_part_label"]
        txt = root_layout_h.read_text(encoding="utf-8")
        if f'wanted[] = "{want}"' not in txt:
            raise RepoError(f"Gate 2 FAIL: {root_layout_h} does not target partition {want!r}")
        results.append({"gate": "Gate 2 (RootLayout)", "status": "PASS", "detail": f"targets {want!r}"})

    # Gates 3-6 via ESP root OR FAT payload_img
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        resolved_toml = adt_file = gpu_in = tc_in = None
        if esp_root is not None:
            uni = esp_root / "EFI/UniXNU"
            resolved_toml = uni / "unixnu.toml"
            adt_file = adt_path or (uni / "Payloads/kernel.macho.adt")
            gpu_in = uni / "Payloads/kernel.macho.gpuaddon"
            tc_in = uni / "Payloads/kernel.macho.trustcache"
        elif payload_img is not None and shutil.which("mcopy"):
            resolved_toml, adt_file, gpu_in, tc_in = td / "unixnu.toml", td / "adt", td / "gpu", td / "tc"
            for fat_p, out_p in (
                ("::/EFI/UniXNU/unixnu.toml", resolved_toml),
                ("::/EFI/UniXNU/Payloads/kernel.macho.adt", adt_file),
                ("::/EFI/UniXNU/Payloads/kernel.macho.gpuaddon", gpu_in),
                ("::/EFI/UniXNU/Payloads/kernel.macho.trustcache", tc_in),
            ):
                subprocess.run(["mcopy", "-i", str(payload_img), fat_p, str(out_p)], check=True)
        elif adt_path is not None:
            adt_file = adt_path

        if resolved_toml is not None and resolved_toml.is_file():
            check_unixnu_toml_safety(resolved_toml, resolved)
            results.append({"gate": "Gate 3 (unixnu.toml)", "status": "PASS", "detail": "no data-reset=, args < 1000 B"})

        if gpu_addon is not None and gpu_in is not None and gpu_in.is_file():
            if sha256_file(gpu_addon) != sha256_file(gpu_in):
                raise RepoError("Gate 4 FAIL: gpuaddon SHA-256 mismatch")
            results.append({"gate": "Gate 4 (gpuaddon)", "status": "PASS", "detail": sha256_file(gpu_in)[:16]})

        if trust_cache is not None and tc_in is not None and tc_in.is_file():
            if sha256_file(trust_cache) != sha256_file(tc_in):
                raise RepoError("Gate 5 FAIL: trustcache SHA-256 mismatch")
            results.append({"gate": "Gate 5 (trustcache)", "status": "PASS", "detail": sha256_file(tc_in)[:16]})

        if adt_file is not None and adt_file.is_file():
            adt_meta = check_adt_matches_resolved(adt_file, resolved)
            results.append({
                "gate": "Gate 6 (ADT identity)",
                "status": "PASS",
                "detail": f"sn={adt_meta['serial_number']} ecid={adt_meta['unique_chip_id']} mac={adt_meta['mac_address_wifi0']}",
            })

    # Gate 7: FVMAIN DXE verification
    if uefi_dir is not None:
        v = verify_fvmain_build(
            uefi_dir,
            cover_keyboard=resolved["bootmenu"]["enable_cover_keyboard"],
            boot_guard_disabled=resolved["firmware"]["disable_boot_guard"],
        )
        results.append({"gate": "Gate 7 (FVMAIN DXEs)", "status": "PASS", "detail": f"fd_sha256={v['sha256'][:16]}"})

    if not results:
        raise RepoError("No verification inputs supplied")
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--boot-img", type=Path, default=None)
    ap.add_argument("--triboot", action="store_true")
    ap.add_argument("--payload-img", type=Path, default=None)
    ap.add_argument("--esp-root", type=Path, default=None)
    ap.add_argument("--gpu-addon", type=Path, default=None)
    ap.add_argument("--trust-cache", type=Path, default=None)
    ap.add_argument("--adt", type=Path, default=None)
    ap.add_argument("--uefi", type=Path, default=None)
    ap.add_argument("--root-layout-h", type=Path, default=None)
    args = ap.parse_args(argv)
    resolved = resolve_profile(config_path=args.config)
    rows = run_all_gates(
        resolved=resolved,
        boot_img=args.boot_img,
        payload_img=args.payload_img,
        esp_root=args.esp_root,
        gpu_addon=args.gpu_addon,
        trust_cache=args.trust_cache,
        adt_path=args.adt,
        uefi_dir=args.uefi,
        root_layout_h=args.root_layout_h,
        triboot=args.triboot,
    )
    for r in rows:
        print(f"[{r['status']}] {r['gate']}: {r['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
