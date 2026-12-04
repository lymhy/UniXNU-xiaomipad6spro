#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Zero-macOS Linux XNU 12377 kernel builder, dual corecrypto sealer, and ADT generator."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.adt.adt_codec import apply_identity_to_adt, parse_adt, serialize_adt
from tooling.config.resolve_profile import resolve_profile


def build_kernel_env(resolved: dict, toolchain: Path, macos_sdk: Path) -> dict[str, str]:
    env = dict(os.environ)
    clt = toolchain / "CommandLineTools/usr"
    xct = toolchain / "XcodeDefault.xctoolchain/usr"
    env.update({
        "LC_ALL": "C",
        "ZERO_AR_DATE": "1",
        "CLT_PREFIX": str(clt),
        "XCTOOLCHAIN_PREFIX": str(xct),
        "CROSS_CLANG": str(toolchain / "llvm/bin/clang"),
        "DARWIN_TRIPLE": "arm64e-apple-ios27.0",
        "UNIXNU_XNU_ARCH": "arm64e",
        "UNIXNU_IOS_VERSION": "27.0",
        "UNIXNU_XNU_TARGET": "macosx",
        "UNIXNU_IPSW_BUILD": "26C5035r",
        "UNIXNU_MACOS_SDKROOT": str(macos_sdk),
        "UNIXNU_UNIQUE_CHIP_ID": resolved["identity"]["unique_chip_id"],
        "CCC_OVERRIDE_OPTIONS": "# +-Wno-missing-designated-field-initializers +-Wno-unused-but-set-global",
    })
    return env


def incremental_relink_and_seal(tree: Path, clt_prefix: Path) -> Path:
    """Perform fast incremental XNU relink with ld64-956.6 + mandatory double corecrypto seal."""
    obj = tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837"
    ldir = obj / "mach.development.bcm2837.link"
    drop = {"-Wl,-rename_segment,__LASTDATA_CONST,__LAST", "-lcc_kext"}
    args = [t for t in shlex.split((ldir / "mach.development.bcm2837.linkarguments").read_text()) if t not in drop]
    archives = shlex.split((ldir / "mach.development.bcm2837.linkarchives").read_text())
    cxx = str(clt_prefix / "bin/clang++")
    extra = [
        "-Wl,-add_split_seg_info",
        "-Wl,-kernel",
        f"-Wl,-alias_list,{obj / 'all-alias.exp'}",
        f"-Wl,-sectcreate,__LINKINFO,__symbolsets,{obj / 'symbolsets.plist'}",
        "-Wl,-segprot,__LINKINFO,r--,r--",
    ]
    out_noctf = obj / "mach.development.bcm2837.unstripped.noctf"
    subprocess.run([
        cxx, *args, *extra, "-Xlinker", "-filelist", "-Xlinker", str(obj / "link.filelist"),
        str(obj / "version.o"), str(obj / "lastkerneldataconst.o"), str(obj / "lastkernelconstructor.o"),
        "-o", str(out_noctf), *archives, "-Xlinker", "-lcc_kext",
    ], cwd=obj, check=True)
    unstripped = obj / "mach.development.bcm2837.unstripped"
    shutil.copyfile(out_noctf, unstripped)
    # Seal #1: immediately after XNU link
    subprocess.run([sys.executable, str(tree / "scripts/seal-source-crypto-kernel.py"), str(unstripped)], cwd=tree, check=True)
    return unstripped


def stamp_adt_with_profile(
    adt_in: Path,
    adt_out: Path,
    config_path: Path | None = None,
    resolved: dict | None = None,
) -> Path:
    resolved_prof = resolved if resolved is not None else resolve_profile(config_path=config_path)
    tree = parse_adt(adt_in.read_bytes())
    apply_identity_to_adt(tree, resolved_prof)
    adt_out.write_bytes(serialize_adt(tree))
    return adt_out


def build_kernel(
    *,
    unixnu_core: Path,
    device_dir: Path,
    toolchain: Path,
    macos_sdk: Path,
    uefi_dir: Path,
    data_ramdisk: Path,
    gpu_addon: Path,
    trust_cache: Path,
    config_path: Path | None = None,
    resolved: dict | None = None,
    relink_only: bool = False,
    dry_run: bool = False,
) -> dict[str, str]:
    resolved = resolved if resolved is not None else resolve_profile(config_path=config_path)
    env = build_kernel_env(resolved, toolchain, macos_sdk)
    os_id = "macos-27"

    if dry_run:
        return {
            "status": "dry-run",
            "serial_number": resolved["identity"]["serial_number"],
            "unique_chip_id": resolved["identity"]["unique_chip_id"],
            "wifi_mac": resolved["identity"]["wifi_mac_hex"],
            "ram_gb": str(resolved["hardware"]["ram_gb"]),
            "kernel_args_bytes": str(resolved["macos"]["kernel_args_bytes"]),
        }

    if relink_only:
        incremental_relink_and_seal(unixnu_core, toolchain / "CommandLineTools/usr")
    else:
        subprocess.run(["./unixnu", "build", "kernel", "-D", str(device_dir), "--os", os_id], cwd=unixnu_core, env=env, check=True)

    # Seal #2: prelinked kernel.macho
    kmacho = unixnu_core / f"out/sheng/{resolved['macos']['os_profile']}/sheng_macos/Payloads/kernel.macho"
    if kmacho.is_file():
        subprocess.run([sys.executable, str(unixnu_core / "scripts/seal-source-crypto-kernel.py"), str(kmacho)], cwd=unixnu_core, env=env, check=True)

    subprocess.run([
        "./unixnu", "build", "payload", "-D", str(device_dir), "--os", os_id,
        "--uefi", str(uefi_dir),
        "--unique-chip-id", resolved["identity"]["unique_chip_id"],
        "--data-ramdisk", str(data_ramdisk),
        "--gpu-addon", str(gpu_addon),
        "--owner-trust-cache", str(trust_cache),
    ], cwd=unixnu_core, env=env, check=True)

    adt_file = kmacho.with_name("kernel.macho.adt")
    if adt_file.is_file():
        stamp_adt_with_profile(adt_file, adt_file, config_path=config_path, resolved=resolved)

    return {"status": "ok", "kernel": str(kmacho), "adt": str(adt_file)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unixnu", type=Path, required=True)
    ap.add_argument("--device", type=Path, required=True)
    ap.add_argument("--toolchain", type=Path, default=Path(os.environ.get("UNIXNU_TOOLCHAIN", "/opt/unixnu-linux")))
    ap.add_argument("--macos-sdk", type=Path, default=Path(os.environ.get("MACOS_SDK", "/opt/macos-sdk/MacOSX.sdk")))
    ap.add_argument("--uefi", type=Path, default=Path("/opt/uefi-sheng"))
    ap.add_argument("--data-ramdisk", type=Path, default=Path("scratch-data.img"))
    ap.add_argument("--gpu-addon", type=Path, default=Path("kernel.macho.gpuaddon"))
    ap.add_argument("--trust-cache", type=Path, default=Path("kernel.macho.trustcache"))
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--relink-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    res = build_kernel(
        unixnu_core=args.unixnu,
        device_dir=args.device,
        toolchain=args.toolchain,
        macos_sdk=args.macos_sdk,
        uefi_dir=args.uefi,
        data_ramdisk=args.data_ramdisk,
        gpu_addon=args.gpu_addon,
        trust_cache=args.trust_cache,
        config_path=args.config,
        relink_only=args.relink_only,
        dry_run=args.dry_run,
    )
    print(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
