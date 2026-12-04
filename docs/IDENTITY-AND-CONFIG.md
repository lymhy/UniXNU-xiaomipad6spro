# Compile-Time Identity, Hardware Profiles & ADT Guide

Rather than hardcoding one unit's serial, ECID, MAC address, RAM capacity, or partition LBA table in tracked repository files, `UniXNU-xiaomipad6spro` parameterizes everything through [`configs/device.example.toml`](../configs/device.example.toml) -> gitignored `configs/device.local.toml` and CLI flags on `./sheng-build`.

---

## 1. Wi-Fi MAC Derivation (`FNV-1a`) & the 5-Second MobileGestalt Stall

On macOS 27.3, `libMobileGestalt` queries `/chosen/mac-address-wifi0` in the Apple Device Tree (ADT). If absent — or if it disagrees with the MAC address published by `ShengEthernet` (`en0`) — every `MobileGestalt` caller stalls **5.0 seconds per query**.

In `UniXNU-sheng/package/ShengEthernet.cpp` (`radioAddress()`, lines 57–68), `en0`'s MAC is derived deterministically from the 8-byte little-endian `/chosen/unique-chip-id` (`uint64_t`):

```python
h = 0xCBF29CE484222325
for i in range(8):
    h = ((h ^ ((ecid >> (8 * i)) & 0xFF)) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
mac = bytearray((h >> (8 * i)) & 0xFF for i in range(6))
mac[0] = (mac[0] & 0xFE) | 0x02  # unicast, locally administered
```

Setting `wifi_mac = "auto"` in `device.local.toml` (the default) computes this **exact** 6-byte MAC automatically at compile time — guaranteeing instant `MobileGestalt` responses while never leaking a real hardware MAC.

---

## 2. Configuration Reference (`configs/device.example.toml`)

| Section / Key | Default / Example | Compile-Time & Runtime Effect |
|---|---|---|
| `[identity] serial_number` | `"S6P0000001"` | Written to ADT `/serial-number` (8–20 `[A-Z0-9-]`). |
| `[identity] unique_chip_id` | `"0x1122334455667788"` | 64-bit hex ECID written to `/chosen/unique-chip-id` (and `--unique-chip-id`). |
| `[identity] mlb_serial` | `"S6P00000000000001"` | Written to ADT `/mlb-serial-number`. |
| `[identity] platform_uuid` | UUIDv4 | Written to `/chosen/system-uuid`. |
| `[identity] wifi_mac` | `"auto"` | `"auto"` (FNV-1a from ECID) or custom 12-hex unicast MAC. |
| `[identity] product_name` | `"Xiaomi Pad 6S Pro"` | Avoid `"iPad"` in macOS 27.3 desktop mode (`apsd` check). |
| `[hardware] ram_gb` | `12` (`8`, `12`, `16`) | Selects [`configs/profiles/ram-{8,12,16}g.toml`](../configs/profiles), setting `owned_memory_size`, `kern.maxvnodes`, and `MemoryMapLib.c` high-bank ceiling. |
| `[storage] mode` | `"triboot"` | `"single"`, `"dualboot"`, or `"triboot"`. Refuses `macos_part_label = "userdata"` unless `"single"`. |
| `[storage] macos_first_lba` / `last_lba` | `55523584` / `128584698` | Validated on 4096-byte UFS blocks so partition size >= `data_gib + log_reserve_gib + root_reserve_gib`. |
| `[bootmenu] tag_style` | `"action"` | Configures UEFI menu entry right-side tag (`"action"`, `"type"`, or `"hidden"`). |
| `[bootmenu] enable_cover_keyboard` | `true` | Includes open-source `ShengCoverKeyboardDxe` (`WN8030`) in `FVMAIN`. |
| `[bootmenu] boot_splash` / `logo_bmp` | `true` / `""` | Draws pure-black centered BMP splash and silences SEC/DXE/DarwinBoot verbose console text. |
| `[macos] camera_mode` | `0` | `0` = off (daily); `1`/`2` = appends `sheng-camera=1|2` and stages optional camera probe. |
| `[macos] awdl_probe` | `false` | `true` applies `patches/optional/awdl-probe/` (`machdep.sheng_awdl_probe`). |
| `[macos] platform_sleep` | `false` | Kept `false` by default (prevents DarkWake fastboot reset loops). |

---

## 3. CLI Workflows

### Initialize Your Per-Tablet Config
```bash
./sheng-build config init --random-identity --ram-gb 12 --storage-mode triboot
```
Or override specific fields from the command line:
```bash
./sheng-build config init \
  --serial-number "S6PMYUNIT1" \
  --unique-chip-id "0x5566778811223344" \
  --wifi-mac auto \
  --ram-gb 12 \
  --macos-first-lba <START_LBA> \
  --macos-last-lba <END_LBA>
```

### Validate & Inspect Before Building
```bash
./sheng-build config validate
./sheng-build config resolve --out-dir out/resolved
```
Emits:
- `out/resolved/board.override.toml` (cleanly applied atop `UniXNU-sheng/board.toml`)
- `out/resolved/unixnu.toml` (ready for `/EFI/UniXNU/unixnu.toml`)
- `out/resolved/build.env` & `uefi_defines.json`

### Post-Build ADT Inspection & Re-Stamping (No XNU Relink Needed)
```bash
./sheng-build identity inspect out/Payloads/kernel.macho.adt
./sheng-build identity patch out/Payloads/kernel.macho.adt -o out/Payloads/kernel.macho.adt \
  --serial-number "S6PMYUNIT2" --unique-chip-id "0xabcdef0123456789" --wifi-mac auto
```
