#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build SILICIUM_UEFI.fd and verify FVMAIN DXE module inventory."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import RepoError, sha256_file
from tooling.config.resolve_profile import resolve_profile


EXPECTED_FD_SIZE = 3145728  # 3 MiB
REQUIRED_MODULES = [
    ("ShengUfsBlockIoDxe", "4B9C3E7A-8A2D-4C1E-9E55-1A7D6C8B04F2"),
    ("ShengKeyInputDxe", "CDA7AA4B-2224-47D8-94C4-AA5078F742C0"),
    ("DarwinBoot", "1B64AF87-8415-4B57-9B16-680D70913B9F"),
    ("UniXNU", "5C0E4B7A-31D2-4E8F-9A66-0B1F7D2C8E43"),
]
COVER_MODULE = ("ShengCoverKeyboardDxe", "8F3A2B14-6D9C-4E51-B2A7-3C91E40F5D82")
FORBIDDEN_MODULE = ("ShengBootGuardDxe", "41B25E8B-81ED-4EEB-BBF6-A48245A3D0C8")


def verify_fvmain_build(uefi_dir: Path, *, target: str = "DEBUG", cover_keyboard: bool = True, boot_guard_disabled: bool = True) -> dict[str, str]:
    fv_dir = uefi_dir / f"Build/shengPkg/{target}_CLANGPDB/FV"
    fd_path = fv_dir / "SILICIUM_UEFI.fd"
    if not fd_path.is_file():
        raise RepoError(f"Missing built FD at {fd_path}")
    fd_sz = fd_path.stat().st_size
    if fd_sz != EXPECTED_FD_SIZE:
        raise RepoError(f"Unexpected FD size {fd_sz} != {EXPECTED_FD_SIZE}")

    fv_txt = (fv_dir / "FVMAIN.Fv.txt").read_text(encoding="utf-8", errors="replace")
    fv_inf = (fv_dir / "FVMAIN.inf").read_text(encoding="utf-8", errors="replace")
    sec_autogen = uefi_dir / f"Build/shengPkg/{target}_CLANGPDB/AARCH64/MdeModulePkg/Universal/SecurityStubDxe/SecurityStubDxe/{target}/AutoGen.c"
    if sec_autogen.is_file() and boot_guard_disabled:
        if "DxeImageVerificationLibConstructor" in sec_autogen.read_text(encoding="utf-8", errors="replace"):
            raise RepoError("SecurityStubDxe AutoGen.c still links DxeImageVerificationLibConstructor")

    if boot_guard_disabled:
        if FORBIDDEN_MODULE[0] in fv_inf or FORBIDDEN_MODULE[1] in fv_txt:
            raise RepoError("ShengBootGuardDxe must be absent when disable_boot_guard=true")

    mods = list(REQUIRED_MODULES)
    if cover_keyboard:
        mods.append(COVER_MODULE)
    for mod, guid in mods:
        if mod not in fv_inf:
            raise RepoError(f"Module {mod} missing from FVMAIN.inf")
        if guid not in fv_txt:
            raise RepoError(f"GUID {guid} ({mod}) missing from FVMAIN.Fv.txt")

    return {"fd": str(fd_path), "size": str(fd_sz), "sha256": sha256_file(fd_path)}


def build_uefi(
    *,
    unixnu_core: Path,
    device_dir: Path,
    uefi_dir: Path,
    edk2_dir: Path,
    config_path: Path | None = None,
    target: str = "DEBUG",
    clean: bool = True,
) -> dict[str, str]:
    resolved = resolve_profile(config_path=config_path)
    if clean:
        shutil.rmtree(uefi_dir / "Build/shengPkg", ignore_errors=True)

    sys.path.insert(0, str(unixnu_core / "scripts"))
    import types
    from unixnu import feeds, firmware  # type: ignore
    from unixnu.config import Context, LOCAL_KINDS  # type: ignore

    args = types.SimpleNamespace(
        command="build",
        config=None,
        device=str(device_dir),
        os=resolved["macos"]["os_profile"],
        out=None,
        jobs=os.cpu_count() or 8,
        local=None,
        uefi=str(uefi_dir),
        clang_bin=os.environ.get("CLANG_BIN"),
        edk2=str(edk2_dir),
        kernel_sdk=None,
        kernel_tools=None,
        kernelcache=None,
        skip_prelink=False,
        skip_preflight=True,
        kernel=None,
        kernel_arg=None,
        boot_menu_theme=None,
        trust_cache=None,
        owner_trust_cache=None,
        skip_setup=False,
        data_ramdisk=None,
        init_data=False,
        gpu_addon=None,
        unique_chip_id=resolved["identity"]["unique_chip_id"],
        ipsw=None,
        dry_run=False,
        object=[],
        target=None,
        local_module=[],
        defconfig="sheng_macos_defconfig",
    )
    for k in LOCAL_KINDS:
        setattr(args, f"local_{k}", None)
    ctx = Context(args)
    ctx.logs.mkdir(parents=True, exist_ok=True)
    ctx.work.mkdir(parents=True, exist_ok=True)
    modules = feeds.resolve(ctx)
    # board.toml [firmware].packages expands {tree}/package and
    # {tree}/drivers/DarwinBoot. Context.tree defaults to the staging output
    # tree (out/.../tree), which is never populated on Linux; point it at the
    # actual UniXNU core checkout so EDK II's PACKAGES_PATH resolves.
    ctx.tree = unixnu_core
    if resolved["firmware"]["disable_boot_guard"]:
        ctx.board.setdefault("firmware", {}).setdefault("defines", {})["ENABLE_SECUREBOOT"] = "0"
        ctx.board["firmware"]["defines"]["SHENG_BOOT_GUARD"] = "0"
    ctx.board["firmware"]["defines"]["SHENG_VENDOR_HW"] = str(resolved["firmware"]["vendor_hw"])
    ctx.board["firmware"]["defines"]["BUILDID_STRING"] = resolved["firmware"]["build_id"]

    firmware.build(ctx, modules, uefi_dir, edk2_dir, target=target)
    return verify_fvmain_build(
        uefi_dir,
        target=target,
        cover_keyboard=resolved["bootmenu"]["enable_cover_keyboard"],
        boot_guard_disabled=resolved["firmware"]["disable_boot_guard"],
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unixnu", type=Path, required=True)
    ap.add_argument("--device", type=Path, required=True)
    ap.add_argument("--uefi", type=Path, required=True)
    ap.add_argument("--edk2", type=Path, default=None)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--no-clean", action="store_true")
    args = ap.parse_args(argv)
    resolved = resolve_profile(config_path=args.config)
    if args.verify_only:
        res = verify_fvmain_build(
            args.uefi,
            cover_keyboard=resolved["bootmenu"]["enable_cover_keyboard"],
            boot_guard_disabled=resolved["firmware"]["disable_boot_guard"],
        )
    else:
        edk2 = args.edk2 or (args.uefi / "Mu_Basecore")
        res = build_uefi(
            unixnu_core=args.unixnu,
            device_dir=args.device,
            uefi_dir=args.uefi,
            edk2_dir=edk2,
            config_path=args.config,
            clean=not args.no_clean,
        )
    print(f"PASS UEFI: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
