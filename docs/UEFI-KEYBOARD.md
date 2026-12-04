# Open-Source UEFI Magnetic Keyboard Cover (`ShengCoverKeyboardDxe`)

`ShengCoverKeyboardDxe` ([`firmware/drivers/ShengCoverKeyboardDxe/`](../firmware/drivers/ShengCoverKeyboardDxe)) enables full keyboard navigation (`Up`, `Down`, `Enter`, `1`–`6`, `Esc`, auto-repeat) inside the UEFI boot menu on the official Xiaomi Pad 6S Pro magnetic pogo-pin keyboard cover — built from scratch in `BSD-2-Clause-Patent` C.

---

## Architecture Highlights

1. **Hardware Path**: Drives the Nanosic `WN8030` MCU (`0x4c`) over **polled 1 MHz GENI I2C9** (`QUP2 SE1` @ `0x00884000`), configuring TLMM pins (`GPIO 56..62`, Hall pins `GPIO 171/172`), RPMh rails (`ldob12` 1.8 V, `ldob13` 3.296 V), and GCC clocks cleanly without GIC IRQ hooks inside UEFI.
2. **Firmware Loading from ESP (Zero Embedded Blobs)**:
   - Listens on `SimpleFileSystemProtocol` notifications until the ESP FAT32 partition mounts, then loads user-extracted `\EFI\UniXNU\MCU_Upgrade.bin`.
   - Verifies the `NANO IC` header at `0x7FC0` and 32-bit payload checksum (`sc_wn8030_image_check()`), uploads the firmware chunks via ROM bootloader protocol, waits for `WN8030_ROM_VERIFIED`, and issues `WN8030_CMD_KEYBOARD_POWER`.
   - If the cover is detached or `MCU_Upgrade.bin` is absent, initialization exits quietly (`mInitFailed`) with zero boot delay.
3. **Multi-Instance `ConIn` Fix (`ShengKeyInputDxe` + `ShengCoverKeyboardDxe`)**:
   - Previous naive concatenation onto EFI `ConIn` variable stripped/overwrote device path end nodes incorrectly when combining multiple input drivers (`ShengKeyInputDxe` hardware volume keys + `ShengCoverKeyboardDxe` magnetic cover).
   - Both drivers now iterate existing instances with `GetNextDevicePathInstance()` and append via EDK II `AppendDevicePathInstance()` so volume buttons **and** the keyboard cover work simultaneously in `UniXNU`.
4. **Hall Lid & Tablet-Mode Gating**:
   - Samples `PIN_LID` (GPIO 171) & `PIN_TABLET` (GPIO 172) on each 10 ms tick and drops key events when folded back or closed.
5. **Clean macOS / Linux Handoff (`ExitBootServices`)**:
   - Cancels the periodic poll timer, aborts/clears QUP2 SE1 FIFOs, masks IRQ latches, and pulls `PIN_SLEEP` / `PIN_RESET` low so `KeyboardProbe.cpp` in macOS initializes WN8030 cleanly from reset (`stage=7`, `err=0`, `load_ms=586`, `frames=3818`, `i2c_fail=0`).
6. **Host CI Unit Tests**:
   - `firmware/drivers/ShengCoverKeyboardDxe/tests/test_cover_keymap.c` compiles with `-std=c99 -Wall -Wextra -Werror -fsanitize=address,undefined` and verifies key translation, shift modifiers, auto-repeat timing, Hall gating, attach/detach frames, and synthetic WN8030 container parsing.
