#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Unit tests for the pure-Python Apple Device Tree (ADT) binary codec."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tooling.adt.adt_codec import (
    apply_identity_to_adt,
    derive_wifi_mac_from_ecid,
    find_node,
    inspect_adt_identity,
    make_minimal_adt,
    parse_adt,
    serialize_adt,
)
from tooling.config.resolve_profile import resolve_profile


class AdtCodecTests(unittest.TestCase):
    def test_round_trip_and_identity_application(self) -> None:
        tree = make_minimal_adt()
        res = resolve_profile(overrides={
            "serial_number": "S6PADT0001",
            "unique_chip_id": "0x0102030405060708",
            "mlb_serial": "S6PMLB00000000001",
            "platform_uuid": "11111111-2222-4333-8444-555555555555",
            "ram_gb": 16,
        })
        apply_identity_to_adt(tree, res)
        blob = serialize_adt(tree)
        parsed = parse_adt(blob)
        self.assertEqual(serialize_adt(parsed), blob)

        info = inspect_adt_identity(parsed)
        self.assertEqual(info["serial_number"], "S6PADT0001")
        self.assertEqual(info["mlb_serial"], "S6PMLB00000000001")
        self.assertEqual(info["unique_chip_id"], "0x0102030405060708")
        self.assertEqual(info["chip_id"], "0x6050")
        self.assertTrue(info["wifi_mac_matches_ecid"])
        self.assertEqual(info["mac_address_wifi0"], derive_wifi_mac_from_ecid(0x0102030405060708).hex())
        self.assertEqual(info["kern_maxvnodes"], 212992)

    def test_detects_wifi_mac_ecid_mismatch(self) -> None:
        tree = make_minimal_adt()
        res = resolve_profile(overrides={
            "serial_number": "S6PADT0002",
            "unique_chip_id": "0x1122334455667788",
            "wifi_mac": "02:aa:bb:cc:dd:ee",
        })
        apply_identity_to_adt(tree, res)
        parsed = parse_adt(serialize_adt(tree))
        info = inspect_adt_identity(parsed)
        self.assertEqual(info["mac_address_wifi0"], "02aabbccddee")
        self.assertFalse(info["wifi_mac_matches_ecid"])

    def test_preserves_template_bit(self) -> None:
        tree = make_minimal_adt()
        chosen = find_node(tree, "/chosen")
        assert chosen is not None
        chosen.set_prop("test-tmpl", b"\x01\x02\x03", template=True)
        parsed = parse_adt(serialize_adt(tree))
        chosen2 = find_node(parsed, "/chosen")
        assert chosen2 is not None
        prop = next(p for p in chosen2.properties if p.name == "test-tmpl")
        self.assertTrue(prop.template)
        self.assertEqual(prop.data, b"\x01\x02\x03")


if __name__ == "__main__":
    unittest.main()
