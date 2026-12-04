# Zero-macOS / Zero-Xcode Linux Build Guide (`glibc Linux x86_64` or `aarch64`)

Everything in the Xiaomi Pad 6S Pro (`sheng`) macOS 27.3 + 3-OS build runs natively on **glibc Linux** with zero macOS host and zero Xcode required.

---

## 1. Host Prerequisites & External Inputs

### Host Environment
- **OS**: glibc Linux (`x86_64` or `aarch64` — Debian, Ubuntu, Fedora, Arch, openSUSE)
- **Python**: `>= 3.10` (zero `pip` packages needed)
- **Disk**: `>= 90 GiB` free for full `SHNGROOT` v2 IPSW extraction + kernel/GPU build (`>= 25 GiB` for kernel/UEFI incremental builds)
- **RAM**: `>= 8 GiB` (`>= 12 GiB` recommended if building XNU Clang from source; use `-DLLVM_PARALLEL_LINK_JOBS=1`)

### Transparent Note on the Only Two External Apple Inputs
All kernel, EFI, GPU, Audio HAL, rootfs verification, and selector code builds cleanly from public sources on Linux except two compact Apple-format inputs you supply locally:
1. **`MacOSX.sdk`** (headers + `.tbd` stubs for macOS 27): needed **only** for cross-compiling userspace `NativeAdrenoMetal.bundle`, Mesa Turnip (`libvulkan_freedreno.dylib`), and `ShengAudio.driver` — **not** needed for `SHNGROOT` rootfs or XNU kernel compilation.
2. **APFS Data Seed (`scratch-data.img` / `data.dbr`, ~20 MiB)**: Linux has no `newfs_apfs` binary, so reuse one ~20 MiB blank APFS seed archive across all subsequent Linux builds (`--data-ramdisk`).

---

## 2. One-Shot Toolchain Setup

```bash
./sheng-build fetch
./sheng-build setup-toolchain
./sheng-build doctor --macos-sdk /path/to/MacOSX.sdk --scratch-data /path/to/scratch-data.img
```

What `tooling/linux/setup_toolchain.sh` enforces:
- **XNU-patched LLVM/Clang**: built with `llvm-xnu-builtin-type.patch` (`__builtin_xnu_type_summary`).
- **`cctools-port` pinned strictly to tag `1030.6.3-ld64-956.6`**: **NEVER** use `master` (`ld64-609`, which causes immediate kernel panic on boot) and **NEVER** use `ld64.lld` for XNU (rejects `-kernel`).
- **LLD >= 24 (`ld64.lld`) + `darwin-cc`/`darwin-cxx`**: used exclusively for userspace `arm64e` Mach-O bundles (`LC_DYLD_CHAINED_FIXUPS` + `-Wl,-map` for `rust-pac-rewrite.py`).
- **`blacktop/ipsw` (`>= 3.1.500`)**: runs `ipsw fw aea` on Linux, eliminating macOS `/usr/bin/aea`.
- **`lzfse` + `TianoCompress`**: decodes IPSW UDIF images and compresses `UNXNFAT1` payload disks.

---

## 3. Build Stages

### 3.1 Configure Compile-Time Device Identity

```bash
./sheng-build config init --random-identity --ram-gb 12 --storage-mode triboot
./sheng-build config validate
./sheng-build config resolve
```

### 3.2 `SHNGROOT` v2 RootFS (`userdata-root.img`)

`tooling/linux/patch_unixnu_linux.py` and `tooling/linux/build_rootfs.py` apply two portability fixes onto `UniXNU`:
1. `scripts/unixnu/ipsw.py`: routes `.dmg.aea` decryption through `ipsw fw aea`.
2. `kits/VerifiedRoot/tests/check.py`: compiles the `VerifiedRoot` shared library on Linux with `cc -shared -fPIC -lcrypto`.

Then pure-Python `udif.py` + `lzfse` materialize the raw `OS`, `SystemOS`, and `App` partitions, compute RSA-3072 `.vroot` hash trees, and assemble `userdata-root.img` (`SHNGROOT` v2 header + SHA-256 verified).

### 3.3 Userspace GPU & Audio (`NGPUADD2` + `trustcache`)

`tooling/linux/build_gpu_addon.py` cross-compiles:
- Mesa Turnip (`libvulkan_freedreno.dylib`, patched via `patches/adreno-mesa/`)
- Rust `metal2vulkan` static archive (`arm64e-apple-darwin`), PAC symbol rename, `RustPacBoundary.c`, `NativeAdrenoMetal.bundle` (patched via `patches/adreno-metal/`) + `rust-pac-rewrite.py`
- `ShengAudio.driver` HAL plugin (`hal/ShengAudioPlugIn.c`)

Every binary is ad-hoc signed natively on Linux via [`tooling/linux/sign_macho_4k.py`](../tooling/linux/sign_macho_4k.py) (`CS_ADHOC`, 4 KiB page shift `12`, CodeDirectory `0x20400`), packed into `NGPUADD2`, and its 40-char CDHashes are appended to `kernel.macho.trustcache`.

### 3.4 XNU Kernel & Incremental Relink

`tooling/linux/build_kernel.py` compiles and links XNU 12377 using `$CLT_PREFIX/bin/ld` (`ld64-956.6`), and **ALWAYS** runs `seal-source-crypto-kernel.py` **twice**:
1. Once immediately after XNU link (`mach.development.bcm2837.unstripped`)
2. Once again after prelink (`kernel.macho`)

Skipping either seal triggers a `corecrypto` POST panic at boot.

### 3.5 UEFI FD & Pre-UEFI Selector `boot.img`

`tooling/firmware/apply_uefi_patches.py`, `build_uefi.py`, and `pack_triboot.py` compile `SILICIUM_UEFI.fd` (verifying `FVMAIN` contains `ShengUfsBlockIoDxe`, `ShengCoverKeyboardDxe`, `ShengKeyInputDxe`, `DarwinBoot`, `UniXNU` and omits `ShengBootGuardDxe`) and wrap stock HyperOS `boot.img` with `firmware/selector/build/selector.bin`.

---

## 4. Troubleshooting Matrix

| Symptom | Cause | Fix |
|---|---|---|
| `ld64.lld: unknown argument '-kernel'` | Kernel linked with `ld64.lld` | Ensure `$CLT_PREFIX/bin/ld` (`ld64-956.6`) is first on `PATH` |
| Kernel panics immediately after boot | Built `cctools-port master` (`ld64-609`) | Rebuild `cctools-port` strictly at tag `1030.6.3-ld64-956.6` |
| `undeclared '__builtin_xnu_type_summary'` | Used distro Clang for XNU | Export `CROSS_CLANG=$UNIXNU_TOOLCHAIN/llvm/bin/clang` |
| `corecrypto` POST panic on boot | Missed a crypto seal pass | Run `seal-source-crypto-kernel.py` after BOTH XNU link AND prelink |
| `WindowServer` `EXC_ARM_PAC_FAIL` | Missing `rust-pac-rewrite.py` or `-Wl,-map` | Build with `lld-24 -Wl,-map` and run `rust-pac-rewrite.py` |
| AMFI `Code Signature Invalid` | 16 KiB pages or stale `trustcache` | Re-sign via `sign_macho_4k.py` (`4 KiB`) and append CDHashes to `trustcache` |
| `ipsw fw aea` cross-FS rename error | Extracted `.aea` into `/tmp` on tmpfs | Always extract into workspace on same filesystem |
