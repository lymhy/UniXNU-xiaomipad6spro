#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Unit tests for the pure-Python 4 KiB-page Mach-O signer (`sign_macho_4k.py`)."""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tooling.linux.sign_macho_4k import (
    LC_SEGMENT_64,
    MH_EXECUTE,
    MH_MAGIC_64,
    sign_macho_4k,
    verify_macho_4k,
)


def make_synthetic_macho() -> bytes:
    """Construct a minimal valid 64-bit LE Mach-O with __TEXT and __LINKEDIT segments."""
    page = bytearray(0x4000)  # 16 KiB padded __TEXT
    le_data = b"\x00" * 0x1000
    # Two LC_SEGMENT_64 commands (72 bytes each = 144 bytes total, leaving >4 KiB headerpad)
    cmd_text = bytearray(72)
    struct.pack_into("<2I16s4Q4I", cmd_text, 0, LC_SEGMENT_64, 72, b"__TEXT", 0x100000000, 0x4000, 0, 0x4000, 5, 5, 0, 0)
    cmd_le = bytearray(72)
    struct.pack_into("<2I16s4Q4I", cmd_le, 0, LC_SEGMENT_64, 72, b"__LINKEDIT", 0x100004000, 0x4000, 0x4000, len(le_data), 1, 1, 0, 0)
    hdr = struct.pack("<8I", MH_MAGIC_64, 0x0100000C, 0x2, MH_EXECUTE, 2, 144, 0x200005, 0)
    page[:32] = hdr
    page[32 : 32 + 72] = cmd_text
    page[32 + 72 : 32 + 144] = cmd_le
    page[0x1000:0x1010] = b"\x1f\x20\x03\xd5" * 4  # NOP sled inside __TEXT
    return bytes(page) + le_data


class SignMacho4kTests(unittest.TestCase):
    def test_sign_verify_and_resign_determinism(self) -> None:
        raw = make_synthetic_macho()
        plist = b"<plist><dict><key>CFBundleIdentifier</key><string>org.unixnu.test</string></dict></plist>"
        res = b"<plist><dict/></plist>"

        signed1, cdhash1 = sign_macho_4k(raw, "org.unixnu.test", info_plist=plist, code_res=res)
        meta1 = verify_macho_4k(signed1)
        self.assertEqual(meta1["identifier"], "org.unixnu.test")
        self.assertEqual(meta1["cdhash"], cdhash1)
        self.assertEqual(meta1["page_size"], 4096)
        self.assertEqual(meta1["n_special_slots"], 3)
        self.assertEqual(meta1["n_code_slots"], (meta1["code_limit"] + 4095) // 4096)

        # Stripping and re-signing with identical inputs yields bit-identical output & CDHash
        signed2, cdhash2 = sign_macho_4k(signed1, "org.unixnu.test", info_plist=plist, code_res=res)
        self.assertEqual(cdhash1, cdhash2)
        self.assertEqual(signed1, signed2)

    def test_detects_tampered_code_page(self) -> None:
        raw = make_synthetic_macho()
        signed, _ = sign_macho_4k(raw, "org.unixnu.tamper")
        corrupted = bytearray(signed)
        corrupted[0x1000] ^= 0xFF
        with self.assertRaises(ValueError):
            verify_macho_4k(bytes(corrupted))


if __name__ == "__main__":
    unittest.main()
