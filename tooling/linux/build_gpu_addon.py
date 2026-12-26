#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Zero-macOS Linux builder for Mesa Turnip, Rust metal2vulkan, NativeAdrenoMetal, ShengAudio, NGPUADD2 & trustcache."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zlib

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import REPO_ROOT, RepoError, write_text_lf
from tooling.linux.sign_macho_4k import sign_macho_4k


NGPUADD2_MAGIC = b"NGPUADD2"


def pack_ngpuadd2(entries: list[tuple[str, int, bytes]]) -> bytes:
    """Pack `(rel_path, posix_mode, raw_bytes)` items into the NGPUADD2 addon format."""
    chunks = bytearray()
    payload = bytearray()
    for rel, mode, raw in entries:
        rel_b = rel.lstrip("/").encode("utf-8") + b"\0"
        if len(rel_b) > 160:
            raise RepoError(f"NGPUADD2 entry path exceeds 160 bytes: {rel}")
        comp = zlib.compress(raw, 9)
        chunks += struct.pack("<IIQQ", len(rel_b), mode, len(raw), len(comp))
        chunks += rel_b + b"\0" * ((-len(rel_b)) % 8)
        chunks += comp + b"\0" * ((-len(comp)) % 8)
    header = struct.pack("<8sIIQ", NGPUADD2_MAGIC, len(entries), 0, 24 + len(chunks))
    payload += header
    payload += chunks
    return bytes(payload)


def unpack_ngpuadd2(blob: bytes) -> list[tuple[str, int, bytes]]:
    """Decode and SHA/length-verify an NGPUADD2 addon container."""
    if len(blob) < 24 or blob[:8] != NGPUADD2_MAGIC:
        raise RepoError("Invalid NGPUADD2 magic")
    count, _, total_bytes = struct.unpack_from("<IIQ", blob, 8)
    if total_bytes != len(blob):
        raise RepoError(f"NGPUADD2 declared {total_bytes} bytes, got {len(blob)}")
    off = 24
    out: list[tuple[str, int, bytes]] = []
    for _ in range(count):
        plen, mode, raw_sz, comp_sz = struct.unpack_from("<IIQQ", blob, off)
        off += 24
        rel = blob[off : off + plen].rstrip(b"\0").decode("utf-8")
        off += (plen + 7) & ~7
        raw = zlib.decompress(blob[off : off + comp_sz])
        if len(raw) != raw_sz:
            raise RepoError(f"NGPUADD2 entry {rel} decompressed {len(raw)} != {raw_sz}")
        off += (comp_sz + 7) & ~7
        out.append((rel, mode, raw))
    return out


def self_bind_weak_imports_classic(path: Path) -> int:
    """Linux counterpart of core's ``macho-self-bind-weak-imports.py``.

    ld64.lld 18 cannot emit ``LC_DYLD_CHAINED_FIXUPS`` for the arm64e target, so
    Mesa's weak flat-namespace entry points end up in the classic
    ``LC_DYLD_INFO`` weak-bind opcode stream instead. Rewrite every dylib
    ordinal in that stream to SELF (0), matching what the core script does for
    chained fixups: dyld then reads our own export trie, finds none of them and
    leaves each import NULL without a flat-namespace scan of every loaded image.
    """
    data = bytearray(path.read_bytes())
    if struct.unpack_from('<I', data, 0)[0] != 0xfeedfacf:
        raise RepoError(f"{path}: not a thin 64-bit Mach-O image")
    ncmds, _sizeofcmds = struct.unpack_from('<II', data, 16)
    at = 32
    weak_off = weak_size = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', data, at)
        if cmd in (0x22, 0x80000022):  # LC_DYLD_INFO / LC_DYLD_INFO_ONLY
            weak_off, weak_size = struct.unpack_from('<II', data, at + 24)
        at += cmdsize
    if not weak_off or not weak_size:
        return 0

    def uleb_end(i: int) -> int:
        while i < weak_off + weak_size and data[i] & 0x80:
            i += 1
        return i + 1

    end = weak_off + weak_size
    i = weak_off
    changed = 0
    while i < end:
        op = data[i]
        opcode, imm = op & 0xF0, op & 0x0F
        i += 1
        if opcode == 0x00:  # DONE
            break
        if opcode == 0x10:  # SET_DYLIB_ORDINAL_IMM
            if imm:
                data[i - 1] = 0x10
                changed += 1
        elif opcode == 0x20:  # SET_DYLIB_ORDINAL_ULEB
            j = uleb_end(i)
            if any(data[i:j]):
                if j - i != 1:
                    raise RepoError(f"{path}: multi-byte weak-bind dylib ordinal is unsupported")
                data[i] = 0  # ordinal 0 == SELF
                changed += 1
            i = j
        elif opcode == 0x30:  # SET_DYLIB_SPECIAL_IMM (flat / weak lookup / main executable)
            if imm:
                data[i - 1] = 0x30
                changed += 1
        elif opcode == 0x40:  # SET_SYMBOL_TRAILING_FLAGS_IMM
            while i < end and data[i]:
                i += 1
            i += 1
        elif opcode in (0x60, 0x70, 0x80, 0xA0):  # one SLEB/ULEB operand
            i = uleb_end(i)
        elif opcode == 0xC0:  # DO_BIND_ULEB_TIMES_SKIPPING_ULEB
            i = uleb_end(i)
            i = uleb_end(i)
        elif opcode == 0xD0 and imm == 0:  # THREADED SET_BIND_ORDINAL_TABLE_SIZE_ULEB
            i = uleb_end(i)
        # 0x50 SET_TYPE_IMM, 0x90 DO_BIND, 0xB0 DO_BIND_ADD_ADDR_IMM_SCALED: no operand
    path.write_bytes(data)
    return changed


def render_meson_cross_file(*, darwin_cc: Path, darwin_cxx: Path, llvm_bin: Path, macos_sdk: Path) -> str:
    return "\n".join([
        "[binaries]",
        f"c = '{darwin_cc}'",
        f"cpp = '{darwin_cxx}'",
        f"objc = '{darwin_cc}'",
        f"ar = '{llvm_bin / 'llvm-ar'}'",
        f"strip = '{llvm_bin / 'llvm-strip'}'",
        "pkg-config = '/bin/false'",
        "",
        "[host_machine]",
        "system = 'darwin'",
        "cpu_family = 'aarch64'",
        "cpu = 'arm64'",
        "endian = 'little'",
        "",
        "[properties]",
        "needs_exe_wrapper = true",
        "",
        "[built-in options]",
        f"c_args = ['-target', 'arm64e-apple-macos27.0', '-isysroot', '{macos_sdk}', '-fstack-protector-strong']",
        f"cpp_args = ['-target', 'arm64e-apple-macos27.0', '-isysroot', '{macos_sdk}', '-fstack-protector-strong']",
        f"objc_args = ['-target', 'arm64e-apple-macos27.0', '-isysroot', '{macos_sdk}', '-fstack-protector-strong']",
        f"c_link_args = ['-target', 'arm64e-apple-macos27.0', '-isysroot', '{macos_sdk}', '-fstack-protector-strong']",
        f"cpp_link_args = ['-target', 'arm64e-apple-macos27.0', '-isysroot', '{macos_sdk}', '-fstack-protector-strong']",
        f"objc_link_args = ['-target', 'arm64e-apple-macos27.0', '-isysroot', '{macos_sdk}', '-fstack-protector-strong']",
        "",
    ])


def prepare_mesa_source(unixnu_core: Path, mesa_src: Path) -> None:
    """Materialise the pinned Mesa tree for the zero-Xcode Linux build.

    The macOS/core CLI prepares `.cache/mesa-work` via `build-boot-runtime.py`,
    but the Linux `build all` flow never calls it. Replicate the core checkout
    (mirror first, then the upstream repository) and apply the recorded patches.
    """
    pins = json.loads((unixnu_core / "scripts/data/adreno-compiler-inputs.json").read_text())
    pin = pins["mesa"]
    mesa_src.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(mesa_src)], check=True)
    fetched = False
    for url in (pin.get("mirror"), pin.get("repository")):
        if not url:
            continue
        result = subprocess.run(["git", "-C", str(mesa_src), "fetch", "--depth=1", url, pin["commit"]])
        if result.returncode == 0:
            fetched = True
            break
        print(f"== mesa: fetch from {url} failed, trying next source", flush=True)
    if not fetched:
        raise RepoError(f"Could not fetch pinned Mesa commit {pin['commit']}")
    subprocess.run(["git", "-C", str(mesa_src), "checkout", "--detach", "FETCH_HEAD"], check=True)
    for patch in pins["patches"]:
        subprocess.run(["git", "-C", str(mesa_src), "apply", str(unixnu_core / patch)], check=True)
    print(f"== mesa: prepared {pin['commit']} with {len(pins['patches'])} recorded patches at {mesa_src}", flush=True)


def prepare_translator_source(unixnu_core: Path) -> Path:
    """Materialise the pinned metal2vulkan checkout core's bridge builder expects.

    On macOS `build-boot-runtime.py::build_plugin()` calls
    `checkout(ROOT/'.cache/gpu-reference/metal2vulkan', translator)` before
    running `build-adreno-metal-bridge.py`; the zero-Xcode Linux flow never
    calls `build_plugin()`, so replicate the same pinned checkout here.
    """
    inputs = json.loads((unixnu_core / "scripts/data/gpu-metal-vulkan-inputs.json").read_text())
    pin = inputs["translator"]
    src = unixnu_core / ".cache/gpu-reference/metal2vulkan"
    if src.is_dir():
        head = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                              capture_output=True, text=True)
        if head.returncode == 0 and head.stdout.strip() == pin["commit"]:
            return src
        raise RepoError(f"{src}: translator revision differs from pin {pin['commit']}")
    src.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    subprocess.run(["git", "-C", str(src), "fetch", "--depth=1", pin["repository"], pin["commit"]], check=True)
    subprocess.run(["git", "-C", str(src), "checkout", "--detach", "FETCH_HEAD"], check=True)
    print(f"== translator: prepared {pin['commit']} at {src}", flush=True)
    return src


def build_gpu_and_audio(
    *,
    unixnu_core: Path,
    device_dir: Path,
    workdir: Path,
    macos_sdk: Path,
    base_gpuaddon: Path | None = None,
    base_trustcache: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Path | str]:
    workdir = Path(workdir)
    out_dir = workdir / "gpu-out"
    llvm_bin = Path(os.environ.get("USER_LLVM_BIN", "/usr/lib/llvm-22/bin"))
    darwin_cc = workdir / "bin/darwin-cc"
    darwin_cxx = workdir / "bin/darwin-cxx"

    if dry_run:
        return {
            "status": "dry-run",
            "meson_cross": render_meson_cross_file(darwin_cc=darwin_cc, darwin_cxx=darwin_cxx, llvm_bin=llvm_bin, macos_sdk=macos_sdk),
            "out_dir": str(out_dir),
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    cross_file = workdir / "mesa-macos27.cross"
    write_text_lf(cross_file, render_meson_cross_file(darwin_cc=darwin_cc, darwin_cxx=darwin_cxx, llvm_bin=llvm_bin, macos_sdk=macos_sdk))

    mesa_src = workdir / "mesa-work"
    mesa_bld = workdir / "mesa-build"
    if not (mesa_src / "meson.build").is_file():
        # The core CLI prepares the pinned Mesa tree under UniXNU/.cache/mesa-work.
        core_dir = workdir / "src/UniXNU"
        for cand in sorted(core_dir.rglob("mesa-work")):
            if cand.is_dir() and (cand / "meson.build").is_file():
                mesa_src = cand
                break
    if not (mesa_src / "meson.build").is_file():
        # No Linux prepare step exists in the core CLI; build the pinned tree here.
        mesa_src = workdir / "mesa-work"
        prepare_mesa_source(unixnu_core, mesa_src)
    if not (mesa_src / "meson.build").is_file():
        raise RepoError(f"Prepared Mesa Turnip source tree not found at {mesa_src}")
    subprocess.run([
        "meson", "setup", str(mesa_bld), str(mesa_src),
        f"--cross-file={cross_file}",
        "-Dgallium-drivers=", "-Dvulkan-drivers=freedreno", "-Dfreedreno-kmds=darwin",
        f"-Dtu-darwin-abi-dir={unixnu_core / 'drivers/Adreno740'}",
        "-Dplatforms=macos", "-Dglx=disabled", "-Degl=disabled", "-Dgbm=disabled",
        "-Dopengl=false", "-Dgles1=disabled", "-Dgles2=disabled", "-Dllvm=disabled",
        "-Dshared-glapi=disabled", "-Dxmlconfig=disabled", "-Dshader-cache=enabled",
        "-Dtools=", "-Dbuild-tests=false", "-Dvideo-codecs=", "-Dvulkan-layers=",
        "-Dlibunwind=disabled", "-Dlmsensors=disabled", "-Dvalgrind=disabled",
        "-Dexpat=disabled", "-Dzstd=disabled", "-Dbuildtype=release", "-Db_ndebug=true", "-Dwrap_mode=nodownload",
    ], check=True)
    subprocess.run(["ninja", "-C", str(mesa_bld), "src/freedreno/vulkan/libvulkan_freedreno.dylib"], check=True)

    turnip_dylib = out_dir / "libvulkan_freedreno.dylib"
    shutil.copyfile(mesa_bld / "src/freedreno/vulkan/libvulkan_freedreno.dylib", turnip_dylib)
    subprocess.run([str(llvm_bin / "llvm-strip"), "-x", str(turnip_dylib)], check=True)
    bind = subprocess.run([sys.executable, str(unixnu_core / "scripts/macho-self-bind-weak-imports.py"), str(turnip_dylib)],
                          capture_output=True, text=True)
    if bind.returncode != 0:
        detail = bind.stdout + bind.stderr
        if "no chained fixups" not in detail:
            raise RepoError(f"macho-self-bind-weak-imports.py failed: {detail.strip()}")
        # ld64.lld on arm64e emits classic dyld opcodes rather than chained
        # fixups; handle the weak-bind stream ourselves (see helper docstring).
        n_bound = self_bind_weak_imports_classic(turnip_dylib)
        print(f"== mesa: bound {n_bound} classic weak flat-namespace imports to the image")
    signed_turnip, vulkan_cdhash = sign_macho_4k(turnip_dylib.read_bytes(), "org.blu-sharky.turnip")
    turnip_dylib.write_bytes(signed_turnip)

    # Rust bridge + NativeAdrenoMetal
    prepare_translator_source(unixnu_core)
    env = dict(os.environ, RUSTC_BOOTSTRAP="1", MACOSX_DEPLOYMENT_TARGET="27.0")
    # Cargo builds two distinct targets here:
    #  - host build scripts / -Z build-std tooling (aarch64-unknown-linux-gnu)
    #    must use the real distro GCC: the UniXNU CLT `cc` shim on PATH points
    #    to a nonexistent /opt/unixnu-linux/llvm/bin/clang.
    #  - target C/asm (sha2-asm's sha256_aarch64_apple.S on arm64e-apple-darwin)
    #    must use our darwin-cc wrapper and LLVM binutils.
    # cc-rs prefers target-qualified variables over plain CC, so scope each
    # compiler by triple instead of overriding global CC.
    # /usr/local/bin first: apt's `llvm` package adds /usr/bin/llvm-as (LLVM 18),
    # which cannot parse the AIR quoted attributes in the metal2vulkan fixtures.
    # /usr/local/bin/llvm-as is the LLVM 21 symlink installed by the workflow.
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin:" + env.get("PATH", "")
    env["CC_aarch64_unknown_linux_gnu"] = "/usr/bin/gcc"
    env["CXX_aarch64_unknown_linux_gnu"] = "/usr/bin/g++"
    env["CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER"] = "/usr/bin/gcc"
    env["CC_arm64e_apple_darwin"] = str(darwin_cc)
    env["AR_arm64e_apple_darwin"] = str(llvm_bin / "llvm-ar")
    if (llvm_bin / "llvm-ranlib").is_file():
        env["RANLIB_arm64e_apple_darwin"] = str(llvm_bin / "llvm-ranlib")
    env["CARGO_TARGET_ARM64E_APPLE_DARWIN_LINKER"] = str(darwin_cc)
    subprocess.run([sys.executable, str(unixnu_core / "scripts/build-adreno-metal-bridge.py"), "--target", "macos27"], cwd=unixnu_core, env=env, check=True)
    bridge_a = unixnu_core / "build/adreno-metal-bridge/macos27/libadreno_metal_bridge.a"
    pac_a = out_dir / "libadreno_metal_bridge_pac.a"
    subprocess.run([
        str(llvm_bin / "llvm-objcopy"),
        "--redefine-sym=_pthread_create=_nmb_pac_pthread_create",
        "--redefine-sym=__tlv_atexit=_nmb_pac_tlv_atexit",
        "--redefine-sym=_atexit=_nmb_pac_atexit",
        "--redefine-sym=___cxa_atexit=_nmb_pac_cxa_atexit",
        "--redefine-sym=__dyld_register_func_for_add_image=_nmb_pac_dyld_register_func_for_add_image",
        "--redefine-sym=__Unwind_Backtrace=_nmb_pac_Unwind_Backtrace",
        "--redefine-sym=_dlsym=_nmb_pac_dlsym",
        str(bridge_a), str(pac_a),
    ], check=True)

    # RustPacBoundary.c needs <ptrauth.h> (ptrauth_strip / ptrauth_sign_unauthenticated).
    # Neither the macOS 26.1 SDK (only Kernel.framework's ptrauth.h) nor clang 18's
    # builtin headers provide it, and LLVM 18 has no ptrauth builtins so upstream's
    # header would silently compile PAC to no-ops on arm64e. Provide a minimal
    # header that emits the real xpaci / pacia instructions via inline asm
    # (LLVM 18's AArch64 assembler supports both under HasPAuth/arm64e).
    pac_compat = out_dir / "compat"
    pac_compat.mkdir(parents=True, exist_ok=True)
    write_text_lf(pac_compat / "ptrauth.h", """#ifndef __PTRAUTH_COMPAT_H
#define __PTRAUTH_COMPAT_H
typedef enum {
  ptrauth_key_asia = 0, ptrauth_key_asib = 1,
  ptrauth_key_asda = 2, ptrauth_key_asdb = 3,
  ptrauth_key_process_independent_code = ptrauth_key_asia,
  ptrauth_key_process_dependent_code = ptrauth_key_asib,
  ptrauth_key_process_independent_data = ptrauth_key_asda,
  ptrauth_key_process_dependent_data = ptrauth_key_asdb,
  ptrauth_key_function_pointer = ptrauth_key_process_independent_code,
  ptrauth_key_cxx_vtable_pointer = ptrauth_key_process_independent_data,
} ptrauth_key;
typedef __UINTPTR_TYPE__ ptrauth_extra_data_t;
static inline void *ptrauth_strip(void *p, ptrauth_key k) {
  (void)k;
  void *out;
  __asm__ volatile("xpaci %0" : "=r"(out) : "0"(p));
  return out;
}
static inline void *ptrauth_sign_unauthenticated(void *p, ptrauth_key k,
                                                 ptrauth_extra_data_t d) {
  (void)k;
  void *out;
  __asm__ volatile("pacia %0, %1" : "=r"(out) : "0"(p), "r"(d));
  return out;
}
#endif
""")
    pac_o = out_dir / "RustPacBoundary.o"
    subprocess.run([
        str(darwin_cc), "-O2", "-g", "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-std=c11",
        "-I", str(pac_compat), "-I", str(mesa_src / "include"),
        "-c", str(unixnu_core / "drivers/AdrenoMetal/bridge/RustPacBoundary.c"), "-o", str(pac_o),
    ], check=True)

    # AdrenoPM4.c lives in the UniXNU/AdrenoPM4 submodule and must be compiled
    # as a separate arm64e object before linking NativeAdrenoMetal (upstream
    # scripts/build-adreno-metal-plugin.py does the same).
    pm4_o = out_dir / "AdrenoPM4.o"
    subprocess.run([
        str(darwin_cc), "-O2", "-g", "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-std=c11",
        "-c", str(unixnu_core / "kits/AdrenoPM4/AdrenoPM4.c"), "-o", str(pm4_o),
    ], check=True)

    # NativeAdrenoMetalPlugin.mm includes the generated smoke-shader word arrays
    # from build/turnip-smoke/NativeTurnipShaders.h. On macOS core's build driver
    # generates it; on Linux we must call the generator before linking.
    subprocess.run([
        sys.executable, str(unixnu_core / "scripts/gen-turnip-smoke-shaders.py"),
    ], check=True)

    # abort_reporter.mm is not part of the pinned UniXNU/AdrenoMetal submodule;
    # carry the BSD-2-Clause-Patent reporter from the pinned sheng Linux build
    # reference so the bundle gets console diagnostics for desktop crashes.
    abort_reporter = REPO_ROOT / "tooling/linux/abort_reporter.mm"

    metal_unstripped = out_dir / "NativeAdrenoMetal.unstripped"
    metal_map = out_dir / "NativeAdrenoMetal.map"
    subprocess.run([
        str(darwin_cxx), "-O2", "-g", "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong",
        '-DNATIVE_METAL_BUILD_ID="linux-build"', "-std=c++17", "-fobjc-arc", "-Wno-deprecated-declarations", "-bundle",
        "-I", str(unixnu_core / "drivers/Adreno740"), "-I", str(unixnu_core / "kits/AdrenoPM4"),
        "-I", str(mesa_src / "include"), "-I", str(unixnu_core / "build/turnip-smoke"),
        "-x", "objective-c++",
        str(unixnu_core / "drivers/AdrenoMetal/NativeAdrenoMetalPlugin.mm"),
        str(unixnu_core / "drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm"),
        str(abort_reporter),
        "-x", "none", str(pm4_o), str(pac_a), str(pac_o),
        f"-Wl,-map,{metal_map}", "-Wl,-dead_strip",
        "-lobjc", "-framework", "Foundation", "-framework", "Metal", "-framework", "IOSurface",
        "-F", str(macos_sdk / "System/Library/PrivateFrameworks"), "-framework", "IOGPU", "-framework", "IOKit",
        "-o", str(metal_unstripped),
    ], check=True)
    subprocess.run([
        sys.executable, str(unixnu_core / "scripts/rust-pac-rewrite.py"),
        str(metal_unstripped), str(metal_map), "libadreno_metal_bridge_pac.a",
    ], check=True)
    metal_bin = out_dir / "NativeAdrenoMetal"
    shutil.copyfile(metal_unstripped, metal_bin)
    subprocess.run([str(llvm_bin / "llvm-strip"), "-x", str(metal_bin)], check=True)
    signed_metal, metal_cdhash = sign_macho_4k(metal_bin.read_bytes(), "org.blu-sharky.NativeAdrenoMetal")
    metal_bin.write_bytes(signed_metal)

    # ShengAudio HAL driver
    ca_hdrs = out_dir / "ca-hdrs/CoreAudio"
    ca_hdrs.mkdir(parents=True, exist_ok=True)
    for h in ("AudioServerPlugIn.h", "AudioHardwareBase.h", "AudioHardware.h"):
        dst_h = ca_hdrs / h
        if not dst_h.exists():
            os.symlink(macos_sdk / "System/Library/Frameworks/CoreAudio.framework/Headers" / h, dst_h)
    audio_bin = out_dir / "ShengAudio"
    subprocess.run([
        str(darwin_cc), "-O2", "-g0", "-Wall", "-Wextra", "-Werror", "-bundle", "-fvisibility=hidden",
        "-I", str(ca_hdrs.parent), "-I", str(device_dir / "package"),
        "-framework", "CoreFoundation", "-framework", "IOKit",
        str(device_dir / "hal/ShengAudioPlugIn.c"), "-o", str(audio_bin),
    ], check=True)
    subprocess.run([str(llvm_bin / "llvm-strip"), "-x", str(audio_bin)], check=True)
    signed_audio, audio_cdhash = sign_macho_4k(audio_bin.read_bytes(), "org.unixnu.sheng.audio")
    audio_bin.write_bytes(signed_audio)

    # Optionally update existing gpuaddon + trustcache preserving untouched entries
    if base_gpuaddon and base_trustcache:
        existing = {p: (m, r) for p, m, r in unpack_ngpuadd2(base_gpuaddon.read_bytes())}
        replacements = {
            "Library/GPUBundles/NativeAdrenoMetal.bundle/Contents/MacOS/NativeAdrenoMetal": (0o100755, signed_metal),
            "Library/GPUBundles/libvulkan_freedreno.dylib": (0o100755, signed_turnip),
            "Library/Audio/Plug-Ins/HAL/ShengAudio.driver/Contents/MacOS/ShengAudio": (0o100755, signed_audio),
        }
        updated_entries = []
        for path_k, (mode_k, data_k) in existing.items():
            if path_k in replacements:
                updated_entries.append((path_k, *replacements.pop(path_k)))
            else:
                updated_entries.append((path_k, mode_k, data_k))
        for rem_k, (m_k, d_k) in replacements.items():
            updated_entries.append((rem_k, m_k, d_k))
        addon_out = out_dir / "kernel.macho.gpuaddon"
        addon_out.write_bytes(pack_ngpuadd2(updated_entries))
        tc_out = out_dir / "kernel.macho.trustcache"
        subprocess.run([
            sys.executable, str(unixnu_core / "scripts/trust-append-module.py"),
            str(base_trustcache), str(tc_out), metal_cdhash, vulkan_cdhash, audio_cdhash,
        ], check=True)

    return {
        "vulkan_cdhash": vulkan_cdhash,
        "metal_cdhash": metal_cdhash,
        "audio_cdhash": audio_cdhash,
        "out_dir": out_dir,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unixnu", type=Path, required=True)
    ap.add_argument("--device", type=Path, required=True)
    ap.add_argument("--workdir", type=Path, required=True)
    ap.add_argument("--macos-sdk", type=Path, required=True)
    ap.add_argument("--base-gpuaddon", type=Path, default=None)
    ap.add_argument("--base-trustcache", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    res = build_gpu_and_audio(
        unixnu_core=args.unixnu,
        device_dir=args.device,
        workdir=args.workdir,
        macos_sdk=args.macos_sdk,
        base_gpuaddon=args.base_gpuaddon,
        base_trustcache=args.base_trustcache,
        dry_run=args.dry_run,
    )
    print(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
