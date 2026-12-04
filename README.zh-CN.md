# UniXNU-xiaomipad6spro (`sheng` / 小米平板 6S Pro)

> **小米平板 6S Pro 12.4" (`sheng`, 骁龙 8 Gen 2 / SM8550) macOS 27.3 (`26C5035r`) 与持久化三系统冷启动（`macOS 27.3` · `Debian Linux` · 原生 `HyperOS`）**  
> **全程纯 Linux 零 macOS / 零 Xcode 构建 · 编译期自定义序列号/ECID/MAC/内存参数 · 全开源 UEFI 磁吸键盘与 UFS 驱动 · 严格安全防刷写门禁**

[English](README.md) · [硬件适配现状](docs/STATUS.md) · [总研发路线图与 TODO](docs/TODO.md) · [Apple 全家桶 Continuity TODO](docs/APPLE-CONTINUITY-TODO.md) · [纯 Linux 零 Xcode 构建指南](docs/LINUX-BUILD.md) · [设备身份与参数配置](docs/IDENTITY-AND-CONFIG.md)

---

## 核心特性与工程亮点

本仓库基于高工程规范，将小米平板 6S Pro (`sheng`) 的全部硬件实测成果整理为干净、可复现、可参数化定制的 `BSD-2-Clause-Patent` 开源代码库：

1. **100% 脱离 macOS / 脱离 Xcode 的纯 Linux 构建流（[`tooling/linux/`](tooling/linux)）**  
   可在标准 glibc Linux（`x86_64` 或 `aarch64`）上完整编出 ~16.4 GiB `SHNGROOT` v2 `userdata-root.img`（`blacktop/ipsw` Linux 解密 `.dmg.aea` + 纯 Python `udif.py` + 原生 Linux ELF `VerifiedRoot`）、Adreno 740 GPU 栈（Mesa Turnip + Rust `metal2vulkan` + `NativeAdrenoMetal.bundle` + 纯 Python 4 KiB Mach-O 签名器 `sign_macho_4k.py`）、`ShengAudio.driver`、XNU 12377 内核（`cctools-port 1030.6.3-ld64-956.6`）、EDK II `SILICIUM_UEFI.fd`、裸金属预引导选择器与三系统 `boot.img`（并如实透明说明唯二外部输入：`MacOSX.sdk` 与约 20 MiB 可复用 APFS Data 种子 `scratch-data.img`）。
2. **编译期与命令行参数化设备身份（[`configs/device.example.toml`](configs/device.example.toml), `./sheng-build`）**  
   无需任何硬编码真机数据，编译或重签 ADT 时即可一键生成或自定义每台平板独立的 `serial_number`（序列号）、`unique_chip_id`（ECID）、`mlb_serial`、`platform_uuid`、**按 `ShengEthernet.cpp` 完全一致的 FNV-1a 算法自动推导 `mac-address-wifi0`**（消除 `libMobileGestalt` 每请求 5 秒卡死）、`8/12/16 GiB` 内存档位、`single/dualboot/triboot` GPT 分区几何校验、自定义 BMP 启动 Logo 与菜单样式。
3. **实机持久化三系统冷启动 + 统一图形化启动菜单（`boot_a`）**  
   开机直入图形化 UEFI 启动菜单（`macOS 27.3`、`Debian Linux`、`HyperOS`、`Fastboot`、`Restart`、`Power off`），右侧标签统一为 `action`，支持自定义居中黑底 Splash Logo；底层由开源 AArch64 裸金属选择器 `sheng-selector`（`PIANO-UEFI-SEL1` + SPMI SDAM `0x7149`/`0x7148`）与开源只读 `ShengUfsBlockIoDxe`（`SHENG_VENDOR_HW=0`）驱动。**音量上键**开机跳过菜单直入 HyperOS，**音量下键**进 Fastboot。
4. **全开源 UEFI 磁吸键盘盖驱动（[`firmware/drivers/ShengCoverKeyboardDxe/`](firmware/drivers/ShengCoverKeyboardDxe)）**  
   基于 1 MHz 轮询式 GENI I2C9 (`QUP2 SE1`) 驱动官方磁吸键盘 Nanosic WN8030（从 ESP 加载用户提取的 `/EFI/UniXNU/MCU_Upgrade.bin`），集成霍尔开关防误触门控、修复 `ShengKeyInputDxe` 多实例 `AppendDevicePathInstance` `ConIn` 覆盖 Bug、`ExitBootServices` 干净复位硬件，移交 macOS 后键盘触控板一次就绪（`stage=7`, `err=0`, `i2c_fail=0`）。
5. **自动化隐私门禁与 CI 测试（[`scripts/check-privacy.py`](scripts/check-privacy.py), `.github/workflows/ci.yml`）**  
   内置 7 重构建后验证门禁、Python 与 C99 ASan/UBSan 单元测试、`boot_a` 专属刷写白名单保护，以及自动隐私合规扫描（严防真实序列号、ECID、MAC、内网/Tailscale IP、私钥及专有固件混入仓库）。

---

## 三系统冷启动架构图

```mermaid
flowchart TD
    ABL["高通 ABL 引导加载 boot_a (ARM64 Linux Image)"] --> SEL["裸金属 sheng-selector (EL1, MMU 关闭)"]
    SEL -->|"按住 音量下"| FB["写 SPMI SDAM 0x7148 -> PSCI 重启进 Fastboot"]
    SEL -->|"按住 音量上 / recovery / 系统切换标记"| HYP["跳转原厂 HyperOS 内核 (Android)"]
    SEL -->|"默认 / macOS 标记"| UEFI["BootShim + SILICIUM_UEFI.fd"]
    UEFI --> UFS["ShengUfsBlockIoDxe (只读挂载 ESP FAT32)"]
    UEFI --> KBD["ShengCoverKeyboardDxe (WN8030 I2C9 -> ConIn)"]
    UFS --> MENU["UniXNU 图形化启动菜单 (统一 action 标签 + 自定义 BMP Logo)"]
    MENU -->|"macOS 27.3"| XNU["DarwinBoot -> XNU 12377 + Adreno740/Metal + SHNGROOT"]
    MENU -->|"Debian Linux"| DEB["主线 Debian Linux (/EFI/Debian/Image)"]
    MENU -->|"HyperOS / Fastboot / Power off"| PWR["SDAM 0x7149/0x7148 + PSCI 关机/重启"]
```

---

## 60 秒快速上手（Linux 构建机）

### 1. 生成或自定义本机身份与硬件参数（`configs/device.local.toml`，自动忽略不入库）

```bash
# 方式 A：自动随机生成不冲突的合成设备身份（推荐）
./sheng-build config init --random-identity --ram-gb 12 --storage-mode triboot

# 方式 B：显式指定序列号、ECID、MLB、内存档位与分区 LBA（wifi-mac auto 会按 FNV-1a 自动算配）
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

# 校验 FNV-1a MAC 一致性、启动参数 <1000 字节、分区容量安全并生成编译配置文件：
./sheng-build config validate
./sheng-build config resolve
```

也可直接检查或无重编直接重写已有 `kernel.macho.adt` 中的序列号/ECID/MAC：

```bash
./sheng-build identity inspect out/Payloads/kernel.macho.adt
./sheng-build identity patch out/Payloads/kernel.macho.adt -o out/Payloads/kernel.macho.adt \
  --serial-number "S6P0000002" --unique-chip-id "0x2233445566778899" --wifi-mac auto
```

### 2. 拉取锁定上游仓库并初始化纯 Linux 交叉工具链

```bash
./sheng-build doctor
./sheng-build fetch
./sheng-build setup-toolchain
```

### 3. 全流程构建、7 重校验与无损 RAM 试跑

```bash
./sheng-build build rootfs --dry-run
./sheng-build build all --stock-boot /path/to/stock_boot.img -o out/boot-triboot.img

# 运行 7 项发布前自动门禁（boot.img 头与大小、RootLayout、unixnu.toml 防 data-reset 与长度、SHA-256、ADT、FVMAIN）
./sheng-build verify --boot-img out/boot-triboot.img --triboot --esp-root out/esp-staging --uefi "$WORKDIR/src/uefi-sheng"

# 严禁未试跑直接刷分区！先安全内存试跑 (`fastboot boot`)：
./sheng-build flash --ram-boot out/boot-triboot.img
```

---

## 完整进度总结与实测状态（12 GiB 实机基线）

详细日志指标、启动参数与验证边界请见 [`docs/STATUS.md`](docs/STATUS.md)。

| 子系统 | 当前状态 | 说明 |
|---|---|---|
| **持久化三系统冷启动 (`boot_a`)** | ✅ 已实机验证并刷入 | `sheng-selector` + `ShengUfsBlockIoDxe` + `unixnu.toml`（`macOS 27.3` / `Debian Linux` / `HyperOS`） |
| **UEFI 启动菜单与磁吸键盘** | ✅ 已实机验证并刷入 | `ShengCoverKeyboardDxe`（WN8030 I2C9）、统一 `action` 标签、自定义 BMP Logo、音量键快捷切换 |
| **显示与 Adreno 740 GPU 加速** | ✅ 已实机验证并运行 | 3048x2032 120 Hz BGRA（`dpu-scanout=2`）、Turnip + `NativeAdrenoMetal` v11（XR10、浏览器 QoS、192 MiB 上限） |
| **UFS 持久化双区存储 (`SHNGROOT` v2)** | ✅ 已实机验证并运行 | 独立 `macos` GPT 分区持久化 Data + 只读验签根卷；已修复系统设置“储存空间”显示 |
| **音频 HAL 与视频硬解 (Iris VPU)** | ✅ 已实机验证并运行 | 四扬声器 60 ms 低延迟 ADSP 音频 + H.264 / HEVC / VP9 硬件解码 |
| **WCN7850 Wi-Fi 与蓝牙** | ✅ 已实机验证并运行 | `ath12k` Wi-Fi（`en0` 严格对齐 FNV-1a MAC）+ QCA UART14 蓝牙；可一键关闭 `rapportd` 弹窗 |
| **macOS 下键盘盖与触控板** | ✅ 已实机验证并运行 | WN8030 I2C9 + 霍尔开关防误触门控（`07-lid-hall-gate`）+ UEFI 移交零报错 |
| **Power off 硬件关机** | ✅ 拔线实测正常 | 拔掉 USB-C 供电线可正常硬件断电关机（插线时高通 PMIC VBUS 会硬件自动唤醒，属硬件机制） |
| **Apple 全家桶（Continuity / iCloud）** | 🟡 部分打通 / 持续完善中 | 已完成 `vmm-hide`、`campo`、`wifip2pd` 放行、AWDL TX 探针；详见 [APPLE-CONTINUITY-TODO.md](docs/APPLE-CONTINUITY-TODO.md) |
| **摄像头 / 视频硬编 / 睡眠 / 8G&16G 内存** | 🟡 实验/可选支持 | 已含 MMCX/GDSC/CCI 探测脚手架、E1 编码与 8/16G 内存预设，详见 [TODO.md](docs/TODO.md) |
| **Apple SEP (FaceTime/iMessage) / 手写笔** | ❌ 硬件不支持 | 物理缺少原装 Apple Silicon SEP 与小米焦点触控笔协议栈 |

---

## 尚未完成的 TODO 列表（重点包含 Apple 全家桶）

所有未完成事项均给出根因定位与可执行里程碑，不吹嘘、不掩盖：

- **全项目总研发 TODO**：[`docs/TODO.md`](docs/TODO.md)（轨道 A：Apple 生态互通 · 轨道 B：MIPI 相机、Iris 视频硬编 E2+、`platform-sleep` 真正休眠、8G/16G 实机认证、MiPPS 快充、USB-C DP 外接输出、手写笔）
- **Apple 全家桶专项 TODO**：[`docs/APPLE-CONTINUITY-TODO.md`](docs/APPLE-CONTINUITY-TODO.md)
  - **`P0` ✅ 已完成底座**：`vmm-hide=*,!watchdogd,!WindowServer`、`acm_fastsim=1`、FNV-1a 一致 `mac-address-wifi0`、恢复 `com.apple.campo` 启动台/Spotlight AI、消除 `rapportd` 弹窗、`wifip2pd` 沙盒放行、`machdep.sheng_awdl_probe` WCN7850 AWDL 发包微探针。
  - **`P1` 🟡 蓝牙 / BLE Continuity**：WCN7850 RPA 私有地址与多槽位 LE Extended Advertising 验证 -> 接力 (Handoff)、通用剪贴板 (Universal Clipboard)、自动解锁、即时热点。
  - **`P2` 🟡 原生 `awdl0` / P2P Wi-Fi (`wifip2pd` + `ath12k`)**：完成 `machdep.sheng_awdl_probe=5` 射频验证，补齐虚拟 `ShengAwdlInterface` + `CARD_CAPABILITIES` + `wifip2pd` UserClient -> 隔空投送 (AirDrop)、P2P AirPlay、随航 (Sidecar，需联动 Iris 视频编码)、通用控制。
  - **`P3` ⚠️ Apple ID / iCloud / `apsd` / 钥匙串 / 信息与通话**：编译期唯一身份前置条件（`device.local.toml`）、`AppleKeyStore`/`passd` keybag 兼容与原装 Apple Silicon 出厂 SEP 硬件证明边界说明。

---

## 致谢（Acknowledgments & Credits）

本项目的每一步推进都离不开以下开源组织、上游仓库和核心开发者，在此郑重致谢：

- **[@UniXNU](https://github.com/UniXNU)**（`UniXNU`、`UniXNU-sheng`、`UniXNU-sm8550-common`、`DarwinBoot`、`AdrenoMetal`、`uefi-sheng`）— **@rponeawa**、**@bluseliu50**、**@Jelly10086**、**@HuJK**、**@Allenwdk**、**@xVanTuring**、**@witheredAd**、**@zus12873**、**@IssacL04**、**@DinnerABC** — 提供核心 XNU 骁龙移植架构、`sheng` 板级驱动、Adreno/Turnip/音频/Wi-Fi 栈、`DarwinBoot` 及 Linux 编译基础设施。
- **[@lenzhang](https://github.com/lenzhang/UniXNU-xiaomipad8pro)**（`UniXNU-xiaomipad8pro`）— **@lenzhang** 及其贡献者 **@SorasakiHinaHusband**、**@abiatarprado** — 提供纯 BSD-2-Clause-Patent 的裸金属预引导 OS 选择器状态机（`bootflag.h`、`selector.c`、`selector_fdt.h` 与详尽主机单测体系）、`/chosen/mac-address-wifi0` 消除 MobileGestalt 5 秒阻塞的方案，以及在 GPU 调度、`Storage.appex` 修复、Continuity 生态与多机安全校验上的深入工程参考。
- **[@ALXP-DANIEL](https://github.com/ALXP-DANIEL)**（`xiaomi-pad-8-pro-development/android_device_xiaomi_piano-uefi`）— 提供 `PIANO-UEFI-SEL1` 预引导选择契约与内核第二条指令重定向布局设计（`BSD-2-Clause-Patent`）。
- **[@Project-Silicium](https://github.com/Project-Silicium)**（`Mu-Silicium`、`uefi-sheng`）— **@Robotix22**、**@N1kroks**、**@Daniel224455**、**@index986**、**@Statzar**、**@Kernel357** — 及 **[@microsoft](https://github.com/microsoft/mu_basecore)**（`mu_basecore`）— 提供骁龙平台 Project Mu / EDK II UEFI 固件底座。
- **[@tpoechtrager](https://github.com/tpoechtrager/cctools-port)**（`cctools-port` `1030.6.3-ld64-956.6`）— 让 Apple `ld64-956.6` 原生运行于 Linux，使脱离 Xcode 链接 XNU 成为可能。
- **[@blacktop](https://github.com/blacktop/ipsw)**（`ipsw`）— 提供纯 Linux 原生 `ipsw fw aea` 解密支持，彻底摆脱 macOS `/usr/bin/aea`。
- **[@Droid-VM](https://github.com/Droid-VM/macOS-DroidVM)** — **@lateautumn233**、**@BigfootACA** — 提供 macOS 27 / XNU 12377 内核与 KC 移植先驱经验。
- **[@Shad0w23333](https://github.com/Shad0w23333)**（`UniXNU-Pagani_SM8750`、`Adreno830`）与 **[@slwyts](https://github.com/slwyts)**（`Project-SunUEFI`）— 提供 SM8xxx 平台与 `MemoryMapLib` 工程参考。
- **Mesa Freedreno / Turnip**（`mesa3d/mesa`）、**LLVM / Clang / LLD**、**Apple Open Source**（`apple-oss-distributions/xnu`、`lzfse`），以及 **小米平板 6S Pro (`sheng`) 主线 Linux 与 Nanosic WN8030 开源社区**。

完整许可证与组件溯源见 [`NOTICE.md`](NOTICE.md)。

---

## 开源协议

本仓库全部原创工具、UEFI 驱动、预引导选择器与文档均采用 **`BSD-2-Clause-Patent`**（见 [`LICENSE`](LICENSE)）。第三方补丁（如 `patches/adreno-mesa/`）在打入对应外部源码树时保留其各自上游开源协议。本仓库**不包含任何** Apple 二进制文件、高通/Nanosic 原厂固件或个人隐私数据。
