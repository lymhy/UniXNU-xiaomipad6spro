# Persistent 3-OS Cold Boot Architecture (`boot_a` + `sheng-selector` + `ShengUfsBlockIoDxe`)

Xiaomi Pad 6S Pro (`sheng`) boots persistently from **`boot_a`** into **macOS 27.3**, **Debian Linux**, or **stock HyperOS (Android)** with zero PC tethering.

---

## 1. Boot Flow & Partition Map (`slot a`)

- **`boot_a` (96 MiB max)**: Combined Android Boot Image v4 (`ANDROID!`) packed by [`tooling/firmware/pack_triboot.py`](../tooling/firmware/pack_triboot.py):
  - Stock HyperOS ARM64 Linux kernel (preserved intact except second instruction redirected to selector and updated `image_size`, losslessly recoverable via `--unpack`).
  - Bare-metal `sheng-selector` (`PIANO-UEFI-SEL1` + `PIANO-SW-SEL-V1`), running at EL1 with MMU/D-cache off.
  - `BootShim` + `SILICIUM_UEFI.fd` (3 MiB EDK II firmware image with open-source DXE drivers).
- **`esp` (FAT32, e.g. `sda31`)**: Holds `/EFI/UniXNU/unixnu.toml`, `Payloads/kernel.macho*`, optional `MCU_Upgrade.bin` & `logo.bmp`, and `/EFI/Debian/{Image, sm8550-xiaomi-sheng.dtb}`.
- **`macos` (dedicated GPT partition)**: Holds `SHNGROOT` v2 read-only verified root containers + persistent APFS `Data` volume.
- **`debian` & HyperOS `userdata` / `super`**: Completely untouched by macOS and UEFI.

---

## 2. Bare-Metal Pre-UEFI Selector (`firmware/selector/`)

Compiled as position-independent AArch64 flat machine code with zero relocations (`-mcmodel=tiny`), the selector preserves registers `x0..x3, sp, DAIF`, checks:
1. Execution guards (`CurrentEL == EL1`, `SCTLR_EL1.M == 0`), absence of `bootmonitor.bootmode=recovery` or `poweroff_cg` in ABL's FDT `/chosen/bootargs`, and valid UEFI payload offset. If any guard fails -> jumps straight to stock HyperOS.
2. **Hardware Vol-Down held**: writes bootloader reboot reason (`0x02 << 1`) to SPMI SDAM cell `0x7148` and triggers `PSCI_SYSTEM_RESET` -> ABL Fastboot.
3. **SPMI SDAM `0x7149` (`PPID 0x071`, offset `0x49`)**: decodes persistent/one-shot OS flag via `bootflag.h`:
   - Consumes one-shot flags (`ONCE_ANDROID` `0x01`, `ONCE_MACOS` `0x02`) atomically with read-back verification before jumping.
   - **Hardware Vol-Up held**: flips choice cleanly (pressing Vol-Up when default is macOS/UEFI boots straight into HyperOS even without touching the touchscreen or keyboard!).
4. When entering UEFI: cleans D-cache (`dc civac`) over ABL's `cont_splash` framebuffer (`0xB8000000 + 0x02B00000`) and branches cleanly to `BootShim`.

---

## 3. Open-Source `ShengUfsBlockIoDxe` (`SHENG_VENDOR_HW=0`)

Replacing proprietary Qualcomm `UfsDxe` binaries keeps the repository 100% redistributable and open:
- `ShengUfsBlockIoDxe.c` adopts the already-linked SM8550 UFSHCI controller left initialized by ABL (`0x01D84000`), configures an `apps_smmu` (`0x15000000`) bypass bank for stream `0x60` covering a 136 KiB DMA region under 4 GiB, wakes LUN 0 from `UFS-PowerDown`, and exposes **strictly read-only** `EFI_BLOCK_IO_PROTOCOL` (4096-byte blocks, 32-block chunks).
- On `ExitBootServices`, `RestoreHardware()` drains pending UTRDBR commands and restores ABL's original `UTRLBA`/`UTRLBAU` and SMMU SMR/S2CR slots so both XNU and Linux find a clean controller.

---

## 4. Unified Boot Menu & OS Switch Actions

- **Right-side tags**: `Ui.c` / `UiOcLike.c` render consistent `action` / `ACTION` tags (`bootmenu.tag_style = "action"`).
- **Selecting `HyperOS`**: `ShengBootFlagAction(PIANO_REQ_ONCE_ANDROID)` writes `0xA1` to SPMI SDAM `0x7149` with read-back check and performs `EfiResetCold`; the pre-UEFI selector consumes `0xA1 -> 0x00` and boots HyperOS once while returning default cold boot to the menu on the following reboot.
- **Selecting `Fastboot`**: `ShengFastbootAction()` writes bootloader reason to `0x7148` and resets directly into Fastboot.
- **Selecting `Power off`**: issues PMIC shutdown (see [`POST-INSTALL.md`](POST-INSTALL.md) regarding connected USB-C VBUS auto-wake).
