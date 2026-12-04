# Safety Rules, Protected Partitions & Rollback

Read this page **before** executing any `fastboot` or storage write operation.

---

## 1. Non-Negotiable Partition Protection

[`tooling/flash/guarded_flash.py`](../tooling/flash/guarded_flash.py) enforces a strict allowlist: **only `boot_a` may ever be targeted by automated flashing**. The following partitions are unconditionally blocked:

- `sda30` / `macos` (contains persistent APFS Data & `SHNGROOT` v2)
- `userdata`, `super`, `debian`, `linux`, `esp`
- `boot_b`, `dtbo_a`, `dtbo_b`, `vendor_boot_a`, `vendor_boot_b`, `init_boot_a`, `init_boot_b`
- `vbmeta_a`, `vbmeta_b`, `persist`, `xbl_a`, `xbl_b`, `abl_a`, `abl_b`, `tz_a`, `tz_b`, `hyp_a`, `hyp_b`

Never manually pass `data-reset=1` in default `unixnu.toml` boot arguments; the 7-gate verifier (`tooling/verify/verify_boot_gates.py`) explicitly aborts if `data-reset=` appears in the default entry.

---

## 2. Mandatory Two-Step Verification Before Touching `boot_a`

1. **Always run the 7 automated gates first**:
   ```bash
   ./sheng-build verify --boot-img out/boot-triboot.img --triboot --esp-root out/esp-staging --uefi "$WORKDIR/src/uefi-sheng"
   ```
2. **Always RAM-boot first (`fastboot boot`)**:
   ```bash
   ./sheng-build flash --serial <FASTBOOT_SERIAL> --ram-boot out/boot-triboot.img
   ```
   Verify all three OS paths, keyboard cover navigation, and macOS handoff in RAM. `./sheng-build flash --ram-boot` records a cryptographic SHA-256 receipt in `out/ram-boot-receipts/`.
3. **Only after RAM-boot verification, flash `boot_a`**:
   ```bash
   ./sheng-build flash --serial <FASTBOOT_SERIAL> --install-boot-a out/boot-triboot.img
   ```
   `guarded_flash.py` refuses `--install-boot-a` unless the exact image SHA-256 has a RAM-boot receipt (or explicit `--ack-ram-tested`) and `current-slot` is confirmed to be `a`.

---

## 3. Rollback & Recovery

- **Emergency HyperOS Escape**: Hold **Vol-Up** during power-on to bypass the UEFI menu completely via `sheng-selector`.
- **Emergency Fastboot**: Hold **Vol-Down** during power-on (selector `PIANO_TARGET_FASTBOOT`) or use ABL's hardware key combo.
- **Restore Prior `boot_a`**: Keep a known-good backup image (such as a verified prior tri-boot image or stock HyperOS `boot_a` backup):
  ```bash
  fastboot -s <FASTBOOT_SERIAL> flash boot_a /path/to/backup-boot_a.img
  fastboot -s <FASTBOOT_SERIAL> reboot
  ```
- **Lossless Stock Kernel Recovery**: Even from a wrapped tri-boot image, [`tooling/firmware/pack_triboot.py`](../tooling/firmware/pack_triboot.py) recovers the original HyperOS kernel + header byte-for-byte:
  ```bash
  python3 tooling/firmware/pack_triboot.py unpack out/boot-triboot.img -o out/recovered-stock-boot.img
  ```
