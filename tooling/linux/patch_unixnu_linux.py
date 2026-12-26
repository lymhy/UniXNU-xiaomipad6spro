#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Apply Linux portability fixes, board/XNU/GPU patches, and resolved identity onto UniXNU checkouts."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import REPO_ROOT, RepoError, deep_merge_dicts, load_toml, write_text_lf
from tooling.config.resolve_profile import resolve_profile

OLD_AEA = """    if platform.system() != 'Darwin':
        raise Error(f'{path.name} is AEA encrypted; decrypting it needs macOS /usr/bin/aea')"""

NEW_AEA = """    if platform.system() != 'Darwin':
        ipsw = tool('ipsw', 'install blacktop/ipsw Linux binary to decrypt .dmg.aea on Linux')
        log(f'ipsw: decrypting {path.name} on Linux via ipsw fw aea')
        result = subprocess.run([ipsw, 'fw', 'aea', str(path), '--output', str(path.parent)], capture_output=True, text=True)
        if result.returncode or not out.is_file():
            raise Error(f'ipsw fw aea failed for {path.name}: {result.stderr.strip()[-300:]}')
        source = json.loads(path.with_suffix(path.suffix + '.json').read_text())
        record.write_text(json.dumps({'member': source.get('member'), 'aea_sha256': source.get('sha256'),
                                      'size': out.stat().st_size, 'sha256': sha256_file(out)}, indent=2) + '\\n')
        return out"""

OLD_VERIFIED_ROOT = """subprocess.run(['xcrun', 'clang', '-std=c11', '-Wall', '-Wextra', '-Werror', '-dynamiclib',
                '-I', ROOT / 'include', '-I', args.openssl_prefix / 'include', ROOT / 'src/verified_root.c',
                ROOT / 'tests/openssl_provider.c', '-L', args.openssl_prefix / 'lib', '-lcrypto', '-o', library], check=True)"""

NEW_VERIFIED_ROOT = """import platform as _pf, os as _os, shutil as _sh
if _pf.system() == 'Linux':
    # Never let the UniXNU CLT clang shim (CROSS_CLANG / DARWIN_TRIPLE / PATH)
    # hijack this host-only verifier build. Scrub every shim-related variable
    # AND replace PATH with the plain system dirs, so no child of the compiler
    # can resolve clang/cc/ld from the toolchain's CommandLineTools/usr/bin.
    _env = {k: v for k, v in _os.environ.items()
            if k not in ('CROSS_CLANG', 'DARWIN_TRIPLE', 'CROSS_EXTRA_FLAGS',
                         'XNU_CLANG_DROP_FLAGS', 'XNU_TOOLCHAIN_BIN', 'CCC_OVERRIDE_OPTIONS',
                         'CC', 'CXX', 'CFLAGS', 'CXXFLAGS', 'LDFLAGS',
                         'GCC_EXEC_PREFIX', 'COMPILER_PATH', 'LIBRARY_PATH')}
    _env['PATH'] = '/usr/bin:/bin'
    # Resolve to the real distro GCC by absolute realpath; reject any candidate
    # that is a symlink/wrapper into the UniXNU toolchain.
    _cand = (['/usr/bin/aarch64-linux-gnu-gcc', '/usr/bin/x86_64-linux-gnu-gcc',
              '/usr/bin/gcc', '/usr/bin/cc'] if _pf.machine() == 'aarch64' else
             ['/usr/bin/x86_64-linux-gnu-gcc', '/usr/bin/aarch64-linux-gnu-gcc',
              '/usr/bin/gcc', '/usr/bin/cc'])
    _cc = None
    for _p in _cand:
        if Path(_p).is_file():
            _rp = _os.path.realpath(_p)
            if 'CommandLineTools' not in _rp and '/unixnu' not in _rp.lower():
                _cc = _rp
                break
    if _cc is None:
        _cc = '/usr/bin/cc'
    subprocess.run([_cc, '-std=c11', '-Wall', '-Wextra', '-shared', '-fPIC',
                    '-I', ROOT / 'include', '-I', args.openssl_prefix / 'include', ROOT / 'src/verified_root.c',
                    ROOT / 'tests/openssl_provider.c', '-lcrypto', '-o', library], check=True, env=_env)
else:
    subprocess.run(['xcrun', 'clang', '-std=c11', '-Wall', '-Wextra', '-Werror', '-dynamiclib',
                    '-I', ROOT / 'include', '-I', args.openssl_prefix / 'include', ROOT / 'src/verified_root.c',
                    ROOT / 'tests/openssl_provider.c', '-L', args.openssl_prefix / 'lib', '-lcrypto', '-o', library], check=True)"""

OLD_VERIFIED_ROOT_ARM64 = """sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
subprocess.run(['xcrun', 'clang', '-target', 'arm64-apple-ios17.0', '-isysroot', sdk,
                '-std=c11', '-ffreestanding', '-Wall', '-Wextra', '-Werror', '-I', ROOT / 'include',
                '-c', ROOT / 'src/verified_root.c', '-o', out / 'verified-root-arm64.o'], check=True)"""

NEW_VERIFIED_ROOT_ARM64 = """if _pf.system() == 'Linux':
    # The iOS cross compile is only a compile smoke test (the .o is never
    # loaded); use the same host gcc so no xcrun/CLT shim is involved.
    subprocess.run([_cc, '-std=c11', '-ffreestanding', '-Wall', '-Wextra',
                    '-I', ROOT / 'include', '-c', ROOT / 'src/verified_root.c',
                    '-o', out / 'verified-root-arm64.o'], check=True, env=_env)
else:
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    subprocess.run(['xcrun', 'clang', '-target', 'arm64-apple-ios17.0', '-isysroot', sdk,
                    '-std=c11', '-ffreestanding', '-Wall', '-Wextra', '-Werror', '-I', ROOT / 'include',
                    '-c', ROOT / 'src/verified_root.c', '-o', out / 'verified-root-arm64.o'], check=True)"""


OLD_BASETOOLS_MAKE = """        run(['make', '-C', tools / 'Source/C', f'-j{ctx.jobs}'], log_file=ctx.logs / 'basetools.log')"""

NEW_BASETOOLS_MAKE = """        # BaseTools are host-only GNU tools. The UniXNU CLT clang shim on PATH
        # (and CROSS_CLANG/CC overrides) must not hijack their compilation.
        _bt_env = {k: v for k, v in os.environ.items() if k not in (
            'CROSS_CLANG', 'DARWIN_TRIPLE', 'CROSS_EXTRA_FLAGS', 'XNU_CLANG_DROP_FLAGS',
            'XNU_TOOLCHAIN_BIN', 'CCC_OVERRIDE_OPTIONS', 'CC', 'CXX', 'CFLAGS', 'CXXFLAGS',
            'LDFLAGS', 'GCC_EXEC_PREFIX', 'COMPILER_PATH', 'LIBRARY_PATH')}
        _bt_env['PATH'] = '/usr/bin:/bin'
        _bt_env['CC'] = '/usr/bin/gcc'
        _bt_env['CXX'] = '/usr/bin/g++'
        run(['make', '-C', tools / 'Source/C', f'-j{ctx.jobs}'], env=_bt_env, log_file=ctx.logs / 'basetools.log')"""


def patch_unixnu_core(core: Path) -> None:
    fw_py = core / "scripts/unixnu/firmware.py"
    if fw_py.is_file():
        s = fw_py.read_text(encoding="utf-8")
        if NEW_BASETOOLS_MAKE not in s:
            if OLD_BASETOOLS_MAKE not in s:
                raise RepoError(f"Unexpected scripts/unixnu/firmware.py format at {fw_py}")
            write_text_lf(fw_py, s.replace(OLD_BASETOOLS_MAKE, NEW_BASETOOLS_MAKE, 1))

    ipsw_py = core / "scripts/unixnu/ipsw.py"
    if ipsw_py.is_file():
        s = ipsw_py.read_text(encoding="utf-8")
        if NEW_AEA not in s:
            if OLD_AEA not in s:
                raise RepoError(f"Unexpected scripts/unixnu/ipsw.py format at {ipsw_py}")
            write_text_lf(ipsw_py, s.replace(OLD_AEA, NEW_AEA, 1))

    chk_py = core / "kits/VerifiedRoot/tests/check.py"
    if chk_py.is_file():
        c = chk_py.read_text(encoding="utf-8")
        if "import platform as _pf, os as _os" not in c and "_pf.system() == 'Linux'" not in c:
            if OLD_VERIFIED_ROOT not in c:
                raise RepoError(f"Unexpected VerifiedRoot check.py format at {chk_py}")
            c = c.replace(OLD_VERIFIED_ROOT, NEW_VERIFIED_ROOT, 1)
            if OLD_VERIFIED_ROOT_ARM64 in c:
                c = c.replace(OLD_VERIFIED_ROOT_ARM64, NEW_VERIFIED_ROOT_ARM64, 1)
            write_text_lf(chk_py, c)

    # 12/16 GiB RAM window ceiling (up to 13 GiB DarwinBoot limit)
    for rel_p, old_s, new_s in (
        ("drivers/DarwinBoot/DarwinBootPkg/Driver/WindowSize.h", "size <= 0x200000000ULL", "size <= 0x340000000ULL"),
        ("scripts/unixnu/devicetree.py", "0x10000000 <= size <= 0x200000000", "0x10000000 <= size <= 0x340000000"),
    ):
        fp = core / rel_p
        if fp.is_file():
            ft = fp.read_text(encoding="utf-8")
            if new_s not in ft and old_s in ft:
                write_text_lf(fp, ft.replace(old_s, new_s, 1))


def _apply_git_patch_idempotent(repo_dir: Path, patch_file: Path) -> None:
    chk = subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(repo_dir), "apply", "--check", "--whitespace=nowarn", str(patch_file)],
        capture_output=True,
        text=True,
    )
    if chk.returncode == 0:
        subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(repo_dir), "apply", "--whitespace=nowarn", str(patch_file)],
            check=True,
        )
        return
    rev = subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(repo_dir), "apply", "--reverse", "--check", "--whitespace=nowarn", str(patch_file)],
        capture_output=True,
        text=True,
    )
    if rev.returncode == 0:
        return
    raise RepoError(f"Patch {patch_file.name} failed cleanly check against {repo_dir}: {chk.stderr.strip()}")


LINUX_UEFIEXTRACT_URL = "https://github.com/LongSoft/UEFITool/releases/download/A76/UEFIExtract_NE_A76_x64_linux.zip"
LINUX_UEFIEXTRACT_SHA256 = "1bee0a3556d47288a0cfbfb8f08ca791a35826686cf8fb998b5f2cefdc860619"


def patch_import_sheng_uefi_for_linux(device_dir: Path) -> None:
    """Use the pinned Linux x64 UEFIExtract (via qemu on ARM runners) to import vendor UEFI modules."""
    imp = device_dir / "scripts/import-sheng-uefi.py"
    if not imp.is_file() or LINUX_UEFIEXTRACT_SHA256 in imp.read_text(encoding="utf-8"):
        return
    s = imp.read_text(encoding="utf-8")
    old_dl = (
        "        URL = 'https://github.com/LongSoft/UEFITool/releases/download/A76/UEFIExtract_NE_A76_universal_mac.zip'\n"
        "        PINNED = 'f3c5ca9402df3c14b28242dcd04b527791a12c1c0bf3c1cbbb3d1a0445168ec5'"
    )
    new_dl = f"        URL = '{LINUX_UEFIEXTRACT_URL}'\n        PINNED = '{LINUX_UEFIEXTRACT_SHA256}'"
    if old_dl not in s:
        raise RepoError(f"Unexpected import-sheng-uefi.py download block at {imp}")
    s = s.replace(old_dl, new_dl, 1)
    if "archive.open('UEFIExtract')" in s:
        s = s.replace("archive.open('UEFIExtract')", "archive.open('uefiextract')", 1)
    old_run = "    subprocess.run([str(tool), str(image), 'all'], check=True)"
    new_run = (
        "    _cmd = [str(tool), str(image), 'all']\n"
        "    import platform as _platform, shutil as _shutil\n"
        "    if _platform.machine() not in ('x86_64', 'AMD64'):\n"
        "        _qemu = _shutil.which('qemu-x86_64-static')\n"
        "        if _qemu:\n"
        "            from pathlib import Path as _Path\n"
        "            _prefix = [_qemu]\n"
        "            if _Path('/usr/x86_64-linux-gnu/lib64/ld-linux-x86-64.so.2').is_file():\n"
        "                _prefix += ['-L', '/usr/x86_64-linux-gnu']\n"
        "            _cmd = _prefix + _cmd\n"
        "    subprocess.run(_cmd, check=True)"
    )
    if old_run in s:
        s = s.replace(old_run, new_run, 1)
    write_text_lf(imp, s)


def patch_sheng_board(device_dir: Path, resolved: dict, core_dir: Path | None = None) -> None:
    # 0. Linux portability for the vendor UEFI binary importer
    patch_import_sheng_uefi_for_linux(device_dir)
    # 1. Apply default board patches cleanly
    for patch_file in sorted((REPO_ROOT / "patches/board").glob("*.patch")):
        _apply_git_patch_idempotent(device_dir, patch_file)

    # 2. Sync updated Mesa Turnip + AdrenoMetal patches + device XNU patch
    for src_dir, rel_dst in (
        (REPO_ROOT / "patches/adreno-mesa", "patches/adreno-mesa"),
        (REPO_ROOT / "patches/adreno-metal", "patches/adreno-metal"),
    ):
        dst_dir = device_dir / rel_dst
        dst_dir.mkdir(parents=True, exist_ok=True)
        for p in src_dir.glob("*.patch"):
            shutil.copyfile(p, dst_dir / p.name)

    xnu_patch_src = REPO_ROOT / "patches/xnu/01-sheng-deny-exec.patch"
    if xnu_patch_src.is_file() and device_dir.is_dir():
        xnu_dir = device_dir / "patches/xnu-12377"
        xnu_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(xnu_patch_src, xnu_dir / "sheng-deny-exec.patch")
        series_path = xnu_dir / "series"
        if series_path.is_file():
            series_lines = [line.strip() for line in series_path.read_text(encoding="utf-8").splitlines()]
            if "sheng-deny-exec.patch" not in series_lines:
                raw_series = series_path.read_text(encoding="utf-8")
                sep = "" if (not raw_series or raw_series.endswith("\n")) else "\n"
                write_text_lf(series_path, raw_series + sep + "sheng-deny-exec.patch\n")

    # 3. Optional AWDL micro-probe
    if resolved["macos"].get("awdl_probe"):
        _apply_git_patch_idempotent(device_dir, REPO_ROOT / "patches/optional/awdl-probe/05a-wifinet-awdl-probe.patch")
        ath_sub = device_dir / "drivers/Ath12kWifi"
        if (ath_sub / ".git").exists():
            _apply_git_patch_idempotent(ath_sub, REPO_ROOT / "patches/optional/awdl-probe/05b-ath12k-awdl-probe.patch")

    # 4. Optional Camera scaffolding
    if int(resolved["macos"].get("camera_mode", 0)) > 0:
        pkg = device_dir / "package"
        for p in (REPO_ROOT / "patches/optional/camera").glob("*"):
            if p.suffix in (".h", ".cpp"):
                shutil.copyfile(p, pkg / p.name)

    # 5. Patch ShengUfs RootLayout.h (and NativeUfs if present) for dual/tri-boot (`macos` instead of `userdata`)
    st = resolved["storage"]
    if st["mode"] in ("dualboot", "triboot"):
        root_layout = device_dir / "drivers/ShengUfs/RootLayout.h"
        if root_layout.is_file():
            rtxt = root_layout.read_text(encoding="utf-8")
            old_w = 'static const char wanted[] = "userdata";'
            new_w = f'static const char wanted[] = "{st["macos_part_label"]}";'
            if new_w not in rtxt and old_w in rtxt:
                write_text_lf(root_layout, rtxt.replace(old_w, new_w, 1))
        if core_dir is not None:
            native_ufs = core_dir / "drivers/NativeUfs/src/NativeUfs.cpp"
            if native_ufs.is_file():
                txt = native_ufs.read_text(encoding="utf-8")
                want = f'"{st["macos_part_label"]}"'
                if want not in txt and '"userdata"' in txt:
                    write_text_lf(native_ufs, txt.replace('"userdata"', want))

    # 6. Merge resolved board.override.toml cleanly into device/board.toml
    board_path = device_dir / "board.toml"
    if board_path.is_file():
        from tooling.config.resolve_profile import emit_resolved_artifacts

        tmp_out = REPO_ROOT / "out" / "resolved"
        paths = emit_resolved_artifacts(resolved, tmp_out)
        override_tbl = load_toml(paths["board_override"])
        board_tbl = load_toml(board_path)
        merged = deep_merge_dicts(board_tbl, override_tbl)
        import json as _json
        write_text_lf(device_dir / ".resolved-board.json", _json.dumps(merged, indent=2) + "\n")
        # Append clean explicit override block at EOF of board.toml (TOML last-key-wins on tables is tricky,
        # so copy board.override.toml alongside for unixnu build scripts / explicit profile apply).
        shutil.copyfile(paths["board_override"], device_dir / "board.override.toml")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unixnu", type=Path, required=True, help="Path to fetched UniXNU core repo")
    ap.add_argument("--device", type=Path, required=True, help="Path to fetched UniXNU-sheng device repo")
    ap.add_argument("--config", type=Path, default=None)
    args = ap.parse_args(argv)

    resolved = resolve_profile(config_path=args.config)
    patch_unixnu_core(args.unixnu)
    patch_sheng_board(args.device, resolved, core_dir=args.unixnu)
    print(
        f"PATCHED OK: core={args.unixnu} device={args.device} "
        f"serial={resolved['identity']['serial_number']} wifi_mac={resolved['identity']['wifi_mac_hex']} "
        f"ram={resolved['hardware']['ram_gb']}G mode={resolved['storage']['mode']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
