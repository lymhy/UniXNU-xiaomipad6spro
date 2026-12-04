#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host prerequisite checker for zero-macOS / zero-Xcode glibc Linux builds."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


REQUIRED_TOOLS = [
    ("python3", "Python 3.10+ interpreter"),
    ("git", "Git VCS"),
    ("ipsw", "blacktop/ipsw >= 3.1.500 for Linux `ipsw fw aea` decryption"),
    ("lzfse", "LZFSE decoder/encoder"),
    ("TianoCompress", "EDK II TianoCompress for UNXNFAT1 payload ramdisks"),
    ("mcopy", "mtools FAT image copier"),
    ("mformat", "mtools FAT image formatter"),
    ("dtc", "Device Tree Compiler"),
    ("zstd", "Zstandard compression"),
    ("openssl", "OpenSSL CLI + libcrypto dev headers"),
    ("meson", "Meson build system (Mesa Turnip)"),
    ("ninja", "Ninja build system"),
    ("rustc", "Rust compiler with aarch64-apple-darwin target"),
    ("aarch64-linux-gnu-gcc", "AArch64 bare-metal/ELF cross-compiler for pre-UEFI selector"),
]


def check_command_version(bin_path: str, args: list[str]) -> str:
    try:
        r = subprocess.run([bin_path, *args], capture_output=True, text=True, timeout=5)
        return (r.stdout + "\n" + r.stderr).strip()
    except Exception:
        return ""


def check_host(
    *,
    toolchain_dir: Path | None = None,
    macos_sdk: Path | None = None,
    scratch_data: Path | None = None,
) -> tuple[bool, list[dict[str, str]]]:
    rows: list[dict[str, str]] = []
    ok = True

    sys_name = platform.system()
    arch = platform.machine()
    rows.append({"item": "OS / Arch", "status": "OK", "detail": f"{sys_name} {arch}"})
    if sys_name != "Linux":
        rows.append({
            "item": "Linux host note",
            "status": "WARN",
            "detail": "Full zero-Xcode target builds run on glibc Linux (x86_64/aarch64); running host checks only here.",
        })

    for tool_name, desc in REQUIRED_TOOLS:
        found = shutil.which(tool_name)
        status = "OK" if found else "MISSING"
        if not found:
            ok = False
        rows.append({"item": tool_name, "status": status, "detail": found or desc})

    # Verify cctools-port ld64-956.6 (never ld64-609)
    ld_candidates = []
    if toolchain_dir:
        ld_candidates.append(toolchain_dir / "CommandLineTools/usr/bin/ld")
    if which_ld := shutil.which("ld"):
        ld_candidates.append(Path(which_ld))
    ld_checked = False
    for ld_p in ld_candidates:
        if ld_p.is_file():
            out = check_command_version(str(ld_p), ["-v"])
            if "ld64-956.6" in out:
                rows.append({"item": "ld64-956.6", "status": "OK", "detail": str(ld_p)})
                ld_checked = True
                break
            elif "ld64-609" in out:
                rows.append({
                    "item": "ld64-956.6",
                    "status": "FAIL",
                    "detail": f"{ld_p} is ld64-609 (causes kernel panic!); rebuild cctools-port tag 1030.6.3-ld64-956.6",
                })
                ok = False
                ld_checked = True
                break
    if not ld_checked:
        rows.append({"item": "ld64-956.6", "status": "MISSING", "detail": "Set UNIXNU_TOOLCHAIN or run setup_toolchain.sh"})
        ok = False

    # Check lld >= 24 for Mach-O userspace bundles
    lld_path = shutil.which("ld64.lld-24") or shutil.which("ld64.lld")
    if lld_path:
        rows.append({"item": "ld64.lld", "status": "OK", "detail": check_command_version(lld_path, ["--version"]).splitlines()[0]})
    else:
        rows.append({"item": "ld64.lld", "status": "MISSING", "detail": "Install lld-24 (ld64.lld) for arm64e userspace bundles"})
        ok = False

    # Check UniXNU patched clang (`__builtin_xnu_type_summary`)
    clang_path = (
        str(toolchain_dir / "llvm/bin/clang")
        if toolchain_dir and (toolchain_dir / "llvm/bin/clang").is_file()
        else shutil.which("clang")
    )
    if clang_path and sys_name == "Linux":
        r = subprocess.run(
            [clang_path, "-target", "arm64e-apple-ios27.0", "-E", "-"],
            input="#if __has_builtin(__builtin_xnu_type_summary)\nOK\n#endif\n",
            capture_output=True,
            text=True,
        )
        if "OK" in r.stdout:
            rows.append({"item": "XNU clang builtin", "status": "OK", "detail": clang_path})
        else:
            rows.append({"item": "XNU clang builtin", "status": "FAIL", "detail": f"{clang_path} lacks __builtin_xnu_type_summary"})
            ok = False

    # Optional external Apple inputs check
    sdk_p = macos_sdk or (Path(os.environ["MACOS_SDK"]) if "MACOS_SDK" in os.environ else None)
    if sdk_p:
        rows.append({
            "item": "MacOSX.sdk",
            "status": "OK" if sdk_p.is_dir() else "MISSING",
            "detail": str(sdk_p),
        })
        if not sdk_p.is_dir():
            ok = False
    else:
        rows.append({"item": "MacOSX.sdk", "status": "WARN", "detail": "Pass --macos-sdk or set MACOS_SDK before gpu/audio build"})

    if scratch_data:
        rows.append({
            "item": "scratch-data.img",
            "status": "OK" if scratch_data.is_file() else "MISSING",
            "detail": str(scratch_data),
        })

    return ok, rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify Linux zero-Xcode build prerequisites")
    ap.add_argument("--toolchain", type=Path, default=Path(os.environ.get("UNIXNU_TOOLCHAIN", "/opt/unixnu-linux")))
    ap.add_argument("--macos-sdk", type=Path, default=None)
    ap.add_argument("--scratch-data", type=Path, default=None)
    args = ap.parse_args(argv)

    ok, rows = check_host(toolchain_dir=args.toolchain, macos_sdk=args.macos_sdk, scratch_data=args.scratch_data)
    for r in rows:
        print(f"[{r['status']:7s}] {r['item']:22s} {r['detail']}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
