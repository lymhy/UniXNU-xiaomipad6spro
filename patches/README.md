# Patch Series Catalog

All repository deltas against the pinned upstream checkouts (`pins.toml`) are maintained as clean, modular patches and standalone open-source drivers rather than opaque monolithic forks.

---

## Default Board Series (`patches/board/`, applied onto `UniXNU-sheng`)

| Patch | Targets | Summary |
|---|---|---|
| `01-audio-low-latency.patch` | `hal/ShengAudioPlugIn.c`, `package/AudioProbe.cpp`, `package/ShengAudioReach.c` | Tightens macOS audio lead (`60 ms`, capped at `10` periods) and avoids double-counting latency inside `SafetyOffset`. |
| `02-qcomiris-vthost-stability.patch` | `drivers/QcomIris/kernel/VtHost.cpp` | Rate-limits decode error logging, hardens H.264/HEVC/VP9 hardware decode stability, and contains dormant encoder scaffolding (`E1+`). |
| `03-smc-standin.patch` | `package/SmcStandIn.cpp`, `package/SoftwareAesProbe.cpp`, `scripts/build-gop-legacy-display-27.py` | Registers an `AppleSMC` stand-in (`MSHP=1`, type-1 `AppleSMCClient`) so `powerd` cleanly sees HighPowerMode without breaking `libSMC`. |
| `04-power-thermal-cpufreq-battery.patch` | `package/CpuFreqProbe.cpp`, `package/GpuPowerProbe.cpp`, `package/ShengBattery.cpp`, `package/ThermalProbe.h` | Rejects `0xffffffff` / out-of-range thermal sensor reads (`-40..150°C`), smooths GPU DCVS hysteresis, and publishes `Serial`/`BatteryData`/`NotChargingReason`. |
| `05-boot-watchdog-vmm-hide-and-campo.patch` | `package/BootWatchdogPolicy.c`, `scripts/check-boot-watchdog-policy.py` | Sets `vmm-hide=*,!watchdogd,!WindowServer`, quiet daemon list, atomic `write_policy_file`, and keeps `com.apple.campo` enabled for Dock Apps / Spotlight. |
| `06-wifi-events-rodata-and-wifip2pd-grant.patch` | `package/ShengEthernet.cpp`, `package/WifiNet.cpp`, `scripts/build-ath12k-wifi.py` | Moves macOS Wi-Fi `.rodata` to `__DATA_CONST,__const`, widens DFS/5G channels, emits `kEvDriverAvailable`, and adds `wifip2pd` to `NativeSandboxGrantProcess`. |
| `07-lid-hall-gate.patch` | `package/LidClamshell.h`, `package/KeyboardProbe.cpp`, `package/tests/lid_clamshell_host.c` | Gates lid Hall close events strictly on magnetic keyboard cover attachment so bare-tablet handling never blacks out the screen (`74` host checks). |
| `08-board-storage-appex.patch` | `board.toml` | Adds 8-location arm64e binary text fixups for `Storage.appex` (`System Settings -> Storage`) with zero personal serials/MACs (identity is injected via `resolve_profile.py`). |

---

## XNU Kernel Series (`patches/xnu/`)

| Patch | Targets | Summary |
|---|---|---|
| `01-sheng-deny-exec.patch` | `bsd/kern/kern_exec.c` | Weak hook `sheng_deny_exec_path()` allowing clean kernel-level execution gating for unsupported background daemons without modifying read-only APFS root files. |

---

## GPU & Metal Userspace Series (`patches/adreno-mesa/`, `patches/adreno-metal/`)

| Patch | Summary |
|---|---|
| `adreno-mesa/turnip-darwin-cs-reserve.patch` | Enables 32 MiB CS reserve for `WindowServer` and 16 MiB for WebKit/Chrome/Chromium GPU helpers. |
| `adreno-mesa/turnip-darwin-idle-trim-reclaim.patch` | Trims idle Turnip BO cache age to 500 ms for tighter memory pressure control. |
| `adreno-metal/0001-frontend-windowserver-encode-thread.patch` | Grants `WindowServer` and browser GPU processes elevated real-time/interactive encode scheduling. |
| `adreno-metal/0010-frontend-bounded-import-reclaim.patch` | Sets held import reclaim cap to 192 MiB (`v11`). |
| `adreno-metal/0013-frontend-xr10-fallback.patch` | Translates unsupported `BGRA10_XR` pixel formats to `RGBA16Float` on `CAMetalLayer` & render pipelines. |
| `adreno-metal/0014-frontend-v11-fc-required-and-wkgpu-qos.patch` | Restores `NBFunctionConstant` `isRequired` selector and adopts `QOS_CLASS_USER_INTERACTIVE` for WebKit GPU encoding. |

---

## Opt-In Research Series (`patches/optional/`)

- [`patches/optional/awdl-probe/`](optional/awdl-probe/README.md): Opt-in WCN7850 AWDL/P2P frame TX micro-probe (`machdep.sheng_awdl_probe`, enabled when `macos.awdl_probe = true`).
- [`patches/optional/camera/`](optional/camera/README.md): Opt-in SM8550 camera MMCX/GDSC/CCI Stage-1 probe scaffolding (enabled when `macos.camera_mode = 1|2`).
