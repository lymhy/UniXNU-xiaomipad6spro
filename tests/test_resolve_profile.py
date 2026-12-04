#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Unit tests for compile-time identity resolution, FNV-1a Wi-Fi MAC derivation, and safety gates."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tooling.adt.adt_codec import derive_wifi_mac_from_ecid
from tooling.common import RepoError, load_toml
from tooling.config.resolve_profile import (
    emit_resolved_artifacts,
    generate_random_identity,
    render_unixnu_toml,
    resolve_profile,
)


class ResolveProfileTests(unittest.TestCase):
    def test_fnv1a_wifi_mac_known_vector_and_unicast_local_bits(self) -> None:
        # Known vector verified against UniXNU-sheng/package/ShengEthernet.cpp radioAddress():
        # ecid = 0xa3f81c42 -> 6e:86:6d:4d:28:c4 (local=1, unicast=0).
        mac = derive_wifi_mac_from_ecid(0xA3F81C42)
        self.assertEqual(mac.hex(), "6e866d4d28c4")
        self.assertEqual(mac[0] & 0x03, 0x02)

        for seed in (0x1, 0x1122334455667788, 0xFFFFFFFFFFFFFFFF):
            m = derive_wifi_mac_from_ecid(seed)
            self.assertEqual(len(m), 6)
            self.assertEqual(m[0] & 0x03, 0x02)

    def test_random_identity_generation(self) -> None:
        a = generate_random_identity()
        b = generate_random_identity()
        self.assertNotEqual(a["serial_number"], b["serial_number"])
        self.assertNotEqual(a["unique_chip_id"], b["unique_chip_id"])
        ecid = int(a["unique_chip_id"], 16)
        self.assertEqual(a["wifi_mac"], derive_wifi_mac_from_ecid(ecid).hex())

    def test_ram_tiers_8_12_16_and_cli_overrides(self) -> None:
        for ram_gb, exp_owned, exp_vnodes in (
            (8, "0x130000000", 78848),
            (12, "0x280000000", 163840),
            (16, "0x340000000", 212992),
        ):
            res = resolve_profile(overrides={
                "serial_number": "S6PUNIT991",
                "unique_chip_id": "0x2233445566778899",
                "ram_gb": ram_gb,
                "menu_tag_style": "action",
            })
            self.assertEqual(res["ram"]["owned_memory_size"], exp_owned)
            self.assertEqual(res["ram"]["kern_maxvnodes"], exp_vnodes)
            self.assertEqual(res["identity"]["wifi_mac_source"], "auto-fnv1a")
            self.assertEqual(
                res["identity"]["wifi_mac_hex"],
                derive_wifi_mac_from_ecid(0x2233445566778899).hex(),
            )
            self.assertLess(res["macos"]["kernel_args_bytes"], 1000)
            self.assertNotIn("data-reset=", res["macos"]["kernel_args_string"])
            self.assertNotIn("platform-sleep=1", res["macos"]["kernel_args"])

    def test_rejects_dangerous_or_invalid_configs(self) -> None:
        with self.assertRaises(RepoError):
            resolve_profile(overrides={"serial_number": "BAD"})
        with self.assertRaises(RepoError):
            resolve_profile(overrides={"unique_chip_id": "0x0"})
        with self.assertRaises(RepoError):
            resolve_profile(overrides={"wifi_mac": "01:00:5e:00:00:01"})  # multicast blocked
        with self.assertRaises(RepoError):
            resolve_profile(overrides={"storage_mode": "triboot", "macos_part_label": "userdata"})
        with self.assertRaises(RepoError):
            resolve_profile(overrides={"data_gib": 999})  # exceeds partition LBA capacity

    def test_emit_resolved_artifacts_and_unixnu_toml(self) -> None:
        res = resolve_profile(overrides={
            "serial_number": "S6PTEST123",
            "unique_chip_id": "0x123456789abcdef0",
            "storage_mode": "triboot",
            "ram_gb": 12,
        })
        with tempfile.TemporaryDirectory() as td:
            paths = emit_resolved_artifacts(res, Path(td))
            self.assertTrue(all(p.is_file() for p in paths.values()))
            ut = load_toml(paths["unixnu_toml"])
            self.assertEqual(ut["version"], 1)
            self.assertEqual(ut["boot"]["default"], "macos")
            ids = [e["id"] for e in ut["entry"]]
            self.assertEqual(ids, ["macos", "debian", "android", "fastboot", "reset", "shutdown"])
            self.assertNotIn("data-reset=", ut["entry"][0]["args"])
            self.assertLess(len(ut["entry"][0]["args"].encode("utf-8")), 1000)
            bo = load_toml(paths["board_override"])
            ov = bo["os_overrides"]["macos-27.3-26C5035r"]
            self.assertEqual(ov["adt"]["root"]["string"]["serial-number"], "S6PTEST123")
            self.assertEqual(ov["adt"]["chosen"]["bytes"]["mac-address-wifi0"], derive_wifi_mac_from_ecid(0x123456789ABCDEF0).hex())


if __name__ == "__main__":
    unittest.main()
