#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Unit tests for Android v4 tri-boot selector packing, verification, and lossless unpack."""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tooling.firmware.pack_triboot import (
    META_MAGIC,
    PAGE,
    SELECTOR_ARGS,
    SELECTOR_STACK,
    SEL_TAG,
    V4_HEADER_SIZE,
    align,
    pack_triboot_image,
    unpack_stock_boot_image,
    verify_triboot_image,
)


def make_synthetic_stock_boot() -> bytes:
    """Build a synthetic ANDROID! v4 image containing an ARM64 Linux kernel Image."""
    ksize = 0x4000
    kernel = bytearray(ksize)
    kernel[:2] = b"MZ"
    # Second instruction: unconditional ARM64 branch B +0x100 (imm = 64 -> 4 + 256 = 0x104)
    struct.pack_into("<IQQQ", kernel, 4, 0x14000040, 0x200000, ksize, 0)
    kernel[56:60] = b"ARMd"
    kernel[0x104:0x108] = b"\xc0\x03\x5f\xd6"  # RET

    hdr = bytearray(PAGE)
    hdr[:8] = b"ANDROID!"
    struct.pack_into("<4I", hdr, 8, len(kernel), 0, 0x1C000123, V4_HEADER_SIZE)
    struct.pack_into("<I", hdr, 40, 4)  # boot header v4
    struct.pack_into("<I", hdr, V4_HEADER_SIZE - 4, 256)  # original AVB sig_size
    sig_page = b"\x55" * PAGE  # page-aligned v4 boot signature payload
    return bytes(hdr) + bytes(kernel) + sig_page


def make_synthetic_selector() -> bytes:
    """Construct a synthetic PIANO-UEFI-SEL1 binary blob matching firmware/selector/selector.c."""
    buf = bytearray(0x3000)
    struct.pack_into("<I", buf, 0, 0xD503201F)
    meta_off = 0x40
    buf[meta_off : meta_off + len(META_MAGIC)] = META_MAGIC
    buf[meta_off + 80 : meta_off + 96] = SEL_TAG
    args_off = meta_off + 96
    buf[args_off : args_off + len(SELECTOR_ARGS)] = SELECTOR_ARGS
    stack_off = align(args_off + len(SELECTOR_ARGS), 16)
    end_sz = align(stack_off + SELECTOR_STACK + 16, 16)
    return bytes(buf[:end_sz])


class PackTribootTests(unittest.TestCase):
    def test_pack_verify_and_lossless_unpack(self) -> None:
        stock_boot = make_synthetic_stock_boot()
        selector = make_synthetic_selector()
        uefi = b"SHIM" + b"\xAB" * 8188

        combined, info = pack_triboot_image(stock_boot, selector, uefi)
        self.assertGreater(info["selector_offset"], 0)
        self.assertGreater(info["uefi_offset"], info["selector_offset"])

        ver = verify_triboot_image(combined)
        self.assertEqual(ver["uefi_size"], len(uefi))
        self.assertEqual(ver["orig_code1"], 0x14000040)

        recovered = unpack_stock_boot_image(combined)
        # Recovered kernel matches original stock kernel byte-for-byte; sig_size cleared to 0
        self.assertEqual(recovered[PAGE : PAGE + 0x4000], stock_boot[PAGE : PAGE + 0x4000])


if __name__ == "__main__":
    unittest.main()
