# Master Project Roadmap & TODO List

This document tracks every incomplete engineering milestone across **two tracks**:
- **Track A**: Apple Continuity & Ecosystem Integration ("Apple 全家桶" — deep technical spec in [`docs/APPLE-CONTINUITY-TODO.md`](APPLE-CONTINUITY-TODO.md))
- **Track B**: Hardware & Platform Bringup on Xiaomi Pad 6S Pro (`sheng`, SM8550)

Priority tiers: `P0` (critical stability/prereqs), `P1` (high user value, clear path), `P2` (major subsystem bringup), `P3` (hardware-gated / long-term research).

---

## Track A — Apple Continuity & Ecosystem ("Apple 全家桶" Summary)

Full milestone checklist, kernel constraints, and verification commands live in [`docs/APPLE-CONTINUITY-TODO.md`](APPLE-CONTINUITY-TODO.md).

| ID | Priority | Feature | Current State | Remaining Engineering Work |
|---|---|---|---|---|
| **A0** | `P0` | Identity & sandbox foundations (`vmm-hide`, `acm_fastsim`, FNV-1a Wi-Fi MAC, `campo`, `rapportd` fix, `wifip2pd` sandbox grant, WCN7850 AWDL probe) | ✅ Done | Integrated into default build (`05`, `06`, `disable-local-network-prompt.sh`, opt-in `optional/awdl-probe`). |
| **A1** | `P1` | **BLE Continuity (Handoff, Universal Clipboard, Auto Unlock)** | 🟡 Partial | Verify WCN7850 Resolvable Private Address (RPA) rotation + multi-slot LE Extended Advertising in `QcaBluetooth` & `bluetoothd`; add live Continuity BLE frame logs. |
| **A2** | `P2` | **AWDL TX Radio Path (`WCN7850` / `ath12k`)** | 🟡 Probe Built | Run `sudo sysctl -w machdep.sheng_awdl_probe=5` on live hardware to confirm unassociated Action/Data TX completion via `WMI_MGMT_TX_SEND_CMDID` & `TO_FW+RAW`. |
| **A3** | `P2` | **Native `awdl0` Interface (`AirDrop`, `P2P AirPlay`, `Universal Control`)** | ❌ Not Started | Implement `ShengAwdlInterface` over `ath12k` multi-VIF + `wifip2pd` IOKit UserClient + extended `CARD_CAPABILITIES` (avoiding 207-virtual Skywalk KPI break). |
| **A4** | `P2` | **Sidecar & Screen MirroringTX** | ❌ Blocked on A3 + B2 | Depends on working `awdl0` (`A3`) AND QcomIris hardware H.264/HEVC VideoToolbox encoder (`B2`). |
| **A5** | `P3` | **Apple ID / iCloud / `apsd` Push / Keychain** | 🟡 Unverified per-unit | Requires unique compile-time `serial_number`/`unique_chip_id`/`mlb_serial`/`platform_uuid` + validating `AppleKeyStore` / `passd` keybag behavior without hardware SEP. |
| **A6** | `P3` | **iMessage / FaceTime Factory SEP Attestation** | ❌ Hardware Boundary | Authentic Apple Silicon SEP hardware keys do not exist on SM8550; clearly scoped as non-goal unless user supplies valid Mac activation tokens. |

---

## Track B — Hardware & Platform TODO

| ID | Priority | Feature | Current State | Remaining Engineering Work & Exit Criteria |
|---|---|---|---|---|
| **B1** | `P1` | **Hardware Suspend-to-RAM (`platform-sleep`)** | ❌ Disabled (`false` default) | Diagnose DarkWake -> `platform-sleep` loop (~7 cycles entering fastboot). Isolate `ShengSleep.cpp`, PMIC wake masks, Wi-Fi/BT suspend hooks (`sheng_wifi_net_will_sleep`/`did_wake` already exported), and display panel power-off sequencing. |
| **B2** | `P1` | **QcomIris Hardware Video Encode (`E2+`)** | 🟡 Dormant E1 scaffolding | `drivers/QcomIris/kernel/VtHost.cpp` carries latent H.264/HEVC encode logic. Expose VideoToolbox encoder inventory (`VTRegisterVideoEncoder`), wire IOSurface NV12/P010 encode input, and pass 1080p30 PSNR/drop-free CI tests. |
| **B3** | `P2` | **MIPI CSI-2 Camera Bringup (`S5KJN1` rear + `OV32D40` front)** | 🟡 Opt-in L1/L2 scaffolding | `patches/optional/camera/` implements `ShengMmVotes`, CAMCC/TITAN_TOP GDSC, TLMM allowlist, and CCI/bitbang chip-ID readback (`sheng-camera=2`). Next steps: CSIPHY + CSID + IFE RDI0 RAW10 DMA + userspace `CMIOExtension` software ISP + Camera app preview. |
| **B4** | `P1` | **8 GiB & 16 GiB RAM Hardware Sign-Off** | 🟡 Profile presets ready | `configs/profiles/ram-8g.toml` (`0x130000000`, `78848` vnodes) & `ram-16g.toml` (`0x340000000`, `212992` vnodes) are ready. Needs persistent `boot_a` sign-off on physical 8 GiB and 16 GiB Xiaomi Pad 6S Pro units. |
| **B5** | `P2` | **Xiaomi 120W MiPPS Fast Charging & 80% Charge Cap** | 🟡 Partial | Standard 5 V / 9 V USB PD works; implement MiPPS / charge-pump object negotiation and user-configurable 80% SoC hold toggle without tripping PMIC safety timers. |
| **B6** | `P2` | **USB-C DisplayPort Alt Mode (`QMP DP PHY`)** | ❌ Not Started | Add SM8550 QMP USB-C DP PHY + Type-C PD SVDM mux driver and secondary `IOMFB` external display output (`dpu` DP controller). |
| **B7** | `P3` | **Mainline Kernel Patch Upstreaming** | 🟡 Local patches cleanly separated | Upstream `01..08` board fixes, `01-sheng-deny-exec.patch`, `ShengUfsBlockIoDxe`, and `ShengCoverKeyboardDxe` to `@UniXNU` (`UniXNU-sheng` / `uefi-sheng`) and contribute Linux `ipsw fw aea` / `sign_macho_4k.py` recipes to `@UniXNU/UniXNU`. |
| **B8** | `P3` | **Xiaomi Focus Stylus Input** | ❌ Not Supported | Documented low priority; requires reverse-engineering proprietary Xiaomi/Goodix active pen telemetry over touch SPI/I2C and publishing `IOHIDStylus` reports. |
