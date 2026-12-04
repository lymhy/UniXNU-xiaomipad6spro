#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Tests for privacy/SPDX scanner, guarded fastboot allowlist, and CLI subcommands."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tooling.common import FORBIDDEN_PARTITIONS, RepoError, write_text_lf
from tooling.flash.guarded_flash import validate_flash_target
from tooling.sheng_build import main as cli_main

_spec = importlib.util.spec_from_file_location("check_privacy", ROOT / "scripts/check-privacy.py")
assert _spec and _spec.loader
_priv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_priv)


class PrivacyAndCliTests(unittest.TestCase):
    def test_live_repository_passes_privacy_and_spdx_scan(self) -> None:
        errs = _priv.scan_repository(ROOT)
        self.assertEqual(errs, [], f"Privacy/hygiene violations: {errs}")

    def test_privacy_scanner_catches_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tr = Path(td)
            write_text_lf(tr / "clean.py", "# SPDX-License-Identifier: BSD-2-Clause-Patent\nX = '/home/user/work'\n")
            self.assertEqual(_priv.scan_repository(tr), [])

            # Missing SPDX
            write_text_lf(tr / "bad_spdx.py", "print('no header')\n")
            # Tailscale/CGNAT IP leak
            write_text_lf(tr / "bad_ip.md", "ssh root@" + "100." + "71.9.14\n")
            # Non-placeholder home dir
            write_text_lf(tr / "bad_home.md", "/home/" + "alice/secret\n")
            # Forbidden binary extension
            (tr / "blob.bin").write_bytes(b"\x00\x01\x02")

            errs = _priv.scan_repository(tr)
            joined = "\n".join(errs)
            self.assertIn("bad_spdx.py", joined)
            self.assertIn("bad_ip.md", joined)
            self.assertIn("bad_home.md", joined)
            self.assertIn("blob.bin", joined)

    def test_flash_guard_blocks_every_protected_partition(self) -> None:
        self.assertEqual(validate_flash_target("boot_a"), "boot_a")
        for part in sorted(FORBIDDEN_PARTITIONS):
            with self.assertRaises(RepoError):
                validate_flash_target(part)

    def test_cli_config_init_and_resolve_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cfg = tdp / "my-tablet.toml"
            rc = cli_main([
                "config", "init",
                "--out", str(cfg),
                "--serial-number", "S6PE2ETEST1",
                "--unique-chip-id", "0x0011223344556677",
                "--ram-gb", "12",
                "--storage-mode", "triboot",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(cfg.is_file())
            rc2 = cli_main(["config", "resolve", "--config", str(cfg), "--out-dir", str(tdp / "out")])
            self.assertEqual(rc2, 0)
            self.assertTrue((tdp / "out/unixnu.toml").is_file())
            self.assertTrue((tdp / "out/board.override.toml").is_file())


if __name__ == "__main__":
    unittest.main()
