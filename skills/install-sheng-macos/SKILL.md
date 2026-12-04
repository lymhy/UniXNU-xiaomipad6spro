---
name: install-sheng-macos
description: Clean, reproducible AI-agent & operator runbook for configuring per-tablet identity/hardware parameters, building macOS 27.3 + 3-OS boot assets on Linux with zero macOS host, verifying all 7 safety gates, and safely deploying to another Xiaomi Pad 6S Pro (`sheng`, SM8550) unit.
---

# Installing & Customizing `UniXNU-xiaomipad6spro` on a New Unit

## Mandatory Agent Guardrails
1. **NEVER reuse another unit's `serial_number`, `unique_chip_id`, `mlb_serial`, `wifi_mac`, or partition LBA span (`macos_first_lba` / `macos_last_lba`).** Always measure the target unit's GPT via `sgdisk -p /dev/sda` first.
2. **NEVER flash `boot_a` before `fastboot boot <img_path>` passes live on the target tablet.**
3. **NEVER target any partition other than `boot_a`** (`sda30`, `macos`, `userdata`, `boot_b`, `super`, `persist`, `xbl`, `abl` are off-limits).
4. **NEVER put `data-reset=` into default `[[entry]]`** unless intentionally performing first-time Data APFS initialization.
5. **NEVER commit `configs/device.local.toml`, firmware blobs, SSH keys, or build outputs.**

---

## Step 1: Collect Target Tablet Partition Geometry & Inputs (Read-Only)

On the target Xiaomi Pad 6S Pro (in Debian Linux or recovery shell):
```bash
blockdev --getbsz /dev/sda               # Must report 4096
sgdisk -p /dev/sda                       # Record start/end LBAs of `macos`, `debian`, `esp`
# Extract nanosic WN8030 firmware from vendor/stock firmware if keyboard cover is used:
# Place verified MCU_Upgrade.bin outside git and pass via `--mcu-firmware`.
```

Backup stock `boot_a` before changing anything:
```bash
dd if=/dev/disk/by-partlabel/boot_a of=/path/to/backup-stock-boot_a.img bs=4M status=progress
```

---

## Step 2: Initialize Unique Per-Unit Compile-Time Profile

Generate a fresh synthetic device identity & matching FNV-1a Wi-Fi MAC, customized for the target unit's RAM tier (`8`, `12`, or `16`) and exact `macos` LBA span:

```bash
./sheng-build config init --random-identity \
  --ram-gb 12 \
  --storage-mode triboot \
  --macos-part-label macos \
  --macos-first-lba <FIRST_LBA> \
  --macos-last-lba <LAST_LBA> \
  --data-gib <DATA_GIB>

./sheng-build config validate
./sheng-build config resolve
```

---

## Step 3: Build Completely on Linux (Zero macOS / Zero Xcode)

```bash
./sheng-build fetch
./sheng-build setup-toolchain
./sheng-build doctor --macos-sdk /path/to/MacOSX.sdk --scratch-data /path/to/scratch-data.img
./sheng-build build all --stock-boot /path/to/backup-stock-boot_a.img -o out/boot-triboot.img
```

Stage `/EFI/UniXNU/` onto the tablet's ESP (`esp` partition):
```bash
./sheng-build stage-esp --esp-root /mnt/sheng-esp \
  --payloads-src "$WORKDIR/src/UniXNU/out/sheng/macos-27.3-26C5035r/sheng_macos/Payloads" \
  --mcu-firmware /path/to/MCU_Upgrade.bin
```

---

## Step 4: Verify All 7 Gates, RAM-Boot Test, Then Flash `boot_a`

```bash
./sheng-build verify \
  --boot-img out/boot-triboot.img \
  --triboot \
  --esp-root /mnt/sheng-esp \
  --uefi "$WORKDIR/src/uefi-sheng"

# Gate 1: Non-destructive RAM boot
./sheng-build flash --serial <FASTBOOT_SERIAL> --ram-boot out/boot-triboot.img
# Verify UEFI keyboard cover, HyperOS, Debian Linux, and macOS boot clean!

# Gate 2: Persistent boot_a install (unlocked only after RAM-boot receipt)
./sheng-build flash --serial <FASTBOOT_SERIAL> --install-boot-a out/boot-triboot.img
```

---

## Step 5: Post-Install Inside macOS

```bash
sudo bash tooling/macos/disable-local-network-prompt.sh --apply
# Confirm en0 MAC matches /chosen/mac-address-wifi0 and check Continuity status:
ioreg -rc ShengEthernet | grep -E "NativeSandboxGrantProcess|IOMACAddress"
```
