#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Unified CLI entry point (`./sheng-build`) for Xiaomi Pad 6S Pro (`sheng`) builds."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tooling.adt.adt_codec import apply_identity_to_adt, inspect_adt_identity, parse_adt, serialize_adt
from tooling.common import REPO_ROOT, RepoError, format_toml_value, load_toml, write_text_lf
from tooling.config.resolve_profile import (
    emit_resolved_artifacts,
    generate_random_identity,
    resolve_profile,
)


def _add_override_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", type=Path, default=None, help="Path to TOML config (default: configs/device.local.toml)")
    p.add_argument("--serial-number", default=None)
    p.add_argument("--unique-chip-id", default=None)
    p.add_argument("--mlb-serial", default=None)
    p.add_argument("--platform-uuid", default=None)
    p.add_argument("--wifi-mac", default=None, help="'auto' (FNV-1a from ECID) or 12-hex unicast MAC")
    p.add_argument("--product-name", default=None)
    p.add_argument("--product-soc-name", default=None)
    p.add_argument("--chip-id", default=None)
    p.add_argument("--ram-gb", type=int, choices=[8, 12, 16], default=None)
    p.add_argument("--storage-mode", choices=["single", "dualboot", "triboot"], default=None)
    p.add_argument("--macos-part-label", default=None)
    p.add_argument("--macos-first-lba", type=int, default=None)
    p.add_argument("--macos-last-lba", type=int, default=None)
    p.add_argument("--data-gib", type=int, default=None)
    p.add_argument("--menu-default", choices=["macos", "debian", "hyperos"], default=None)
    p.add_argument("--menu-timeout", type=int, default=None)
    p.add_argument("--menu-tag-style", choices=["action", "type", "hidden"], default=None)
    p.add_argument("--logo-bmp", default=None)
    p.add_argument("--camera-mode", type=int, choices=[0, 1, 2], default=None)
    p.add_argument("--uefi-watchdog", type=int, choices=[0, 1], default=None)
    p.add_argument("--ssh-pubkey-file", dest="ssh_public_key_file", default=None)
    p.add_argument("--awdl-probe", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--enable-cover-keyboard", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--boot-splash", action=argparse.BooleanOptionalAction, default=None)


def _extract_overrides(ns: argparse.Namespace) -> dict:
    keys = (
        "serial_number",
        "unique_chip_id",
        "mlb_serial",
        "platform_uuid",
        "wifi_mac",
        "product_name",
        "product_soc_name",
        "chip_id",
        "ram_gb",
        "storage_mode",
        "macos_part_label",
        "macos_first_lba",
        "macos_last_lba",
        "data_gib",
        "menu_default",
        "menu_timeout",
        "menu_tag_style",
        "logo_bmp",
        "camera_mode",
        "uefi_watchdog",
        "ssh_public_key_file",
        "awdl_probe",
        "enable_cover_keyboard",
        "boot_splash",
    )
    return {k: getattr(ns, k, None) for k in keys if getattr(ns, k, None) is not None}


def _render_device_toml_from_resolved(res: dict) -> str:
    ident = res["identity"]
    hw = res["hardware"]
    st = res["storage"]
    bm = res["bootmenu"]
    mac = res["macos"]
    fw = res["firmware"]
    return "\n".join([
        "# SPDX-License-Identifier: BSD-2-Clause-Patent",
        "# Per-tablet local configuration (gitignored — NEVER commit your personal config).",
        "",
        "[identity]",
        f'serial_number = {format_toml_value(ident["serial_number"])}',
        f'unique_chip_id = {format_toml_value(ident["unique_chip_id"])}',
        f'mlb_serial = {format_toml_value(ident["mlb_serial"])}',
        f'platform_uuid = {format_toml_value(ident["platform_uuid"])}',
        f'wifi_mac = {format_toml_value("auto" if ident["wifi_mac_source"] == "auto-fnv1a" else ident["wifi_mac_hex"])}',
        f'chip_id = {format_toml_value(ident["chip_id"])}',
        f'product_name = {format_toml_value(ident["product_name"])}',
        f'product_description = {format_toml_value(ident["product_description"])}',
        f'product_soc_name = {format_toml_value(ident["product_soc_name"])}',
        f'syscfg_v2_data = {format_toml_value(ident["syscfg_v2_data"])}',
        "",
        "[hardware]",
        f'ram_gb = {hw["ram_gb"]}',
        f'panel = {format_toml_value(hw["panel"])}',
        "",
        "[storage]",
        f'mode = {format_toml_value(st["mode"])}',
        f'macos_part_label = {format_toml_value(st["macos_part_label"])}',
        f'macos_first_lba = {st["macos_first_lba"]}',
        f'macos_last_lba = {st["macos_last_lba"]}',
        f'lba_bytes = {st["lba_bytes"]}',
        f'data_gib = {st["data_gib"]}',
        f'log_reserve_gib = {st["log_reserve_gib"]}',
        f'root_reserve_gib = {st["root_reserve_gib"]}',
        f'esp_part_label = {format_toml_value(st["esp_part_label"])}',
        f'debian_part_label = {format_toml_value(st["debian_part_label"])}',
        f'debian_kernel_path = {format_toml_value(st["debian_kernel_path"])}',
        f'debian_dtb_path = {format_toml_value(st["debian_dtb_path"])}',
        f'debian_initrd_path = {format_toml_value(st["debian_initrd_path"])}',
        "",
        "[bootmenu]",
        f'default = {format_toml_value(bm["default"])}',
        f'timeout = {bm["timeout"]}',
        f'tag_style = {format_toml_value(bm["tag_style"])}',
        f'enable_cover_keyboard = {"true" if bm["enable_cover_keyboard"] else "false"}',
        f'boot_splash = {"true" if bm["boot_splash"] else "false"}',
        f'logo_bmp = {format_toml_value(bm["logo_bmp"])}',
        f'macos_title = {format_toml_value(bm["macos_title"])}',
        f'debian_title = {format_toml_value(bm["debian_title"])}',
        f'hyperos_title = {format_toml_value(bm["hyperos_title"])}',
        f'show_install_entry = {"true" if bm["show_install_entry"] else "false"}',
        "",
        "[macos]",
        f'os_profile = {format_toml_value(mac["os_profile"])}',
        f'camera_mode = {mac["camera_mode"]}',
        f'awdl_probe = {"true" if mac["awdl_probe"] else "false"}',
        f'uefi_watchdog = {mac["uefi_watchdog"]}',
        f'enable_sshd = {"true" if mac["enable_sshd"] else "false"}',
        f'ssh_public_key_file = {format_toml_value(mac["ssh_public_key_file"])}',
        f'disable_local_network_prompt = {"true" if mac["disable_local_network_prompt"] else "false"}',
        f'platform_sleep = {"true" if mac["platform_sleep"] else "false"}',
        "extra_boot_args = []",
        "drop_boot_args = []",
        "",
        "[firmware]",
        f'build_id = {format_toml_value(fw["build_id"])}',
        f'vendor_hw = {fw["vendor_hw"]}',
        f'disable_boot_guard = {"true" if fw["disable_boot_guard"] else "false"}',
        f'silent_dxe = {"true" if fw["silent_dxe"] else "false"}',
        "",
    ])


def cmd_doctor(args: argparse.Namespace) -> int:
    from tooling.linux.check_host import check_host

    scratch = args.scratch_data
    if scratch is not None and not scratch.is_file():
        alt = REPO_ROOT / "scratch-data.img"
        if alt.is_file():
            scratch = alt
    ok, rows = check_host(toolchain_dir=args.toolchain, macos_sdk=args.macos_sdk, scratch_data=scratch)
    for r in rows:
        print(f"[{r['status']:7s}] {r['item']:22s} {r['detail']}")
    return 0 if ok else 1


def cmd_config(args: argparse.Namespace) -> int:
    overrides = _extract_overrides(args)
    if args.cfg_cmd == "init":
        if args.random_identity:
            rnd = generate_random_identity()
            for k in ("serial_number", "unique_chip_id", "mlb_serial", "platform_uuid"):
                overrides.setdefault(k, rnd[k])
            overrides.setdefault("wifi_mac", "auto")
        res = resolve_profile(config_path=args.config, overrides=overrides)
        out_path = args.out or (REPO_ROOT / "configs/device.local.toml")
        rendered = _render_device_toml_from_resolved(res)
        if args.dry_run:
            print(rendered)
            return 0
        if out_path.exists() and not args.force:
            raise RepoError(f"{out_path} already exists (pass --force to overwrite)")
        write_text_lf(out_path, rendered)
        print(
            f"WROTE {out_path} (serial={res['identity']['serial_number']}, "
            f"ecid={res['identity']['unique_chip_id']}, wifi_mac={res['identity']['wifi_mac_hex']}, "
            f"ram={res['hardware']['ram_gb']}G, mode={res['storage']['mode']})"
        )
        return 0

    res = resolve_profile(config_path=args.config, overrides=overrides)
    for w in res["warnings"]:
        print(f"WARN: {w}", file=sys.stderr)
    if args.cfg_cmd == "validate":
        print(
            f"VALID: serial={res['identity']['serial_number']} ecid={res['identity']['unique_chip_id']} "
            f"mac={res['identity']['wifi_mac_hex']} ram={res['hardware']['ram_gb']}G "
            f"args_bytes={res['macos']['kernel_args_bytes']}/999 mode={res['storage']['mode']}"
        )
        return 0

    out_dir = args.out_dir or (REPO_ROOT / "out/resolved")
    paths = emit_resolved_artifacts(res, out_dir)
    print(f"RESOLVED -> {out_dir}")
    for k, p in paths.items():
        print(f"  {k}: {p}")
    return 0


def cmd_identity(args: argparse.Namespace) -> int:
    if args.id_cmd == "generate":
        print(json.dumps(generate_random_identity(), indent=2))
        return 0
    if args.id_cmd == "inspect":
        info = inspect_adt_identity(parse_adt(args.adt.read_bytes()))
        print(json.dumps(info, indent=2))
        return 0
    if args.id_cmd == "patch":
        res = resolve_profile(config_path=args.config, overrides=_extract_overrides(args))
        tree = apply_identity_to_adt(parse_adt(args.adt.read_bytes()), res)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(serialize_adt(tree))
        print(
            f"PATCHED ADT {args.output} (serial={res['identity']['serial_number']}, "
            f"ecid={res['identity']['unique_chip_id']}, mac={res['identity']['wifi_mac_hex']})"
        )
        return 0
    return 1


def cmd_fetch(args: argparse.Namespace) -> int:
    pins = load_toml(REPO_ROOT / "pins.toml")
    work = args.workdir / "src"
    steps = []
    for name in ("UniXNU", "UniXNU-sheng", "uefi-sheng"):
        spec = pins["source"][name]
        dst = work / name
        commit = spec["commit"]
        steps.append((name, spec["git"], commit, dst))
    for name, url, commit, dst in steps:
        if args.dry_run:
            print(f"[dry-run] git clone --recurse-submodules {url} {dst} && checkout {commit}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not (dst / ".git").exists():
            subprocess.run(["git", "clone", "--recurse-submodules", url, str(dst)], check=True)
        subprocess.run(["git", "-C", str(dst), "fetch", "--all", "--tags"], check=True)
        # GitHub keeps pinned commits reachable only by explicit SHA after an
        # upstream history rewrite; fetch the object when it is missing.
        probe = subprocess.run(
            ["git", "-C", str(dst), "cat-file", "-e", f"{commit}^{{commit}}"],
            capture_output=True,
        )
        if probe.returncode != 0:
            subprocess.run(["git", "-c", "fetch.recurseSubmodules=no", "-C", str(dst),
                           "fetch", "--no-recurse-submodules", "origin", commit], check=True)
        subprocess.run(["git", "-C", str(dst), "checkout", commit], check=True)
        subprocess.run(["git", "-C", str(dst), "submodule", "update", "--init", "--recursive"], check=True)
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    work = args.workdir
    core = args.unixnu or (work / "src/UniXNU")
    dev = args.device or (work / "src/UniXNU-sheng")
    uefi = args.uefi or (work / "src/uefi-sheng")
    resolved = resolve_profile(config_path=args.config, overrides=_extract_overrides(args))
    if not args.dry_run:
        emit_resolved_artifacts(resolved, REPO_ROOT / "out/resolved")

    target = args.target
    if target in ("rootfs", "all"):
        from tooling.linux.build_rootfs import build_rootfs
        from tooling.linux.patch_unixnu_linux import patch_sheng_board, patch_unixnu_core

        if not args.dry_run:
            patch_unixnu_core(core)
            patch_sheng_board(dev, resolved, core_dir=core)
        build_rootfs(unixnu_core=core, device_dir=dev, config_path=args.config, dry_run=args.dry_run)

    if target in ("gpu", "all"):
        if args.skip_gpu:
            required = ("NativeAdrenoMetal", "libvulkan_freedreno.dylib", "ShengAudio")
            missing = [name for name in required if not (work / "gpu-out" / name).is_file()]
            if missing:
                raise SystemExit(f"--skip-gpu requires cached gpu-out artifacts, missing: {', '.join(missing)}")
            print(f"SKIP: gpu addon (reusing cached {work / 'gpu-out'})")
        else:
            from tooling.linux.build_gpu_addon import build_gpu_and_audio

            build_gpu_and_audio(
                unixnu_core=core,
                device_dir=dev,
                workdir=work,
                macos_sdk=args.macos_sdk,
                base_gpuaddon=args.base_gpuaddon,
                base_trustcache=args.base_trustcache,
                dry_run=args.dry_run,
            )

    if target in ("uefi", "all"):
        from tooling.firmware.apply_uefi_patches import apply_uefi_patches
        from tooling.firmware.build_uefi import build_uefi

        if args.dry_run:
            print(f"[dry-run] patch & build UEFI at {uefi} (ram={resolved['hardware']['ram_gb']}G, keyboard={resolved['bootmenu']['enable_cover_keyboard']})")
        else:
            apply_uefi_patches(core, uefi, resolved)
            build_uefi(unixnu_core=core, device_dir=dev, uefi_dir=uefi, edk2_dir=uefi / "Mu_Basecore", config_path=args.config)

    if target in ("kernel", "all"):
        from tooling.linux.build_kernel import build_kernel

        kres = build_kernel(
            unixnu_core=core,
            device_dir=dev,
            toolchain=args.toolchain,
            macos_sdk=args.macos_sdk,
            uefi_dir=uefi,
            data_ramdisk=args.data_ramdisk,
            gpu_addon=args.base_gpuaddon or (work / "gpu-out/kernel.macho.gpuaddon"),
            trust_cache=args.base_trustcache or (work / "gpu-out/kernel.macho.trustcache"),
            config_path=args.config,
            resolved=resolved,
            dry_run=args.dry_run,
        )
        print(kres)

    if target in ("selector", "triboot", "all"):
        sel_dir = REPO_ROOT / "firmware/selector"
        if args.dry_run:
            print(f"[dry-run] make -C {sel_dir} && pack_triboot.py --stock-boot {args.stock_boot}")
        else:
            subprocess.run(["make", "-C", str(sel_dir)], check=True)
            if target in ("triboot", "all") and args.stock_boot and args.uefi_payload and args.output:
                from tooling.firmware.pack_triboot import pack_triboot_image

                out_bytes, info = pack_triboot_image(
                    args.stock_boot.read_bytes(),
                    (sel_dir / "build/selector.bin").read_bytes(),
                    args.uefi_payload.read_bytes(),
                )
                args.output.write_bytes(out_bytes)
                print(f"BUILT TRIBOOT {args.output}: {info}")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    subprocess.run([sys.executable, "-m", "compileall", "-q", "tooling", "scripts", "tests"], cwd=REPO_ROOT, check=True)
    subprocess.run([sys.executable, "scripts/check-privacy.py"], cwd=REPO_ROOT, check=True)
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=REPO_ROOT, check=True)
    if args.c_tests:
        subprocess.run(["make", "-C", str(REPO_ROOT / "firmware/selector"), "test"], check=True)
        subprocess.run(["make", "-C", str(REPO_ROOT / "firmware/drivers/ShengCoverKeyboardDxe"), "test"], check=True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="sheng-build", description="Xiaomi Pad 6S Pro (sheng) zero-macOS macOS 27.3 + 3-OS CLI")
    sub = ap.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check Linux zero-Xcode host prerequisites")
    p_doc.add_argument("--toolchain", type=Path, default=Path(os.environ.get("UNIXNU_TOOLCHAIN", "/opt/unixnu-linux")))
    p_doc.add_argument("--macos-sdk", type=Path, default=None)
    p_doc.add_argument("--scratch-data", type=Path, default=None)

    p_cfg = sub.add_parser("config", help="Initialize, validate, or resolve compile-time identity/hardware config")
    cfg_sub = p_cfg.add_subparsers(dest="cfg_cmd", required=True)
    p_ci = cfg_sub.add_parser("init", help="Create configs/device.local.toml")
    _add_override_flags(p_ci)
    p_ci.add_argument("--out", type=Path, default=None)
    p_ci.add_argument("--random-identity", action="store_true")
    p_ci.add_argument("--dry-run", action="store_true")
    p_ci.add_argument("--force", action="store_true")

    p_cv = cfg_sub.add_parser("validate", help="Validate config and boot-arg/partition safety guards")
    _add_override_flags(p_cv)

    p_cr = cfg_sub.add_parser("resolve", help="Resolve config and emit board.override.toml / unixnu.toml / build.env")
    _add_override_flags(p_cr)
    p_cr.add_argument("--out-dir", type=Path, default=None)

    p_id = sub.add_parser("identity", help="Generate, inspect, or re-stamp binary ADT identity")
    id_sub = p_id.add_subparsers(dest="id_cmd", required=True)
    id_sub.add_parser("generate", help="Generate fresh random synthetic serial/ECID/MLB/UUID/FNV-1a MAC")
    p_idi = id_sub.add_parser("inspect", help="Inspect identity in a binary kernel.macho.adt")
    p_idi.add_argument("adt", type=Path)
    p_idp = id_sub.add_parser("patch", help="Re-stamp identity into an existing kernel.macho.adt without rebuilding XNU")
    p_idp.add_argument("adt", type=Path)
    p_idp.add_argument("-o", "--output", type=Path, required=True)
    _add_override_flags(p_idp)

    p_tc = sub.add_parser("setup-toolchain", help="Run zero-Xcode Linux toolchain setup script")
    p_tc.add_argument("--dry-run", action="store_true")

    p_fe = sub.add_parser("fetch", help="Clone pinned upstream repositories from pins.toml")
    p_fe.add_argument("--workdir", type=Path, default=Path(os.environ.get("WORKDIR", str(Path.home() / "unixnu-sheng-build"))))
    p_fe.add_argument("--dry-run", action="store_true")

    p_bd = sub.add_parser("build", help="Build Linux rootfs, GPU addon, kernel, UEFI FD, selector, or combined tri-boot image")
    p_bd.add_argument("target", choices=["rootfs", "gpu", "kernel", "uefi", "selector", "triboot", "all"])
    p_bd.add_argument("--workdir", type=Path, default=Path(os.environ.get("WORKDIR", str(Path.home() / "unixnu-sheng-build"))))
    p_bd.add_argument("--unixnu", type=Path, default=None)
    p_bd.add_argument("--device", type=Path, default=None)
    p_bd.add_argument("--uefi", type=Path, default=None)
    p_bd.add_argument("--toolchain", type=Path, default=Path(os.environ.get("UNIXNU_TOOLCHAIN", "/opt/unixnu-linux")))
    p_bd.add_argument("--macos-sdk", type=Path, default=Path(os.environ.get("MACOS_SDK", "/opt/macos-sdk/MacOSX.sdk")))
    p_bd.add_argument("--data-ramdisk", type=Path, default=Path("scratch-data.img"))
    p_bd.add_argument("--base-gpuaddon", type=Path, default=None)
    p_bd.add_argument("--base-trustcache", type=Path, default=None)
    p_bd.add_argument("--stock-boot", type=Path, default=None)
    p_bd.add_argument("--uefi-payload", type=Path, default=None)
    p_bd.add_argument("-o", "--output", type=Path, default=None)
    p_bd.add_argument("--skip-gpu", action="store_true", help="Reuse cached work/gpu-out instead of rebuilding Mesa/Rust/Metal")
    p_bd.add_argument("--dry-run", action="store_true")
    _add_override_flags(p_bd)

    p_st = sub.add_parser("stage-esp", help="Stage /EFI/UniXNU/ onto ESP mountpoint or directory")
    p_st.add_argument("--esp-root", type=Path, required=True)
    p_st.add_argument("--payloads-src", type=Path, default=None)
    p_st.add_argument("--mcu-firmware", type=Path, default=None)
    p_st.add_argument("--logo-bmp", type=Path, default=None)
    p_st.add_argument("--config", type=Path, default=None)

    p_vr = sub.add_parser("verify", help="Run 7-gate verification across boot.img, ADT, payloads, and UEFI FVMAIN")
    p_vr.add_argument("--config", type=Path, default=None)
    p_vr.add_argument("--boot-img", type=Path, default=None)
    p_vr.add_argument("--triboot", action="store_true")
    p_vr.add_argument("--payload-img", type=Path, default=None)
    p_vr.add_argument("--esp-root", type=Path, default=None)
    p_vr.add_argument("--gpu-addon", type=Path, default=None)
    p_vr.add_argument("--trust-cache", type=Path, default=None)
    p_vr.add_argument("--adt", type=Path, default=None)
    p_vr.add_argument("--uefi", type=Path, default=None)

    p_fl = sub.add_parser("flash", help="Guarded fastboot launcher (RAM-boot first, boot_a only)")
    p_fl.add_argument("--serial", default=None)
    p_fl.add_argument("--dry-run", action="store_true")
    grp = p_fl.add_mutually_exclusive_group(required=True)
    grp.add_argument("--ram-boot", type=Path)
    grp.add_argument("--install-boot-a", type=Path)
    p_fl.add_argument("--partition", default="boot_a")
    p_fl.add_argument("--ack-ram-tested", action="store_true")

    p_ts = sub.add_parser("test", help="Run repo privacy scan, syntax check, and unit tests")
    p_ts.add_argument("--c-tests", action="store_true", help="Also run C99 ASan/UBSan host tests via make")

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "config":
        return cmd_config(args)
    if args.command == "identity":
        return cmd_identity(args)
    if args.command == "setup-toolchain":
        sh = REPO_ROOT / "tooling/linux/setup_toolchain.sh"
        if args.dry_run:
            print(f"[dry-run] bash {sh}")
            return 0
        subprocess.run(["bash", str(sh)], check=True)
        return 0
    if args.command == "fetch":
        return cmd_fetch(args)
    if args.command == "build":
        return cmd_build(args)
    if args.command == "stage-esp":
        from tooling.firmware.stage_esp import stage_esp_tree

        res = stage_esp_tree(
            esp_root=args.esp_root,
            payloads_src=args.payloads_src,
            mcu_firmware=args.mcu_firmware,
            logo_bmp=args.logo_bmp,
            config_path=args.config,
        )
        print(f"STAGED OK: {res}")
        return 0
    if args.command == "verify":
        from tooling.verify.verify_boot_gates import run_all_gates

        res = resolve_profile(config_path=args.config)
        rows = run_all_gates(
            resolved=res,
            boot_img=args.boot_img,
            payload_img=args.payload_img,
            esp_root=args.esp_root,
            gpu_addon=args.gpu_addon,
            trust_cache=args.trust_cache,
            adt_path=args.adt,
            uefi_dir=args.uefi,
            triboot=args.triboot,
        )
        for r in rows:
            print(f"[{r['status']}] {r['gate']}: {r['detail']}")
        return 0
    if args.command == "flash":
        from tooling.flash.guarded_flash import flash_boot_a, ram_boot_image

        if args.ram_boot:
            print("RAM-BOOT OK:", ram_boot_image(args.ram_boot, serial=args.serial, dry_run=args.dry_run))
        else:
            print(
                "FLASH OK:",
                flash_boot_a(
                    args.install_boot_a,
                    partition=args.partition,
                    serial=args.serial,
                    ack_ram_tested=args.ack_ram_tested,
                    dry_run=args.dry_run,
                ),
            )
        return 0
    if args.command == "test":
        return cmd_test(args)
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RepoError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
