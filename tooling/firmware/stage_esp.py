#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage or validate the /EFI/UniXNU/ ESP layout (including MCU_Upgrade.bin & unixnu.toml)."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import struct
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import RepoError, sha256_file, write_text_lf
from tooling.config.resolve_profile import render_unixnu_toml, resolve_profile


WN8030_IMAGE_HEADER = 0x7FC0
WN8030_IMAGE_CODE = 0x8000
WN8030_IMAGE_MIN = 0xA000


def validate_mcu_upgrade_bin(path: Path) -> dict[str, int | str]:
    raw = path.read_bytes()
    if len(raw) < WN8030_IMAGE_MIN:
        raise RepoError(f"{path}: size {len(raw)} < minimum {WN8030_IMAGE_MIN}")
    if raw[WN8030_IMAGE_HEADER : WN8030_IMAGE_HEADER + 7] != b"NANO IC":
        raise RepoError(f"{path}: missing 'NANO IC' header at {WN8030_IMAGE_HEADER:#x}")
    code_size, expected_sum = struct.unpack_from("<II", raw, WN8030_IMAGE_HEADER + 48)
    if code_size == 0 or code_size > len(raw) - WN8030_IMAGE_CODE:
        raise RepoError(f"{path}: invalid code_size={code_size}")
    actual_sum = sum(raw[WN8030_IMAGE_CODE : WN8030_IMAGE_CODE + code_size]) & 0xFFFFFFFF
    if actual_sum != expected_sum:
        raise RepoError(f"{path}: checksum mismatch ({actual_sum:#x} != {expected_sum:#x})")
    return {"bytes": len(raw), "code_size": code_size, "sha256": sha256_file(path)}


def validate_bmp_logo(path: Path) -> tuple[int, int]:
    hdr = path.read_bytes()[:36]
    if len(hdr) < 34 or hdr[:2] != b"BM":
        raise RepoError(f"{path}: not a BMP image")
    w, h = struct.unpack_from("<ii", hdr, 18)
    bpp, comp = struct.unpack_from("<HI", hdr, 28)
    if comp != 0 or bpp not in (24, 32) or w <= 0 or h == 0:
        raise RepoError(f"{path}: UniXNULib requires uncompressed 24/32-bpp BMP (got {bpp} bpp comp={comp})")
    return w, abs(h)


def stage_esp_tree(
    *,
    esp_root: Path,
    payloads_src: Path | None = None,
    mcu_firmware: Path | None = None,
    logo_bmp: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, str]:
    resolved = resolve_profile(config_path=config_path)
    uni_dir = Path(esp_root) / "EFI/UniXNU"
    pay_dir = uni_dir / "Payloads"
    pay_dir.mkdir(parents=True, exist_ok=True)

    toml_path = uni_dir / "unixnu.toml"
    write_text_lf(toml_path, render_unixnu_toml(resolved))
    staged = {"unixnu_toml": str(toml_path)}

    if payloads_src is not None:
        for fname in (
            "kernel.macho",
            "kernel.macho.adt",
            "kernel.macho.gpuaddon",
            "kernel.macho.trustcache",
            "kernel.macho.vroot",
            "kernel.macho.crypto-hmac.json",
            "scratch-data.img",
        ):
            src = Path(payloads_src) / fname
            if src.is_file():
                dst = pay_dir / fname
                shutil.copyfile(src, dst)
                staged[fname] = sha256_file(dst)

    if mcu_firmware is not None:
        info = validate_mcu_upgrade_bin(Path(mcu_firmware))
        dst = uni_dir / "MCU_Upgrade.bin"
        shutil.copyfile(mcu_firmware, dst)
        staged["MCU_Upgrade.bin"] = str(info["sha256"])

    bmp_path = logo_bmp or (Path(resolved["bootmenu"]["logo_bmp"]) if resolved["bootmenu"]["logo_bmp"] else None)
    if bmp_path is not None:
        validate_bmp_logo(bmp_path)
        dst = uni_dir / "logo.bmp"
        shutil.copyfile(bmp_path, dst)
        staged["logo.bmp"] = sha256_file(dst)

    return staged


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--esp-root", type=Path, required=True, help="Target mountpoint or local staging folder")
    ap.add_argument("--payloads-src", type=Path, default=None)
    ap.add_argument("--mcu-firmware", type=Path, default=None, help="User-extracted WN8030 MCU_Upgrade.bin")
    ap.add_argument("--logo-bmp", type=Path, default=None)
    ap.add_argument("--config", type=Path, default=None)
    args = ap.parse_args(argv)
    res = stage_esp_tree(
        esp_root=args.esp_root,
        payloads_src=args.payloads_src,
        mcu_firmware=args.mcu_firmware,
        logo_bmp=args.logo_bmp,
        config_path=args.config,
    )
    print(f"STAGED ESP at {args.esp_root}: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
