#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Guarded fastboot helper enforcing RAM boot gating and protected partition allowlisting."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import (
    ALLOWED_FLASH_PARTITIONS,
    FORBIDDEN_PARTITIONS,
    REPO_ROOT,
    RepoError,
    sha256_file,
    write_text_lf,
)


def validate_flash_target(partition: str) -> str:
    p = partition.strip().lower()
    if p in FORBIDDEN_PARTITIONS or p not in ALLOWED_FLASH_PARTITIONS:
        raise RepoError(
            f"SAFETY BLOCK: Refusing to flash protected partition {partition!r}. "
            f"Only {sorted(ALLOWED_FLASH_PARTITIONS)} may ever be targeted after RAM-boot verification."
        )
    return p


def _fastboot_cmd(serial: str | None, *args: str) -> list[str]:
    cmd = ["fastboot"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return cmd


def _receipt_path(sha: str, repo_root: Path = REPO_ROOT) -> Path:
    return repo_root / "out" / "ram-boot-receipts" / f"{sha}.json"


def ram_boot_image(image: Path, *, serial: str | None = None, dry_run: bool = False, repo_root: Path = REPO_ROOT) -> dict:
    image = Path(image)
    if not image.is_file():
        raise RepoError(f"Boot image not found: {image}")
    sha = sha256_file(image)
    cmd = _fastboot_cmd(serial, "boot", str(image))
    if not dry_run:
        subprocess.run(cmd, check=True)
    receipt = {"image": image.name, "sha256": sha, "bytes": image.stat().st_size, "mode": "ram-boot", "dry_run": dry_run}
    if not dry_run:
        write_text_lf(_receipt_path(sha, repo_root), json.dumps(receipt, indent=2) + "\n")
    return receipt


def flash_boot_a(
    image: Path,
    *,
    partition: str = "boot_a",
    serial: str | None = None,
    ack_ram_tested: bool = False,
    dry_run: bool = False,
    repo_root: Path = REPO_ROOT,
) -> dict:
    target = validate_flash_target(partition)
    image = Path(image)
    if not image.is_file():
        raise RepoError(f"Boot image not found: {image}")
    sha = sha256_file(image)
    receipt = _receipt_path(sha, repo_root)
    if not ack_ram_tested and not receipt.is_file():
        raise RepoError(
            f"RAM-boot gate: no prior fastboot boot receipt for sha256={sha[:16]}. "
            "Run `--ram-boot` first (or pass `--ack-ram-tested` after verifying on device)."
        )
    if not dry_run:
        # Check current active slot is `a` before writing `boot_a`.
        slot_out = subprocess.check_output(_fastboot_cmd(serial, "getvar", "current-slot"), stderr=subprocess.STDOUT, text=True)
        if "current-slot: a" not in slot_out.lower():
            raise RepoError(f"Refusing flash: active slot is not 'a' ({slot_out.strip()})")
        subprocess.run(_fastboot_cmd(serial, "flash", target, str(image)), check=True)
    return {"partition": target, "sha256": sha, "dry_run": dry_run}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--serial", default=None, help="Fastboot device serial")
    ap.add_argument("--dry-run", action="store_true")
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument("--ram-boot", type=Path, help="Safe non-persistent RAM boot (`fastboot boot`)")
    grp.add_argument("--install-boot-a", type=Path, help="Flash RAM-verified image to boot_a only")
    ap.add_argument("--partition", default="boot_a", help="Must be boot_a (safety-enforced)")
    ap.add_argument("--ack-ram-tested", action="store_true", help="Confirm image already passed RAM boot on device")
    args = ap.parse_args(argv)

    if args.ram_boot:
        res = ram_boot_image(args.ram_boot, serial=args.serial, dry_run=args.dry_run)
        print(f"RAM-BOOT OK: {res}")
    else:
        res = flash_boot_a(
            args.install_boot_a,
            partition=args.partition,
            serial=args.serial,
            ack_ram_tested=args.ack_ram_tested,
            dry_run=args.dry_run,
        )
        print(f"FLASH OK: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
