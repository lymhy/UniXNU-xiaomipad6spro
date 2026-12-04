# Contributing to UniXNU-xiaomipad6spro

Thank you for helping improve Xiaomi Pad 6S Pro (`sheng`) macOS 27.3 and multi-OS support!

## Core Engineering Rules

1. **Zero Personal Data or Proprietary Blobs**
   - Never commit real device serials, ECIDs (`unique-chip-id`), fastboot serials, hardware MAC addresses, internal LAN/Tailscale IPs, home directory paths, SSH keys, or passwords.
   - Never commit Apple binaries, IPSWs, APFS images, Qualcomm `.mbn`/`.bin` firmware, Nanosic `MCU_Upgrade.bin`, or raw BMP assets.
   - Use synthetic placeholders (e.g. `S6P0000001`, `0x1122334455667788`, RFC 5737 IPs) in configs, tests, and documentation.

2. **SPDX & Line Endings**
   - Every `.c`, `.h`, `.py`, `.sh`, and `Makefile` must begin with `SPDX-License-Identifier: BSD-2-Clause-Patent`.
   - All text files (except `.cmd`) must use Unix `LF` line endings.

3. **Zero Third-Party Python Dependencies**
   - Scripts under `tooling/`, `scripts/`, and `tests/` must use Python 3.10+ standard library only so clean Linux containers and build hosts work out of the box.

4. **Upstream Attribution**
   - If your PR builds upon upstream `@UniXNU`, `@lenzhang`, `@Project-Silicium`, or mainline Linux work, credit the author `@handle` and commit/PR in both the commit message and `NOTICE.md`.

5. **Evidence-Backed Status Claims**
   - Hardware features may only be marked ✅ **Works (installed)** in `docs/STATUS.md` after passing persistent cold-boot verification on real `sheng` hardware (not RAM-only boot or compile-only checks).

## Mandatory Pre-Commit Verification

Run all local checks before opening a pull request:

```bash
python3 -m compileall -q tooling scripts tests
python3 scripts/check-privacy.py
python3 -m unittest discover -s tests -v
make -C firmware/selector test
make -C firmware/drivers/ShengCoverKeyboardDxe test
```

If you modify `tooling/flash/guarded_flash.py` or partition constants, add unit tests proving protected partitions (`sda30`, `macos`, `boot_b`, `super`, `persist`, `xbl`, `abl`, etc.) are unconditionally rejected.
