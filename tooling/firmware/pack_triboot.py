#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pure-Python Android v4 tri-boot selector image packer, verifier, and unpacker.

Wraps the stock HyperOS ARM64 Linux kernel (`ANDROID!` v4 boot image) with the
bare-metal `sheng-selector` (`PIANO-UEFI-SEL1`) and `BootShim + SILICIUM_UEFI.fd`
payload so `boot_a` cold-boots persistently into macOS 27.3, Debian Linux, or HyperOS.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import struct
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import RepoError, sha256_bytes

PAGE = 4096
V4_HEADER_SIZE = 1584
META_MAGIC = b"PIANO-UEFI-SEL1\0"
SEL_TAG = b"PIANO-SW-SEL-V1\0"
SELECTOR_ARGS = b"bootmonitor.bootmode=recovery\0bootmonitor.bootmode=poweroff_cg\0"
SELECTOR_STACK = 8192
BRANCH_RANGE = 1 << 27
ABL_KERNEL_BASE = 0xA8010000
KERNEL_RESERVED_END = 0xA8000000 + (256 << 20)
STOCK_PARTITION = 100663296  # 96 MiB boot_a/boot_b on Xiaomi Pad 6S Pro (sheng)
UNSIGNED_LIMIT = STOCK_PARTITION - (1 << 20)
SELECTOR_LIMIT = 65536


def align(n: int, a: int = PAGE) -> int:
    return (n + a - 1) // a * a


def avb_orig_size(data: bytes) -> int:
    if len(data) < 64:
        return len(data)
    f = data[-64:]
    if f[:4] != b"AVBf":
        return len(data)
    _, _, orig, vb_off, vb_size = struct.unpack_from(">IIQQQ", f, 4)
    if not (0 < orig <= vb_off and vb_off + vb_size <= len(data) - 64):
        raise RepoError("Malformed AVB footer on boot image")
    return orig


def read_v4_boot(data: bytes) -> dict:
    if len(data) < PAGE or data[:8] != b"ANDROID!":
        raise RepoError("Not a valid ANDROID! boot image")
    kernel_size, ramdisk_size, os_version, header_size = struct.unpack_from("<4I", data, 8)
    version = struct.unpack_from("<I", data, 40)[0]
    if version != 4 or header_size != V4_HEADER_SIZE:
        raise RepoError(f"Expected Android boot header v4 ({V4_HEADER_SIZE} B), got v{version} ({header_size} B)")
    sig_size = struct.unpack_from("<I", data, V4_HEADER_SIZE - 4)[0]
    ramdisk_offset = PAGE + align(kernel_size)
    end = ramdisk_offset + align(ramdisk_size) + align(sig_size)
    if end > len(data):
        raise RepoError(f"Boot image truncated: need {end} B, have {len(data)} B")
    return {
        "header": bytearray(data[:header_size]),
        "kernel": data[PAGE : PAGE + kernel_size],
        "ramdisk": data[ramdisk_offset : ramdisk_offset + ramdisk_size],
        "ramdisk_offset": ramdisk_offset,
        "ramdisk_size": ramdisk_size,
        "sig_size": sig_size,
        "os_version": os_version,
        "kernel_size": kernel_size,
    }


def wrap_v4_selector(kernel: bytes, selector: bytes, uefi: bytes, ramdisk_size: int) -> tuple[bytes, dict]:
    if len(kernel) < 64 or kernel[:2] != b"MZ" or kernel[56:60] != b"ARMd":
        raise RepoError("Stock kernel is not an ARM64 Linux Image (missing MZ / ARMd)")
    code1, _, image_size, flags = struct.unpack_from("<IQQQ", kernel, 4)
    if (code1 >> 26) != 0b000101:
        raise RepoError(f"Stock kernel second instruction {code1:#x} is not an unconditional AArch64 B branch")
    imm = code1 & 0x3FFFFFF
    if imm & 0x2000000:
        imm -= 0x4000000
    target_off = 4 + imm * 4
    if not (64 <= target_off <= len(kernel) - 4):
        raise RepoError(f"Stock kernel branch target {target_off:#x} out of kernel bounds")
    if image_size < len(kernel) or (flags & 1):
        raise RepoError("Unsupported stock kernel image_size or big-endian flags")
    if META_MAGIC in kernel:
        raise RepoError("Input kernel already contains PIANO-UEFI-SEL1 metadata")

    if not (SELECTOR_STACK < len(selector) <= SELECTOR_LIMIT) or (len(selector) % 4) != 0:
        raise RepoError(f"Invalid selector binary size: {len(selector)}")
    m = selector.find(META_MAGIC)
    if m < 0 or selector.find(META_MAGIC, m + 1) >= 0:
        raise RepoError("Selector must contain exactly one PIANO-UEFI-SEL1 metadata block")
    if selector[m + 80 : m + 96] != SEL_TAG:
        raise RepoError("Selector version tag mismatch (expected PIANO-SW-SEL-V1)")
    if any(selector[m + 16 : m + 80]):
        raise RepoError("Selector metadata fields must be zeroed prior to packing")
    args_end = m + 96 + len(SELECTOR_ARGS)
    stack = align(args_end, 16)
    if (m % 16) != 0 or stack + SELECTOR_STACK > len(selector):
        raise RepoError("Selector stack alignment or size out of range")
    if selector[m + 96 : args_end] != SELECTOR_ARGS or any(selector[stack : stack + SELECTOR_STACK]):
        raise RepoError("Selector bootmode args or uninitialized stack check failed")

    sel_off = align(image_size)
    uefi_off = align(sel_off + len(selector), 0x10000)
    end = uefi_off + len(uefi)
    total = align(end)
    if sel_off - 4 >= BRANCH_RANGE:
        raise RepoError(f"Selector offset {sel_off:#x} exceeds +/-128 MiB ARM64 B branch range")
    if ABL_KERNEL_BASE + total > KERNEL_RESERVED_END:
        raise RepoError(f"Combined image end {ABL_KERNEL_BASE + total:#x} exceeds ABL 256 MiB window")
    if PAGE + total + align(ramdisk_size) > UNSIGNED_LIMIT:
        raise RepoError("Combined boot image exceeds 95 MiB unsigned partition ceiling")

    out = bytearray(end)
    out[: len(kernel)] = kernel
    out[sel_off : sel_off + len(selector)] = selector
    out[uefi_off:end] = uefi
    struct.pack_into(
        "<QIIQQQQQQ",
        out,
        sel_off + m + 16,
        sel_off,
        code1,
        image_size & 0xFFFFFFFF,
        image_size,
        uefi_off,
        len(uefi),
        len(kernel),
        0,
        0,
    )
    struct.pack_into("<I", out, 4, 0x14000000 | ((sel_off - 4) // 4))
    struct.pack_into("<Q", out, 16, total)

    # Mandatory lossless round-trip check: stock kernel must be byte-for-byte recoverable.
    check = bytearray(out[: len(kernel)])
    struct.pack_into("<I", check, 4, code1)
    struct.pack_into("<Q", check, 16, image_size)
    if bytes(check) != kernel:
        raise RepoError("Internal error: stock kernel round-trip recovery check failed")

    return bytes(out), {
        "selector_offset": sel_off,
        "uefi_offset": uefi_off,
        "uefi_size": len(uefi),
        "image_size_old": image_size,
        "image_size_new": total,
        "kernel_size_old": len(kernel),
        "kernel_size_new": len(out),
    }


def pack_triboot_image(stock_boot: bytes, selector: bytes, uefi_payload: bytes) -> tuple[bytes, dict]:
    orig_sz = avb_orig_size(stock_boot)
    boot = read_v4_boot(stock_boot[:orig_sz])
    wrapped_k, lay = wrap_v4_selector(boot["kernel"], selector, uefi_payload, boot["ramdisk_size"])
    h = bytearray(boot["header"])
    struct.pack_into("<I", h, 8, len(wrapped_k))
    struct.pack_into("<I", h, 1580, 0)  # clear v4 boot signature size
    ramdisk_tail = b""
    if boot["ramdisk_size"] > 0:
        ramdisk_tail = boot["ramdisk"] + b"\0" * (align(boot["ramdisk_size"]) - boot["ramdisk_size"])
    combined = (
        bytes(h)
        + b"\0" * (PAGE - len(h))
        + wrapped_k
        + b"\0" * (align(len(wrapped_k)) - len(wrapped_k))
        + ramdisk_tail
    )
    lay["total_bytes"] = len(combined)
    lay["sha256"] = sha256_bytes(combined)
    return combined, lay


def verify_triboot_image(combined: bytes) -> dict:
    boot = read_v4_boot(combined)
    k = boot["kernel"]
    if len(combined) > STOCK_PARTITION:
        raise RepoError(f"Combined boot.img ({len(combined)} B) exceeds stock 96 MiB partition ({STOCK_PARTITION} B)")
    if len(k) < 64 or k[:2] != b"MZ" or k[56:60] != b"ARMd":
        raise RepoError("Wrapped kernel missing MZ/ARMd header")
    branch_insn, _, image_size, _ = struct.unpack_from("<IQQQ", k, 4)
    if (branch_insn >> 26) != 0b000101:
        raise RepoError(f"Wrapped kernel instruction 1 is not B imm26: {branch_insn:#x}")
    m = k.find(META_MAGIC)
    if m < 0:
        raise RepoError("Combined kernel missing PIANO-UEFI-SEL1 metadata")
    if k[m + 80 : m + 96] != SEL_TAG:
        raise RepoError("Combined kernel selector tag mismatch")
    sel_off, orig_code1, img_lo, orig_img_sz, uefi_off, uefi_sz, k_orig_sz, _, _ = struct.unpack_from(
        "<QIIQQQQQQ", k, m + 16
    )
    expected_branch = 0x14000000 | ((sel_off - 4) // 4)
    if branch_insn != expected_branch:
        raise RepoError(f"Branch instruction mismatch: got {branch_insn:#x}, expected {expected_branch:#x}")
    if (orig_img_sz & 0xFFFFFFFF) != img_lo:
        raise RepoError("Inconsistent orig image_size_lo")
    if uefi_off < sel_off or uefi_off + uefi_sz > len(k):
        raise RepoError(f"UEFI span {uefi_off:#x}+{uefi_sz:#x} exceeds kernel size {len(k):#x}")
    return {
        "total_bytes": len(combined),
        "kernel_bytes": len(k),
        "selector_offset": sel_off,
        "uefi_offset": uefi_off,
        "uefi_size": uefi_sz,
        "image_size": image_size,
        "orig_image_size": orig_img_sz,
        "orig_kernel_size": k_orig_sz,
        "orig_code1": orig_code1,
        "meta_offset": m,
    }


def unpack_stock_boot_image(combined: bytes) -> bytes:
    """Losslessly recover the original stock kernel + header from a wrapped tri-boot image."""
    meta = verify_triboot_image(combined)
    boot = read_v4_boot(combined)
    k = bytearray(boot["kernel"][: meta["orig_kernel_size"]])
    struct.pack_into("<I", k, 4, meta["orig_code1"])
    struct.pack_into("<Q", k, 16, meta["orig_image_size"])
    h = bytearray(boot["header"])
    struct.pack_into("<I", h, 8, len(k))
    ramdisk_tail = b""
    if boot["ramdisk_size"] > 0:
        ramdisk_tail = boot["ramdisk"] + b"\0" * (align(boot["ramdisk_size"]) - boot["ramdisk_size"])
    return bytes(h) + b"\0" * (PAGE - len(h)) + bytes(k) + b"\0" * (align(len(k)) - len(k)) + ramdisk_tail


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_pack = sub.add_parser("pack", help="Pack stock boot.img + selector.bin + UEFI payload into triboot image")
    p_pack.add_argument("--stock-boot", type=Path, required=True)
    p_pack.add_argument("--selector", type=Path, required=True)
    p_pack.add_argument("--uefi-payload", type=Path, required=True, help="BootShim + SILICIUM_UEFI.fd binary")
    p_pack.add_argument("-o", "--output", type=Path, required=True)

    p_ver = sub.add_parser("verify", help="Verify a packed triboot boot.img")
    p_ver.add_argument("image", type=Path)

    p_unp = sub.add_parser("unpack", help="Recover stock boot.img (header+kernel) from a triboot image")
    p_unp.add_argument("image", type=Path)
    p_unp.add_argument("-o", "--output", type=Path, required=True)

    args = ap.parse_args(argv)
    if args.cmd == "pack":
        out, info = pack_triboot_image(
            args.stock_boot.read_bytes(),
            args.selector.read_bytes(),
            args.uefi_payload.read_bytes(),
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(out)
        print(f"PACKED {args.output}: {info}")
    elif args.cmd == "verify":
        info = verify_triboot_image(args.image.read_bytes())
        print(f"VERIFIED {args.image}: {info}")
    elif args.cmd == "unpack":
        stock = unpack_stock_boot_image(args.image.read_bytes())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(stock)
        print(f"UNPACKED stock image ({len(stock)} bytes) -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
