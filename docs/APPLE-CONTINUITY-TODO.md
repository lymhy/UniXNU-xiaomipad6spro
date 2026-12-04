# Apple Continuity ("Apple 全家桶") Technical TODO & Architecture

This document explains **what is already working**, **why each missing Apple ecosystem feature currently fails**, and the exact **step-by-step engineering milestones** required to bring Apple Continuity features to Xiaomi Pad 6S Pro (`sheng`, SM8550, WCN7850) running macOS 27.3.

---

## 1. Completed Foundations (`P0` ✅)

These prerequisites are already implemented and integrated into our default build:

1. **Identity Coherence & No 5-Second Stall (`ShengEthernet.cpp` + `resolve_profile.py`)**:
   - `/chosen/mac-address-wifi0` is automatically derived via the exact 64-bit FNV-1a formula of `/chosen/unique-chip-id` (`ShengEthernet.cpp:57-68`), matching the `en0` MAC address presented to `IONetworkingFamily` and `IOTimeSyncFamily`.
   - Every unit can compile or re-stamp its own unique `serial-number`, `unique-chip-id` (ECID), `mlb-serial-number`, and `system-uuid` via `./sheng-build config init` or `./sheng-build identity patch`.
2. **Hypervisor Signature Hiding (`05-boot-watchdog-vmm-hide-and-campo.patch`)**:
   - Sets built-in boot arg `vmm-hide=*,!watchdogd,!WindowServer` so FairPlay/AuthKit/Identity daemons (`adid`, `fairplayd`, `fairplaydeviceidentityd`, `akd`, `apsd`, `identityservicesd`, `sharingd`, etc.) do not immediately abort on `vmm-present=1`, while keeping `WindowServer` / `watchdogd` behavior stable.
   - Enables `acm_fastsim=1` (AppleCredentialManager) and keeps `com.apple.campo` enabled.
3. **`wifip2pd` Sandbox Grant (`06-wifi-events-rodata-and-wifip2pd-grant.patch`)**:
   - Adds `wifip2pd` to `NativeSandboxGrantProcess` on `ShengWifiInterface` so Apple's AWDL/P2P daemon is permitted by macOS sandbox policy to open `ShengWifiUserClient`.
4. **`rapportd` Local Network Permission Prompt Suppression (`tooling/macos/disable-local-network-prompt.sh`)**:
   - Clean, reversible override in `/Library/Preferences/FeatureFlags/Domain/NetworkExtension.plist` (`macos_local_network -> Enabled = false`) eliminates recurring permission dialogs during local-network / AirPlay / Continuity probing.
5. **Opt-In WCN7850 Raw AWDL Frame Micro-Probe (`patches/optional/awdl-probe/`)**:
   - Exposes `machdep.sheng_awdl_probe` (`1..5`) and `machdep.sheng_awdl_probe_result` inside `ath12k` (`WCN7850`) with zero steady-state overhead when `macos.awdl_probe = true` is selected.

---

## 2. Unfinished Milestones (`P1` – `P3` TODO)

### `P1`: Bluetooth Low Energy (BLE) Continuity — Handoff, Universal Clipboard, Auto Unlock, Instant Hotspot

- **Current Architecture (`QcaBluetooth` + `BluetoothProbe`)**:
  - Runs WCN7850 over QUP2 SE6 (`UART14`, `0x898000`, SMMU bypass stream `0x423`) with a patched `bluetoothd` userland capability adapter.
- **What Breaks Today**:
  - Classic BT & basic BLE scan/GATT connect work, but Continuity requires simultaneous **Resolvable Private Address (RPA)** generation/resolution, **multiple LE Extended Advertising sets** (Handoff/Nearby/AirDrop hash beacons), and **LE low-latency background scan duty cycling** without dropping the active ACL link to audio/HID accessories.
- **Concrete TODOs (`P1.1` – `P1.3`)**:
  - [ ] **`P1.1` WCN7850 RPA / Controller Privacy**: Audit HCI `LE Read Local P-256` / `LE Add Device to Resolving List` / `LE Set Address Resolution Enable` paths in `QcaBluetooth` and ensure WCN7850 NVM/TLV parameters permit privacy offload.
  - [ ] **`P1.2` Multi-Slot Extended Advertising**: Expose accurate max advertising instances (`LE Read Number of Supported Advertising Sets`) to `bluetoothd` (`sharingd` requires dedicated advertising slots for Handoff + Nearby Info + AirDrop trigger frames).
  - [ ] **`P1.3` Live Packet Verification**: Capture `log stream --predicate 'subsystem == "com.apple.sharing"'` and verify Handoff activity broadcast + Universal Clipboard paste exchange between an adjacent Mac/iPhone and `sheng`.

---

### `P2`: Native `awdl0` / P2P Wi-Fi & `QcomIris` Encoder — AirDrop, P2P AirPlay, Sidecar, Universal Control

- **Architectural Root Cause**:
  - Modern Apple `awdl0` (`wifip2pd` + `AirDrop` + `Sidecar`) normally binds to Apple's proprietary Skywalk `IO80211Family` KPI (`IO80211InfraProtocol` / `IOSkywalkFamily`), which has ~207 undocumented pure virtual methods not shipped in public SDK/KDK headers.
  - Instead, `ShengEthernet` intentionally subclasses `IONetworkingFamily`'s `IOEthernetController` (`IOClassNameOverride = "IO80211Controller"`) and bridges `Apple80211` ioctls + `ShengWifiUserClient` over `en0`. That covers router Wi-Fi cleanly, but `awdl0` is **not** created yet.
- **Concrete TODOs (`P2.1` – `P2.5`)**:
  - [ ] **`P2.1` Hardware Radio Gate Test (`machdep.sheng_awdl_probe=5`)**: Boot with `awdl_probe = true`, join a 5 GHz Wi-Fi network, run `sudo sysctl -w machdep.sheng_awdl_probe=5`, and record `WMI_MGMT_TX_SEND_CMDID` + `TO_FW+RAW` WBM/FW/TQM completion stats from `WCN7850` firmware. This proves the firmware allows unassociated AWDL PSF (Periodic Sync Frame) + IPv6 Multicast (`33:33:00:00:00:fb`, OUI `00:17:f2` subtype `0x08`) transmission on Channel `6`/`44`/`149`.
  - [ ] **`P2.2` Virtual Second Interface (`awdl0` in `ath12k` / `WifiNet`)**: Bring up a lightweight secondary `IFNET_TYPE` / 802.11 P2P virtual interface (`awdl0`) backed by an `ath12k` P2P/Monitor-TX VIF sharing the single radio via channel time-slicing (`MCC` / off-channel dwell).
  - [ ] **`P2.3` `CARD_CAPABILITIES` & Apple80211 P2P IOCTLs**: Advertise selective AWDL capability bits (`APPLE80211_CAP_AWDL` / `APPLE80211_IOC_AWDL_*`) without triggering legacy Skywalk ABI panics in `airportd` or `wifip2pd`.
  - [ ] **`P2.4` AirDrop & P2P AirPlay Validation**: Test bi-directional AirDrop discovery & file transfer over `awdl0` IPv6 (`fe80::`) link-local sockets (`sharingd` -> `awdl0` BPF/UDP/QUIC).
  - [ ] **`P2.5` Sidecar Display Stream (Blocked on Iris Encode `B2`)**: Sidecar negotiates an `awdl0` transport PLUS H.264/HEVC low-latency video encoding (`VideoToolbox`). Requires completing [`docs/TODO.md`](TODO.md) `B2` (`QcomIris` E2+).

---

### `P3`: Apple ID, iCloud, Push (`apsd`), Keychain, iMessage & FaceTime

- **Current Reality & Cryptographic Boundaries**:
  - Signing into iCloud / `apsd` (Apple Push Notification Service) / iCloud Keychain performs multi-step device validation (`FairPlay`, `akd`, `identityservicesd`, `passd`, `AppleKeyStore`).
  - Even with `vmm-hide=*,!watchdogd,!WindowServer` enabled, several failure modes remain unverified across cold boots:
    - [ ] **`P3.1` Persistent Unique Identity Testing**: Test signing into a secondary test Apple ID using a uniquely generated `device.local.toml` (`serial_number`, `unique_chip_id`, `mlb_serial`, `platform_uuid`) and verify `apsd` TLS/ALPN client certificate registration across cold reboots.
    - [ ] **`P3.2` `AppleKeyStore` / Keychain & `passd` Gap**: `BootWatchdogPolicy.c` currently disables `com.apple.passd` (`macos_quiet_jobs`) because missing SEP keybag selectors stalled browser Apple Pay flows. Audit whether selective keybag mocks or `AppleKeyStoreState` updates restore `securityd` / iCloud Keychain sync without hanging WebKit.
    - [ ] **`P3.3` Honest Apple Silicon SEP Boundary (Non-Goal)**: Genuine Apple Silicon machines embed factory-provisioned ECDSA/FairPlay keys burnt inside Apple's proprietary SEP silicon (`img4` / FairPlay SAP). Because Snapdragon SM8550 hardware does not have Apple SEP fuses, native **iMessage** and **FaceTime** activation should be assumed **unsupported / unsupported without authentic Mac hardware enrollment** rather than guaranteed.
