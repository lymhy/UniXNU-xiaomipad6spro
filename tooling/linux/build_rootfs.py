#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Zero-macOS Linux builder for Xiaomi Pad 6S Pro SHNGROOT v2 rootfs (`userdata-root.img`)."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import RepoError
from tooling.config.resolve_profile import resolve_profile


def verify_shngroot_v2(img: Path, capacity_bytes: int, pinned_sha256: dict[str, str] | None = None) -> dict[str, object]:
    """Validate SHNGROOT v2 header SHA-256, window offsets, and optional pinned hashes."""
    if not img.is_file():
        raise RepoError(f"Missing SHNGROOT image: {img}")
    with img.open("rb") as fh:
        hdr = fh.read(4096)
    if len(hdr) != 4096 or hdr[:8] != b"SHNGROOT":
        raise RepoError(f"Invalid SHNGROOT magic at {img}")
    if hashlib.sha256(hdr[:4064]).digest() != hdr[4064:4096]:
        raise RepoError(f"SHNGROOT header SHA-256 mismatch at {img}")
    ver, cnt, decl = struct.unpack_from("<IIQ", hdr, 8)
    actual_sz = img.stat().st_size
    if ver != 2 or decl != actual_sz or decl > capacity_bytes:
        raise RepoError(f"SHNGROOT size/version invalid: ver={ver} decl={decl} actual={actual_sz} cap={capacity_bytes}")
    entries = []
    for i in range(cnt):
        rname, off, esz, blk, flg, dig = struct.unpack_from("<32sQQII32s", hdr, 24 + 128 * i)
        nm = rname.split(b"\0", 1)[0].decode("ascii", "replace")
        hex_dig = dig.hex()
        if pinned_sha256 and nm.lower() in pinned_sha256 and hex_dig != pinned_sha256[nm.lower()]:
            raise RepoError(f"{nm} SHA-256 {hex_dig} != pinned {pinned_sha256[nm.lower()]}")
        entries.append({"name": nm, "offset": off, "size": esz, "blocks": blk, "flags": flg, "sha256": hex_dig})
    return {"version": ver, "count": cnt, "size": decl, "entries": entries}


def build_rootfs(
    *,
    unixnu_core: Path,
    device_dir: Path,
    config_path: Path | None = None,
    dry_run: bool = False,
) -> Path | None:
    resolved = resolve_profile(config_path=config_path)
    st = resolved["storage"]
    cap = (st["macos_last_lba"] - st["macos_first_lba"] + 1) * st["lba_bytes"]
    os_id = "macos-27"

    if dry_run:
        print(f"[dry-run] cd {unixnu_core} && ./unixnu defconfig sheng_macos_defconfig -D {device_dir} --os {os_id}")
        print(f"[dry-run] ./unixnu fetch --os {os_id}")
        print(f"[dry-run] ./unixnu build userdata --os {os_id} --dry-run (cap={cap} B, part={st['macos_part_label']})")
        return None

    sys.path.insert(0, str(unixnu_core / "scripts"))
    from unixnu.cli import parser  # type: ignore
    from unixnu.config import Context  # type: ignore
    from unixnu.ipsw import Ipsw  # type: ignore
    from unixnu.userdata import disk_blocks, image_size  # type: ignore

    subprocess.run(["./unixnu", "defconfig", "sheng_macos_defconfig", "-D", str(device_dir), "--os", os_id], cwd=unixnu_core, check=True)
    subprocess.run(["./unixnu", "fetch", "--os", os_id], cwd=unixnu_core, check=True)

    ctx = Context(parser().parse_args(["build", "userdata", "-D", str(device_dir), "--os", os_id]))
    source = Ipsw(ctx)
    policies = ctx.device / "scripts/policies" / ctx.work.parent.name
    runtime = ctx.work / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    objects: list[str] = []

    for w in ctx.board["userdata"]["windows"]:
        name = w["name"]
        dmg = source.disk_image(w["component"])
        raw = runtime / f"{name}.raw"
        sz = image_size(dmg)
        try:
            with raw.open("wb") as fh:
                for blk in disk_blocks(dmg, sz):
                    fh.write(blk)
            vol = ctx.board["root"][name.lower() + "_volume_uuid"]
            subprocess.run(
                [sys.executable, str(unixnu_core / "scripts/make-root-policies.py"),
                 "--tree", str(ctx.tree), "--output", str(policies), "--window", f"{name}={raw}:{vol}"],
                check=True,
            )
        finally:
            raw.unlink(missing_ok=True)
        objects += ["--object", f"{name}.vroot={ctx.tree}/build/verified-root-{name}/hashes.bin"]

    subprocess.run(["./unixnu", "build", "userdata", "-D", str(device_dir), "--os", os_id, *objects], cwd=unixnu_core, check=True)
    img = ctx.work / "userdata/userdata-root.img"
    pins = {k.removesuffix("_image_sha256"): v for k, v in ctx.board.get("root", {}).items() if k.endswith("_image_sha256")}
    summary = verify_shngroot_v2(img, cap, pins)
    print(f"PASS: verified SHNGROOT v{summary['version']} ({summary['count']} entries, {summary['size']} B) at {img}")
    return img


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unixnu", type=Path, required=True)
    ap.add_argument("--device", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    build_rootfs(unixnu_core=args.unixnu, device_dir=args.device, config_path=args.config, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
