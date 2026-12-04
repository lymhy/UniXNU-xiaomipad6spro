# UniXNU-xiaomipad6spro (`sheng`)

> **macOS 27.3 (`26C5035r`) + Persistent 3-OS Cold Boot (`macOS 27.3` · `Debian Linux` · `HyperOS`) for Xiaomi Pad 6S Pro 12.4" (`sheng`, Snapdragon 8 Gen 2 / SM8550)**  
> **100% Zero-macOS / Zero-Xcode Linux Build · Compile-Time Device Identity · Open-Source UEFI Keyboard & UFS Drivers · Guarded Flashing**

[简体中文](README.zh-CN.md) · [Hardware Status](docs/STATUS.md) · [Roadmap & TODO](docs/TODO.md) · [Apple Continuity TODO](docs/APPLE-CONTINUITY-TODO.md) · [Zero-macOS Linux Build](docs/LINUX-BUILD.md) · [Identity & Config](docs/IDENTITY-AND-CONFIG.md)

---

## Why This Repository Is Structured Differently

This repository packages the complete, hardware-verified Xiaomi Pad 6S Pro (`sheng`) bringup stack into a reproducible, clean-room `BSD-2-Clause-Patent` engineering repository:

1. **100% Zero-macOS / Zero-Xcode Build Pipeline (`tooling/linux/`)**  
   Build the ~16.4 GiB `SHNGROOT` v2 `userdata-root.img` (via `blacktop/ipsw` Linux AEA decryption + pure-Python `udif.py` + native ELF `VerifiedRoot`), Adreno 740 GPU stack (Mesa Turnip + Rust `metal2vulkan` + `NativeAdrenoMetal.bundle` with pure-Python 4 KiB Mach-O ad-hoc signer `sign_macho_4k.py`), `ShengAudio.driver`, XNU 12377 (`cctools-port 1030.6.3-ld64-956.6`), EDK II `SILICIUM_UEFI.fd`, bare-metal selector, and combined 3-OS `boot.img` **entirely on glibc Linux (`x86_64` or `aarch64`)** — with transparent documentation of the only two external Apple inputs (`MacOSX.sdk` and a reusable ~20 MiB APFS Data seed).
2. **Compile-Time & CLI Parameterizable Identity / Hardware (`configs/device.example.toml`, `./sheng-build`)**  
   Instead of hardcoding one tablet's identity into committed files, generate or inject per-tablet `serial_number`, `unique_chip_id` (ECID), `mlb_serial`, `platform_uuid`, **auto-derived FNV-1a `mac-address-wifi0` matching `ShengEthernet.cpp`** (eliminating 5-second `libMobileGestalt` stalls), `8/12/16 GiB` RAM tier presets, GPT LBA bounds (`single` / `dualboot` / `triboot`), custom splash logo, and boot-menu tag style at build time — or re-stamp an existing `kernel.macho.adt` without relinking XNU.
3. **Hardware-Verified Persistent 3-OS Cold Boot (`boot_a`)**  
   Cold boots into a unified graphical UEFI menu (`macOS 27.3`, `Debian Linux`, `HyperOS`, `Fastboot`, `Restart`, `Power off`) via an open-source AArch64 bare-metal selector (`PIANO-UEFI-SEL1` + SPMI SDAM `0x7149`/`0x7148`) and open-source read-only `ShengUfsBlockIoDxe` (UFSHCI + `apps_smmu` stream `0x60` with `SHENG_VENDOR_HW=0`). Hardware **Vol-Up** bypasses straight to HyperOS; **Vol-Down** enters fastboot.
4. **Open-Source UEFI Magnetic Keyboard Cover Driver (`ShengCoverKeyboardDxe`)**  
   Drives the Nanosic WN8030 magnetic pogo-pin keyboard cover inside the UEFI boot menu over polled 1 MHz GENI I2C9 (`QUP2 SE1`), loads user-extracted `/EFI/UniXNU/MCU_Upgrade.bin`, enforces Hall lid/tablet gating, registers clean multi-instance `ConIn` via `AppendDevicePathInstance`, and tears down hardware on `ExitBootServices` so macOS handoff completes cleanly (`stage=7`, `err=0`, `i2c_fail=0`).
5. **Automated Safety Gates & Hygiene CI (`scripts/check-privacy.py`, `tests/`, `.github/workflows/ci.yml`)**  
   Every commit is checked by 7 post-build verification gates, Python + C99 ASan/UBSan host tests, protected-partition flash guards (`boot_a` only), and a strict automated scanner guaranteeing zero leaked personal serials, ECIDs, MACs, private IPs, keys, or proprietary blobs.

---

## Boot Architecture

```mermaid
flowchart TD
    ABL["Qualcomm ABL (boot_a ARM64 Image)"] --> SEL["Bare-metal sheng-selector (EL1, MMU off)"]
    SEL -->|"Vol-Down held"| FB["SPMI SDAM 0x7148 -> PSCI Fastboot"]
    SEL -->|"Vol-Up / recovery / OS switch flag"| HYP["Stock HyperOS Kernel (Android)"]
    SEL -->|"Default / macOS flag"| UEFI["BootShim + SILICIUM_UEFI.fd"]
    UEFI --> UFS["ShengUfsBlockIoDxe (ESP FAT32 read-only)"]
    UEFI --> KBD["ShengCoverKeyboardDxe (WN8030 I2C9 -> ConIn)"]
    UFS --> MENU["UniXNU Boot Menu (action tags + custom BMP splash)"]
    MENU -->|"macOS 27.3"| XNU["DarwinBoot -> XNU 12377 + Adreno740/Metal + SHNGROOT"]
    MENU -->|"Debian Linux"| DEB["Mainline Linux /EFI/Debian/Image"]
    MENU -->|"HyperOS / Fastboot / Power off"| PWR["SDAM 0x7149/0x7148 + PSCI Shutdown/Reset"]
```

---

## 60-Second Quickstart (Linux Host)

### 1. Configure Per-Device Identity & Hardware (`device.local.toml` — Gitignored)

```bash
# Option A: Generate a unique synthetic identity automatically (recommended)
./sheng-build config init --random-identity --ram-gb 12 --storage-mode triboot

# Option B: Specify custom serial, ECID, MLB, RAM tier, and GPT LBAs explicitly
./sheng-build config init \
  --serial-number "S6P0000001" \
  --unique-chip-id "0x1122334455667788" \
  --mlb-serial "S6P00000000000001" \
  --wifi-mac auto \
  --ram-gb 12 \
  --storage-mode triboot \
  --macos-first-lba 55523584 \
  --macos-last-lba 128584698 \
  --data-gib 210

# Inspect derived FNV-1a MAC, boot args length (<1000 B), and emit resolved build artifacts:
./sheng-build config validate
./sheng-build config resolve
```

You can also inspect or re-stamp an existing binary `kernel.macho.adt` without relinking XNU:

```bash
./sheng-build identity inspect out/Payloads/kernel.macho.adt
./sheng-build identity patch out/Payloads/kernel.macho.adt -o out/Payloads/kernel.macho.adt \
  --serial-number "S6P0000002" --unique-chip-id "0x2233445566778899" --wifi-mac auto
```

### 2. Bootstrap Zero-Xcode Linux Toolchain & Fetch Pinned Sources

```bash
./sheng-build doctor
./sheng-build fetch
./sheng-build setup-toolchain
```

### 3. Build, Verify & Non-Destructive RAM Test

```bash
./sheng-build build rootfs --dry-run
./sheng-build build all --stock-boot /path/to/stock_boot.img -o out/boot-triboot.img

# Run 7 automated gates (boot image, RootLayout, unixnu.toml <1000B & no data-reset, SHA-256, ADT identity, FVMAIN)
./sheng-build verify --boot-img out/boot-triboot.img --triboot --esp-root out/esp-staging --uefi "$WORKDIR/src/uefi-sheng"

# Always RAM-boot first (`fastboot boot`) before touching `boot_a`:
./sheng-build flash --ram-boot out/boot-triboot.img
```

---

## Hardware Support Summary (12 GiB Verified Baseline)

See [`docs/STATUS.md`](docs/STATUS.md) for measurements, boot arguments, and verification scope.

| Subsystem | Status | Notes |
|---|---|---|
| **3-OS Persistent Cold Boot (`boot_a`)** | ✅ Verified (Installed) | `sheng-selector` + `ShengUfsBlockIoDxe` + `unixnu.toml` (`macOS 27.3` / `Debian Linux` / `HyperOS`) |
| **UEFI Boot Menu & Magnetic Cover** | ✅ Verified (Installed) | `ShengCoverKeyboardDxe` (WN8030 I2C9), unified `action` tags, custom BMP logo/splash, Vol-Up/Down overrides |
| **Display & Adreno 740 GPU** | ✅ Verified (Installed) | 3048x2032 120 Hz BGRA (`dpu-scanout=2`), Mesa Turnip + `NativeAdrenoMetal` v11 (`XR10`, browser QoS, 192 MiB cap) |
| **UFS Storage (`SHNGROOT` v2 + Data)** | ✅ Verified (Installed) | Persistent APFS Data + Read-Only Verified Root on dedicated `macos` partition (`Storage.appex` patched) |
| **Audio & H.264/HEVC/VP9 Decode** | ✅ Verified (Installed) | ADSP 4-speaker HAL (`60 ms` lead) + Qualcomm Iris VPU hardware decode |
| **Wi-Fi (WCN7850) & Bluetooth** | ✅ Verified (Installed) | Mainline `ath12k` Wi-Fi (`en0` FNV-1a MAC) + QCA BT UART14 (`hci`); no `rapportd` local-network spam |
| **Keyboard Cover + Touchpad (macOS)** | ✅ Verified (Installed) | WN8030 I2C9 + Lid Hall gate (`07-lid-hall-gate`) + clean UEFI->macOS handoff (`stage=7`) |
| **Hardware Power Off (UEFI/macOS)** | ✅ Verified (Unplugged) | Clean PMIC shutdown with USB-C unplugged (hardware VBUS auto-wake occurs if USB-C power stays connected) |
| **Apple Continuity ("Apple 全家桶")** | 🟡 Partial / In Progress | `vmm-hide`, `campo`, `wifip2pd` sandbox grant & AWDL TX probe ready; see [APPLE-CONTINUITY-TODO.md](docs/APPLE-CONTINUITY-TODO.md) |
| **Camera / Iris Encode / Sleep / 8G&16G** | 🟡 Experimental / Opt-In | MMCX/GDSC/CCI probe (`sheng-camera`), E1 encode, `8/16G` RAM profiles; see [TODO.md](docs/TODO.md) |
| **Apple SEP (FaceTime / iMessage) / Stylus** | ❌ Unsupported | Hardware absence of genuine Apple Silicon SEP / Focus Stylus digitizer stack |

---

## Roadmap & Unfinished TODOs (Including Apple Continuity / "Apple 全家桶")

We document every remaining subsystem openly and technically — no hand-waving:

- **Master Project Roadmap**: [`docs/TODO.md`](docs/TODO.md) (Track A: Ecosystem/Continuity · Track B: Camera, Iris Video Encode E2+, `platform-sleep` suspend-to-RAM, 8/16 GiB RAM verification, MiPPS charge pump, DP Alt Mode, Stylus)
- **Apple Continuity Deep-Dive ("Apple 全家桶" TODO)**: [`docs/APPLE-CONTINUITY-TODO.md`](docs/APPLE-CONTINUITY-TODO.md)
  - `P0` ✅ **Done**: `vmm-hide=*,!watchdogd,!WindowServer`, `acm_fastsim=1`, FNV-1a-matched `mac-address-wifi0`, `com.apple.campo` restored, `rapportd` popup fix, `wifip2pd` sandbox grant, WCN7850 AWDL TX probe (`machdep.sheng_awdl_probe`).
  - `P1` 🟡 **Bluetooth / BLE Continuity**: RPA + LE Extended Advertising multi-slot validation -> Handoff, Universal Clipboard, Auto Unlock.
  - `P2` 🟡 **Native `awdl0` / P2P Wi-Fi (`wifip2pd` + `ath12k`)**: Unassociated AWDL Action/Data frame test (`machdep.sheng_awdl_probe=5`), virtual `awdl0` interface + `CARD_CAPABILITIES` + `wifip2pd` UserClient -> AirDrop, P2P AirPlay, Sidecar, Universal Control.
  - `P3` ⚠️ **Apple Services (`apsd` / Keychain / iCloud / SEP)**: Per-unit unique identity (`device.local.toml`) + FairPlay/Keychain persistence, while honestly noting Apple Silicon factory SEP boundaries for iMessage/FaceTime activation.

---

## Repository Layout

```text
├── configs/                # Synthetic device template (`device.example.toml`) & 8/12/16G RAM profiles
├── firmware/
│   ├── drivers/            # Open-source ShengUfsBlockIoDxe & ShengCoverKeyboardDxe (+ C99 ASan/UBSan tests)
│   └── selector/           # Pre-UEFI bare-metal AArch64 selector (PIANO-UEFI-SEL1 + bootflag.h + C99 tests)
├── patches/
│   ├── board/              # Clean, non-overlapping patches 01..08 over pinned UniXNU-sheng
│   ├── xnu/                # XNU kernel patch (sheng-deny-exec)
│   ├── adreno-mesa/        # Mesa Turnip browser BO cache & 500ms reclaim
│   ├── adreno-metal/       # NativeAdrenoMetal XR10, V11 function constants & WebKit GPU QoS
│   └── optional/           # Opt-in WCN7850 AWDL TX micro-probe & SM8550 Camera Stage-1 scaffolding
├── tooling/
│   ├── adt/                # Pure-Python Apple Device Tree binary codec & FNV-1a MAC matcher
│   ├── config/             # Compile-time profile resolver, boot-arg (<1000B) & GPT bounds validator
│   ├── linux/              # Zero-Xcode Linux host check, toolchain script, sign_macho_4k.py, rootfs/GPU/kernel builders
│   ├── firmware/           # Parameterized UEFI patcher, FVMAIN verifier, tri-boot packer, ESP stager
│   ├── verify/             # 7-gate automated verifier
│   ├── flash/              # Guarded fastboot controller (RAM-boot gate, boot_a allowlist)
│   └── macos/              # Post-install helpers (disable-local-network-prompt.sh)
├── scripts/                # Privacy/SPDX/LF hygiene scanner (`check-privacy.py`)
├── tests/                  # Full Python unit & CLI contract test suite
├── docs/                   # Status, Linux build, identity, tri-boot, keyboard, continuity & safety docs
├── skills/                 # Clean AI-agent installation guide (`skills/install-sheng-macos/SKILL.md`)
└── pins.toml               # Exact pinned upstream commits
```

---

## Acknowledgments & Credits

This project stands directly on the shoulders of open-source pioneers. We gratefully credit every upstream repository, maintainer, and contributor:

- **[@UniXNU](https://github.com/UniXNU)** (`UniXNU`, `UniXNU-sheng`, `UniXNU-sm8550-common`, `DarwinBoot`, `AdrenoMetal`, `uefi-sheng`) — **@rponeawa**, **@bluseliu50**, **@Jelly10086**, **@HuJK**, **@Allenwdk**, **@xVanTuring**, **@witheredAd**, **@zus12873**, **@IssacL04**, **@DinnerABC** — for the XNU Snapdragon bringup, `sheng` board port, QcomIris/AdrenoMetal/Turnip/Audio/Wi-Fi stack, `DarwinBoot`, and Linux toolchain patches.
- **[@lenzhang](https://github.com/lenzhang/UniXNU-xiaomipad8pro)** (`UniXNU-xiaomipad8pro`) — **@lenzhang** along with contributors **@SorasakiHinaHusband** and **@abiatarprado** — for originating the BSD-2-Clause-Patent pre-UEFI selector state machine (`bootflag.h`, `selector.c`, `selector_fdt.h`, exhaustive host C99 test methodology), the `/chosen/mac-address-wifi0` MobileGestalt stall fix, and deep architectural references on GPU pacing, `Storage.appex`, Continuity, and strict per-unit GPT layout safety.
- **[@ALXP-DANIEL](https://github.com/ALXP-DANIEL)** (`xiaomi-pad-8-pro-development/android_device_xiaomi_piano-uefi`) — for originating the `PIANO-UEFI-SEL1` metadata contract and kernel second-instruction redirect layout (`BSD-2-Clause-Patent`).
- **[@Project-Silicium](https://github.com/Project-Silicium)** (`Mu-Silicium`, `uefi-sheng`) — **@Robotix22**, **@N1kroks**, **@Daniel224455**, **@index986**, **@Statzar**, **@Kernel357** — and **[@microsoft](https://github.com/microsoft/mu_basecore)** (`mu_basecore`) for the Snapdragon Project Mu / EDK II UEFI foundation.
- **[@tpoechtrager](https://github.com/tpoechtrager/cctools-port)** (`cctools-port` `1030.6.3-ld64-956.6`) — for making Apple `ld64-956.6` run natively on Linux so XNU `mach_kernel` links without Xcode.
- **[@blacktop](https://github.com/blacktop/ipsw)** (`ipsw`) — for `ipsw fw aea` allowing `.dmg.aea` decryption natively on Linux without macOS `/usr/bin/aea`.
- **[@Droid-VM](https://github.com/Droid-VM/macOS-DroidVM)** — **@lateautumn233**, **@BigfootACA** — for macOS 27 / XNU 12377 bringup references.
- **[@Shad0w23333](https://github.com/Shad0w23333)** (`UniXNU-Pagani_SM8750`, `Adreno830`) & **[@slwyts](https://github.com/slwyts)** (`Project-SunUEFI`) — for Snapdragon SM8xxx & UEFI memory-map references.
- **Mesa Freedreno / Turnip** (`mesa3d/mesa`), **LLVM / Clang / LLD**, **Apple Open Source** (`apple-oss-distributions/xnu`, `lzfse`), and the **Xiaomi Pad 6S Pro (`sheng`) mainline Linux & Nanosic WN8030 community**.

See [`NOTICE.md`](NOTICE.md) for the complete license & provenance table.

---

## License

All original tooling, firmware drivers, selector sources, and documentation in this repository are licensed under **`BSD-2-Clause-Patent`** ([`LICENSE`](LICENSE)). Third-party patches (`patches/adreno-mesa/`, etc.) retain their upstream licenses when applied to external checkouts. Zero Apple binaries, zero vendor firmware, and zero personal device data are included.
