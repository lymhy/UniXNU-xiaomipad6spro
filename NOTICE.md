# Notices, Provenance, and Upstream Credits

This repository is licensed under the **BSD-2-Clause Plus Patent License** (`BSD-2-Clause-Patent`). See [LICENSE](LICENSE) for full terms.

## Redistribution Policy

1. **Zero Apple Proprietary Binaries**: This repository distributes no macOS IPSW files, kernel caches, trust caches, APFS seeds, dyld shared caches, or SDK headers. Build tooling fetches open-source repositories and official IPSW assets locally from Apple CDN / upstream Git repositories without redistribution.
2. **Zero Vendor Firmware Blobs**: This repository distributes no Qualcomm DSP/modem/GPU firmware images (`.mbn`, `.bin`), Nanosic `MCU_Upgrade.bin` firmware binaries, or partition images (`.img`, `.fd`, `.bmp`). Users extract hardware firmware from their own device or official stock fastboot package locally at build/staging time.
3. **Zero GPL Contamination in BSD Targets**: XNU, UEFI DXEs, and pre-UEFI selector sources here are pure `BSD-2-Clause-Patent`. Kernel/Mesa patches live strictly as patch files against external checkouts (`pins.toml`) and keep their upstream project licenses when applied locally.

---

## Upstream Attribution & Credits

We gratefully recognize and thank every upstream project, maintainer, and contributor whose engineering makes Xiaomi Pad 6S Pro (`sheng`) macOS 27.3 and persistent 3-OS cold boot possible:

### Core Architecture & Xiaomi Pad 6S Pro (`sheng`) Port
- **[@UniXNU](https://github.com/UniXNU)** (`UniXNU/UniXNU`, `UniXNU/UniXNU-sheng`, `UniXNU/UniXNU-sm8550-common`, `UniXNU/DarwinBoot`, `UniXNU/AdrenoMetal`, `UniXNU/uefi-sheng`)
  - Maintainers & contributors: @rponeawa, @bluseliu50, @Jelly10086, @HuJK, @Allenwdk, @xVanTuring, @witheredAd, @zus12873, @IssacL04, @DinnerABC
  - Contributions consumed/pinned: Core UniXNU CLI & payload builder, `sheng` board port, SM8550 common SoC layer, `DarwinBoot` XNU loader, Adreno 740 / `AdrenoMetal` / `QcomIris` / `Ath12kWifi` / `QcaBluetooth` / `QcomDwc3` stack.

### Cross-Device Selector, Identity, GPU & Storage Engineering
- **[@lenzhang](https://github.com/lenzhang/UniXNU-xiaomipad8pro)** (`lenzhang/UniXNU-xiaomipad8pro`)
  - Contributors: @lenzhang, @SorasakiHinaHusband, @abiatarprado
  - Contributions credited:
    - Bare-metal pre-UEFI multi-OS selector architecture (`PIANO-UEFI-SEL1` metadata trailer contract) and `bootflag.h` SPMI SDAM state-machine & exhaustive C99 host test suite (`firmware/selector/`).
    - `/chosen/mac-address-wifi0` ADT fix eliminating the 5.0-second `libMobileGestalt` stall per query.
    - Architectural insights on `Storage.appex`, `CoreBrightness` physical backlight, GPU encode/reclaim pacing, and dual/tri-boot GPT layout safety (`unit-profile.py` discipline).
- **[@ALXP-DANIEL](https://github.com/ALXP-DANIEL)** (`xiaomi-pad-8-pro-development/android_device_xiaomi_piano-uefi`) — UEFI platform & `piano-uefi` multi-boot/hardware reference.
- **[@Shad0w23333](https://github.com/Shad0w23333)** (`UniXNU-Pagani_SM8750`, `Adreno830`) — Snapdragon SM8xxx bringup, watchdog, and GPU bringup reference.
- **[@slwyts](https://github.com/slwyts)** (`Project-SunUEFI`) — UEFI memory-map library lineage.

### UEFI Platform Base
- **[@Project-Silicium](https://github.com/Project-Silicium)** (`Mu-Silicium`, `UniXNU/uefi-sheng`)
  - Maintainers & contributors: @Robotix22, @N1kroks, @Daniel224455, @index986, @Statzar, @Kernel357
  - Open-source Project Mu / Silicium UEFI platform for Snapdragon devices.
- **[@microsoft](https://github.com/microsoft/mu_basecore)** (`microsoft/mu_basecore`) — Project Mu / EDK II core firmware base (BSD-2-Clause-Patent).

### Zero-macOS / Zero-Xcode Linux Build Toolchain & OS Internals
- **[@tpoechtrager](https://github.com/tpoechtrager/cctools-port)** (`tpoechtrager/cctools-port`, pinned tag `1030.6.3-ld64-956.6`) — Portable Apple `ld64-956.6` linker running natively on glibc Linux for linking XNU `mach_kernel`.
- **[@blacktop](https://github.com/blacktop/ipsw)** (`blacktop/ipsw`) — Pure-Go/Linux `ipsw fw aea` IPSW extraction & AEA decryption eliminating macOS `/usr/bin/aea`.
- **[@Droid-VM](https://github.com/Droid-VM)** (`macOS-DroidVM`) — @lateautumn233, @BigfootACA — macOS 27 / XNU 12377 bringup & KC research reference.
- **Mesa Freedreno / Turnip** (`mesa3d/mesa`), **LLVM / Clang / LLD**, and **Apple Open Source** (`apple-oss-distributions/xnu`, `lzfse`).
- **Xiaomi Pad 6S Pro (`sheng`) Mainline Linux & Nanosic WN8030 Community** — DTS hardware register maps, GENI I2C9 keyboard cover initialization parameters, and dual/tri-boot partitioning conventions.

---

## License Compatibility Summary

| Directory / Component | License | Origin |
|---|---|---|
| `tooling/`, `scripts/`, `tests/`, `docs/`, `skills/`, `configs/` | `BSD-2-Clause-Patent` | Original work in this repository |
| `firmware/drivers/ShengUfsBlockIoDxe/` | `BSD-2-Clause-Patent` | Open-source UFSHCI + SMMU DXE written for `sheng` |
| `firmware/drivers/ShengCoverKeyboardDxe/` | `BSD-2-Clause-Patent` | Open-source Nanosic WN8030 GENI I2C9 DXE & keymap |
| `firmware/selector/` | `BSD-2-Clause-Patent` | Adapted from `@lenzhang` (`UniXNU-xiaomipad8pro`) selector design with @UniXNU/`sheng` PMIC/FB parameters |
| `patches/board/`, `patches/xnu/`, `patches/optional/` | `BSD-2-Clause-Patent` (or target file license) | Delta patches against pinned external checkouts |
| `patches/adreno-mesa/` | `MIT` (Mesa Turnip patch) | Delta patch applied locally onto Mesa Turnip checkout |
