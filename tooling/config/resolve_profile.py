# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile-time profile resolver, safety validator, and artifact emitter.

Transforms `configs/device.example.toml` + `configs/device.local.toml` + CLI overrides into:
  - `resolved-profile.json`
  - `board.override.toml` (cleanly applied atop `UniXNU-sheng/board.toml`)
  - `unixnu.toml` (ESP boot menu config matching Stage 3 tri-boot layout)
  - `build.env` (shell exports consumed by zero-Xcode Linux scripts)
  - `uefi_defines.json` (RAM tier + keyboard + splash parameters for `uefi-sheng`)
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import secrets
import sys
from typing import Any
import uuid

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.adt.adt_codec import derive_wifi_mac_from_ecid
from tooling.common import (
    REPO_ROOT,
    RepoError,
    deep_merge_dicts,
    format_toml_value,
    load_toml,
    write_text_lf,
)

CROCKFORD_ALPHA = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SERIAL_RE = re.compile(r"^[A-Z0-9-]{8,20}$")
MLB_RE = re.compile(r"^[A-Z0-9-]{12,24}$")

BASE_MACOS_KERNEL_ARGS = [
    "debug=0x14e",
    "kt_fixed_zones=240",
    "-no_slto_panic",
    "use_contiguous_hint=0",
    "native-source-storage=1",
    "native-ufs-root=1",
    "offline-mobile-graphics-load=1",
    "offline-mobile-graphics-client=1",
    "offline-legacy-register=1",
    "offline-legacy-gop=1",
    "offline-legacy-unit-scale=2",
    "offline-legacy-pm=1",
    "offline-legacy-validate=1",
    "offline-legacy-transfer=1",
    "offline-legacy-cpu-present=1",
    "offline-legacy-phase=4",
    "offline-key-events=1",
    "aks=1",
    "offline-hid-input=1",
    "offline-hid-home=1",
    "touch=4",
    "touch-hid=1",
    "buttons=1",
    "keyboard=1",
    "log=0",
    "smp=1",
    "armcpu-spi-ipi=1",
    "armcpu-self-ipi=1",
    "data-persist=2",
    "backlight=1",
    "cpufreq=4",
    "dpu-scanout=2",
    "no-lc=1",
    "vsync=120",
    "vsync-fixed=1",
    "disable-watchdogd=1",
    "usb=1",
    "adsp=2",
    "audio=4",
    "wifi=5",
    "apfs-boot-shim=1",
    "ethernet=1",
    "bluetooth=1",
    "fb-half=2",
    "gpu-power=9",
    "gpu-metal=1",
    "fb-gpu=1",
    "fb-bgra=1",
    "gpu-dcvs=1",
    "gpu-addon=1",
    "timebase-hz=24000000",
    "ca-triple-buffer=1",
    "ca-free-wakeup=1",
    "autoreset=0",
    "ci-mps=0",
]

DEFAULT_TEXT_FIXUPS = [
    "dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5",
    "dyld_shared_cache_arm64e.15,63b7ca8,68008052,28008052",
    "Storage,13b760,3e230194,000080d2",
    "Storage,13bef8,58210194,000080d2",
    "Storage,13ce40,861d0194,000080d2",
    "Storage,13dc90,f2190194,000080d2",
    "Storage,2348c0,24190194,000080d2",
    "Storage,23500c,51170194,000080d2",
    "Storage,235ee4,9b130194,000080d2",
    "Storage,236cc4,23100194,000080d2",
]


def _rand_chars(n: int) -> str:
    return "".join(CROCKFORD_ALPHA[secrets.randbelow(len(CROCKFORD_ALPHA))] for _ in range(n))


def generate_random_identity() -> dict[str, str]:
    """Generate a unique synthetic per-device identity bundle."""
    # Ensure non-zero 64-bit ECID in a realistic range
    ecid = (secrets.randbits(63) | (1 << 40)) & 0xFFFFFFFFFFFFFFFF
    mac = derive_wifi_mac_from_ecid(ecid)
    return {
        "serial_number": f"S6P{_rand_chars(7)}",
        "unique_chip_id": f"0x{ecid:016x}",
        "mlb_serial": f"S6PMLB{_rand_chars(11)}",
        "platform_uuid": str(uuid.uuid4()).upper(),
        "wifi_mac": mac.hex(),
        "wifi_mac_colon": ":".join(f"{b:02x}" for b in mac),
    }


def _parse_hex_u64(raw: str, label: str) -> int:
    s = str(raw).strip()
    if s.startswith(("0x", "0X")):
        s = s[2:]
    if not s or not re.fullmatch(r"[0-9a-fA-F]{1,16}", s):
        raise RepoError(f"Invalid 64-bit hex {label}: {raw!r}")
    val = int(s, 16)
    if val <= 0:
        raise RepoError(f"{label} must be non-zero")
    return val


def _parse_mac(raw: str) -> bytes:
    cleaned = re.sub(r"[:\-.\s]", "", str(raw).strip().lower())
    if not re.fullmatch(r"[0-9a-f]{12}", cleaned):
        raise RepoError(f"Invalid MAC address (expected 12 hex digits or 'auto'): {raw!r}")
    b = bytes.fromhex(cleaned)
    if b == b"\x00" * 6:
        raise RepoError("Wi-Fi MAC address cannot be all zeroes")
    if b[0] & 0x01:
        raise RepoError(f"Wi-Fi MAC address must be unicast (LSB of byte 0 must be 0): {raw!r}")
    return b


def apply_cli_overrides(cfg: dict[str, Any], overrides: dict[str, Any] | None) -> dict[str, Any]:
    if not overrides:
        return cfg
    out = json.loads(json.dumps(cfg))
    mapping = {
        "serial_number": ("identity", "serial_number"),
        "unique_chip_id": ("identity", "unique_chip_id"),
        "mlb_serial": ("identity", "mlb_serial"),
        "platform_uuid": ("identity", "platform_uuid"),
        "wifi_mac": ("identity", "wifi_mac"),
        "product_name": ("identity", "product_name"),
        "product_description": ("identity", "product_description"),
        "product_soc_name": ("identity", "product_soc_name"),
        "chip_id": ("identity", "chip_id"),
        "ram_gb": ("hardware", "ram_gb"),
        "storage_mode": ("storage", "mode"),
        "macos_part_label": ("storage", "macos_part_label"),
        "macos_first_lba": ("storage", "macos_first_lba"),
        "macos_last_lba": ("storage", "macos_last_lba"),
        "data_gib": ("storage", "data_gib"),
        "menu_default": ("bootmenu", "default"),
        "menu_timeout": ("bootmenu", "timeout"),
        "menu_tag_style": ("bootmenu", "tag_style"),
        "logo_bmp": ("bootmenu", "logo_bmp"),
        "enable_cover_keyboard": ("bootmenu", "enable_cover_keyboard"),
        "boot_splash": ("bootmenu", "boot_splash"),
        "camera_mode": ("macos", "camera_mode"),
        "awdl_probe": ("macos", "awdl_probe"),
        "uefi_watchdog": ("macos", "uefi_watchdog"),
        "enable_sshd": ("macos", "enable_sshd"),
        "ssh_public_key_file": ("macos", "ssh_public_key_file"),
        "disable_local_network_prompt": ("macos", "disable_local_network_prompt"),
        "platform_sleep": ("macos", "platform_sleep"),
    }
    for key, val in overrides.items():
        if val is None or key not in mapping:
            continue
        sec, field = mapping[key]
        out.setdefault(sec, {})[field] = val
    return out


def _build_kernel_args(macos_cfg: dict[str, Any]) -> list[str]:
    args = list(BASE_MACOS_KERNEL_ARGS)
    wd = int(macos_cfg.get("uefi_watchdog", 1))
    if wd not in (0, 1):
        raise RepoError(f"macos.uefi_watchdog must be 0 or 1, got {wd}")
    args.append(f"uefi-watchdog={wd}")
    if bool(macos_cfg.get("enable_sshd", True)):
        args.append("enable-jobs=com.openssh.sshd")
    cam = int(macos_cfg.get("camera_mode", 0))
    if cam not in (0, 1, 2):
        raise RepoError(f"macos.camera_mode must be 0, 1, or 2, got {cam}")
    if cam > 0:
        args.append(f"sheng-camera={cam}")
    if bool(macos_cfg.get("platform_sleep", False)):
        args.append("platform-sleep=1")

    drops = set(macos_cfg.get("drop_boot_args", []))
    if drops:
        args = [a for a in args if a not in drops and a.split("=", 1)[0] not in drops]
    for extra in macos_cfg.get("extra_boot_args", []):
        s = str(extra).strip()
        if s and s not in args:
            args.append(s)

    joined = " ".join(args)
    if "data-reset=" in joined:
        raise RepoError("FATAL: default kernel_args must NEVER contain data-reset=")
    if len(joined.encode("utf-8")) >= 1000:
        raise RepoError(
            f"Combined kernel boot-args length ({len(joined.encode('utf-8'))} B) exceeds <1000 B DarwinBoot limit"
        )
    return args


def resolve_profile(
    config_path: Path | None = None,
    overrides: dict[str, Any] | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    example_path = repo_root / "configs" / "device.example.toml"
    cfg = load_toml(example_path)
    if config_path is not None:
        user_cfg = load_toml(Path(config_path))
        cfg = deep_merge_dicts(cfg, user_cfg)
    else:
        local_cfg_path = repo_root / "configs" / "device.local.toml"
        if local_cfg_path.is_file():
            cfg = deep_merge_dicts(cfg, load_toml(local_cfg_path))

    cfg = apply_cli_overrides(cfg, overrides)

    # Validate identity
    ident = cfg["identity"]
    serial = str(ident.get("serial_number", "")).strip().upper()
    if not SERIAL_RE.fullmatch(serial):
        raise RepoError(f"identity.serial_number must match ^[A-Z0-9-]{{8,20}}$, got {serial!r}")

    ecid_int = _parse_hex_u64(str(ident.get("unique_chip_id", "")), "identity.unique_chip_id")
    ecid_hex = f"{ecid_int:016x}"
    ecid_prefixed = f"0x{ecid_hex}"

    mlb = str(ident.get("mlb_serial", "")).strip().upper()
    if mlb and not MLB_RE.fullmatch(mlb):
        raise RepoError(f"identity.mlb_serial must be empty or match ^[A-Z0-9-]{{12,24}}$, got {mlb!r}")

    plat_uuid = str(ident.get("platform_uuid", "")).strip()
    if plat_uuid:
        try:
            plat_uuid = str(uuid.UUID(plat_uuid)).upper()
        except ValueError as exc:
            raise RepoError(f"Invalid identity.platform_uuid: {plat_uuid!r}") from exc

    auto_mac = derive_wifi_mac_from_ecid(ecid_int)
    raw_mac = str(ident.get("wifi_mac", "auto")).strip().lower()
    warnings: list[str] = []
    if raw_mac in ("", "auto"):
        mac_bytes = auto_mac
        mac_source = "auto-fnv1a"
    else:
        mac_bytes = _parse_mac(raw_mac)
        mac_source = "manual"
        if mac_bytes != auto_mac:
            warnings.append(
                f"Custom wifi_mac {mac_bytes.hex()} differs from ShengEthernet FNV-1a({ecid_prefixed})={auto_mac.hex()}; "
                "libMobileGestalt queries may stall 5.0 s unless ShengEthernet matches."
            )

    chip_id_str = str(ident.get("chip_id", "6050")).strip().lower().removeprefix("0x")
    if not re.fullmatch(r"[0-9a-f]{1,8}", chip_id_str):
        raise RepoError(f"Invalid identity.chip_id: {ident.get('chip_id')!r}")

    prod_name = str(ident.get("product_name", "")).strip()
    prod_desc = str(ident.get("product_description", prod_name)).strip()
    prod_soc = str(ident.get("product_soc_name", "")).strip()
    if not prod_name or not prod_soc:
        raise RepoError("identity.product_name and identity.product_soc_name must be non-empty")
    if "ipad" in prod_name.lower():
        warnings.append("Using 'iPad' in product_name on macOS 27.3 desktop builds may trigger apsd checks.")

    syscfg = re.sub(r"\s+", "", str(ident.get("syscfg_v2_data", "")).strip().lower())
    if syscfg and (len(syscfg) % 2 != 0 or not re.fullmatch(r"[0-9a-f]+", syscfg)):
        raise RepoError("identity.syscfg_v2_data must be valid even-length hex")

    # Validate hardware & RAM profile
    hw = cfg["hardware"]
    ram_gb = int(hw.get("ram_gb", 12))
    if ram_gb not in (8, 12, 16):
        raise RepoError(f"hardware.ram_gb must be 8, 12, or 16, got {ram_gb}")
    ram_profile_path = repo_root / "configs" / "profiles" / f"ram-{ram_gb}g.toml"
    ram_cfg = load_toml(ram_profile_path)["ram"]

    # Validate storage layout
    st = cfg["storage"]
    mode = str(st.get("mode", "triboot")).strip().lower()
    if mode not in ("single", "dualboot", "triboot"):
        raise RepoError(f"storage.mode must be single, dualboot, or triboot, got {mode!r}")
    macos_label = str(st.get("macos_part_label", "macos")).strip()
    if not macos_label:
        raise RepoError("storage.macos_part_label cannot be empty")
    if mode in ("dualboot", "triboot") and macos_label == "userdata":
        raise RepoError(
            "Safety block: storage.macos_part_label cannot be 'userdata' in dualboot/triboot mode; "
            "use a dedicated partition such as 'macos' to protect HyperOS userdata."
        )
    lba_bytes = int(st.get("lba_bytes", 4096))
    first_lba = int(st.get("macos_first_lba", 0))
    last_lba = int(st.get("macos_last_lba", 0))
    data_gib = int(st.get("data_gib", 210))
    log_gib = int(st.get("log_reserve_gib", 1))
    root_gib = int(st.get("root_reserve_gib", 18))
    if lba_bytes != 4096:
        raise RepoError(f"UFS LUN 0 requires 4096-byte logical blocks, got {lba_bytes}")
    if first_lba <= 0 or last_lba <= first_lba:
        raise RepoError(f"Invalid LBA span: first={first_lba}, last={last_lba}")
    part_bytes = (last_lba - first_lba + 1) * lba_bytes
    required_bytes = (data_gib + log_gib + root_gib) * (1024**3)
    if part_bytes < required_bytes:
        raise RepoError(
            f"Partition '{macos_label}' capacity ({part_bytes / (1024**3):.2f} GiB) is smaller than "
            f"data_gib({data_gib}) + log_reserve_gib({log_gib}) + root_reserve_gib({root_gib}) = "
            f"{data_gib + log_gib + root_gib} GiB"
        )

    # Validate boot menu
    bm = cfg["bootmenu"]
    menu_default = str(bm.get("default", "macos")).strip().lower()
    if menu_default not in ("macos", "debian", "hyperos"):
        raise RepoError(f"bootmenu.default must be macos, debian, or hyperos, got {menu_default!r}")
    if menu_default == "debian" and mode != "triboot":
        raise RepoError("bootmenu.default='debian' requires storage.mode='triboot'")
    tag_style = str(bm.get("tag_style", "action")).strip().lower()
    if tag_style not in ("action", "type", "hidden"):
        raise RepoError(f"bootmenu.tag_style must be action, type, or hidden, got {tag_style!r}")
    timeout = int(bm.get("timeout", 10))
    if timeout < 0 or timeout > 300:
        raise RepoError(f"bootmenu.timeout must be 0..300, got {timeout}")

    macos_cfg = cfg["macos"]
    kernel_args = _build_kernel_args(macos_cfg)
    fw = cfg["firmware"]

    return {
        "schema_version": 1,
        "warnings": warnings,
        "identity": {
            "serial_number": serial,
            "unique_chip_id": ecid_prefixed,
            "unique_chip_id_hex16": ecid_hex,
            "mlb_serial": mlb,
            "platform_uuid": plat_uuid,
            "wifi_mac_hex": mac_bytes.hex(),
            "wifi_mac_colon": ":".join(f"{b:02x}" for b in mac_bytes),
            "wifi_mac_source": mac_source,
            "expected_wifi_mac_hex": auto_mac.hex(),
            "chip_id": chip_id_str,
            "product_name": prod_name,
            "product_description": prod_desc,
            "product_soc_name": prod_soc,
            "syscfg_v2_data": syscfg,
        },
        "hardware": {
            "board": "sheng",
            "soc": "SM8550",
            "ram_gb": ram_gb,
            "panel": str(hw.get("panel", "n81a-csot")),
        },
        "ram": ram_cfg,
        "storage": {
            "mode": mode,
            "macos_part_label": macos_label,
            "macos_first_lba": first_lba,
            "macos_last_lba": last_lba,
            "lba_bytes": lba_bytes,
            "partition_gib": round(part_bytes / (1024**3), 2),
            "data_gib": data_gib,
            "log_reserve_gib": log_gib,
            "root_reserve_gib": root_gib,
            "esp_part_label": str(st.get("esp_part_label", "esp")),
            "debian_part_label": str(st.get("debian_part_label", "debian")),
            "debian_kernel_path": str(st.get("debian_kernel_path", "/EFI/Debian/Image")),
            "debian_dtb_path": str(st.get("debian_dtb_path", "/EFI/Debian/sm8550-xiaomi-sheng.dtb")),
            "debian_initrd_path": str(st.get("debian_initrd_path", "")),
        },
        "bootmenu": {
            "default": menu_default,
            "timeout": timeout,
            "tag_style": tag_style,
            "enable_cover_keyboard": bool(bm.get("enable_cover_keyboard", True)),
            "boot_splash": bool(bm.get("boot_splash", True)),
            "logo_bmp": str(bm.get("logo_bmp", "")).strip(),
            "macos_title": str(bm.get("macos_title", "macOS 27.3")),
            "debian_title": str(bm.get("debian_title", "Debian Linux")),
            "hyperos_title": str(bm.get("hyperos_title", "HyperOS")),
            "show_install_entry": bool(bm.get("show_install_entry", False)),
        },
        "macos": {
            "os_profile": str(macos_cfg.get("os_profile", "macos-27.3-26C5035r")),
            "camera_mode": int(macos_cfg.get("camera_mode", 0)),
            "awdl_probe": bool(macos_cfg.get("awdl_probe", False)),
            "uefi_watchdog": int(macos_cfg.get("uefi_watchdog", 1)),
            "enable_sshd": bool(macos_cfg.get("enable_sshd", True)),
            "ssh_public_key_file": str(macos_cfg.get("ssh_public_key_file", "")).strip(),
            "disable_local_network_prompt": bool(macos_cfg.get("disable_local_network_prompt", True)),
            "platform_sleep": bool(macos_cfg.get("platform_sleep", False)),
            "kernel_args": kernel_args,
            "kernel_args_string": " ".join(kernel_args),
            "kernel_args_bytes": len(" ".join(kernel_args).encode("utf-8")),
            "text_fixups": list(DEFAULT_TEXT_FIXUPS),
        },
        "firmware": {
            "build_id": str(fw.get("build_id", "sheng-oss")),
            "vendor_hw": int(fw.get("vendor_hw", 0)),
            "disable_boot_guard": bool(fw.get("disable_boot_guard", True)),
            "silent_dxe": bool(fw.get("silent_dxe", True)),
        },
    }


def render_board_override_toml(resolved: dict[str, Any]) -> str:
    ident = resolved["identity"]
    st = resolved["storage"]
    ram = resolved["ram"]
    mac = resolved["macos"]
    profile = mac["os_profile"]

    lines = [
        "# SPDX-License-Identifier: BSD-2-Clause-Patent",
        "# Generated by tooling/config/resolve_profile.py — merge onto UniXNU-sheng/board.toml.",
        "",
        "[userdata]",
        f"first_lba = {st['macos_first_lba']}",
        f"last_lba = {st['macos_last_lba']}",
        f"lba_bytes = {st['lba_bytes']}",
        "",
        f'[os_overrides."{profile}".payload]',
        "timeout = 1",
        "size_mib = 256",
        f"kernel_args = {format_toml_value(mac['kernel_args'])}",
        f"text_fixups = {format_toml_value(mac['text_fixups'])}",
        "",
        f'[os_overrides."{profile}".payload.adt]',
        f'chip_id = {format_toml_value(ident["chip_id"])}',
        f'owned_memory_size = {format_toml_value(ram["owned_memory_size"])}',
        f'owned_memory_excluded_ranges = {int(ram["owned_memory_excluded_ranges"])}',
        "loader_inputs = true",
        f'owned_memory_outside_ranges = {int(ram["owned_memory_outside_ranges"])}',
        f'owned_memory_outside_reserved = {format_toml_value(ram["owned_memory_outside_reserved"])}',
        "",
        f'[os_overrides."{profile}".adt.defaults.u32]',
        "sleep-disabled = 1",
        "vmm-present = 1",
        f'"kern.maxvnodes" = {int(ram["kern_maxvnodes"])}',
        "",
        f'[os_overrides."{profile}".adt.product.string]',
        f'product-name = {format_toml_value(ident["product_name"])}',
        f'product-description = {format_toml_value(ident["product_description"])}',
        f'product-soc-name = {format_toml_value(ident["product_soc_name"])}',
        "",
        f'[os_overrides."{profile}".adt.chosen.bytes]',
        f'syscfg-v2-data = {format_toml_value(ident["syscfg_v2_data"])}',
        f'mac-address-wifi0 = {format_toml_value(ident["wifi_mac_hex"])}',
        "",
        f'[os_overrides."{profile}".adt.root.string]',
        f'serial-number = {format_toml_value(ident["serial_number"])}',
    ]
    if ident["mlb_serial"]:
        lines.append(f'mlb-serial-number = {format_toml_value(ident["mlb_serial"])}')
    if ident["platform_uuid"]:
        lines.extend([
            "",
            f'[os_overrides."{profile}".adt.chosen.string]',
            f'system-uuid = {format_toml_value(ident["platform_uuid"])}',
        ])
    lines.extend([
        "",
        f'[os_overrides."{profile}".payload.runtime]',
        f"data_gib = {st['data_gib']}",
        "",
    ])
    return "\n".join(lines)


def render_unixnu_toml(resolved: dict[str, Any]) -> str:
    bm = resolved["bootmenu"]
    st = resolved["storage"]
    mac = resolved["macos"]

    default_map = {"macos": "macos", "debian": "debian", "hyperos": "android"}
    default_id = default_map[bm["default"]]

    lines = [
        "# SPDX-License-Identifier: BSD-2-Clause-Patent",
        "# Generated /EFI/UniXNU/unixnu.toml matching UniXNULib Config.c schema",
        "version = 1",
        "",
        "[boot]",
        f'timeout = {bm["timeout"]}',
        f'default = {format_toml_value(default_id)}',
        "",
        "[ui]",
        "logo = true",
        f'tag_style = {format_toml_value(bm["tag_style"])}',
        f'boot_splash = {"true" if bm["boot_splash"] else "false"}',
    ]
    if bm["logo_bmp"]:
        lines.append('logo_bmp = "logo.bmp"')
    lines.extend([
        "",
        "[kits]",
        "autoload = false",
        "",
        "[[entry]]",
        'id = "macos"',
        f'title = {format_toml_value(bm["macos_title"])}',
        'type = "xnu"',
        'path = "Payloads/kernel.macho"',
        'initrd = "Payloads/scratch-data.img"',
        f'args = {format_toml_value(mac["kernel_args_string"])}',
        "",
    ])

    if st["mode"] == "triboot":
        deb_args = (
            f'udmabuf.size_limit_mb=256 root=PARTLABEL={st["debian_part_label"]} '
            'quiet splash plymouth.ignore-serial-consoles fbcon=map:1'
        )
        lines.extend([
            "[[entry]]",
            'id = "debian"',
            f'title = {format_toml_value(bm["debian_title"])}',
            'type = "linux"',
            f'path = {format_toml_value(st["debian_kernel_path"])}',
            f'dtb = {format_toml_value(st["debian_dtb_path"])}',
        ])
        if st.get("debian_initrd_path"):
            lines.append(f'initrd = {format_toml_value(st["debian_initrd_path"])}')
        lines.extend([
            f'args = {format_toml_value(deb_args)}',
            "",
        ])

    if st["mode"] in ("dualboot", "triboot"):
        lines.extend([
            "[[entry]]",
            'id = "android"',
            f'title = {format_toml_value(bm["hyperos_title"])}',
            'type = "action"',
            'action = "android"',
            "",
        ])

    if bm["show_install_entry"]:
        install_args = mac["kernel_args_string"] + " data-reset=1"
        lines.extend([
            "[[entry]]",
            'id = "macos-install"',
            'title = "Initialize macOS Data and boot"',
            'type = "xnu"',
            'confirm = "ERASE all macOS Data and re-initialize from seed?"',
            'path = "Payloads/kernel.macho"',
            'initrd = "Payloads/scratch-data.img"',
            f'args = {format_toml_value(install_args)}',
            "",
        ])

    lines.extend([
        "[[entry]]",
        'id = "fastboot"',
        'title = "Fastboot"',
        'type = "action"',
        'action = "fastboot"',
        "",
        "[[entry]]",
        'id = "reset"',
        'title = "Restart"',
        'type = "action"',
        'action = "reset"',
        "",
        "[[entry]]",
        'id = "shutdown"',
        'title = "Power off"',
        'type = "action"',
        'action = "shutdown"',
        "",
    ])
    return "\n".join(lines)


def render_build_env(resolved: dict[str, Any]) -> str:
    ident = resolved["identity"]
    hw = resolved["hardware"]
    st = resolved["storage"]
    fw = resolved["firmware"]
    bm = resolved["bootmenu"]
    mac = resolved["macos"]
    return "\n".join([
        "# SPDX-License-Identifier: BSD-2-Clause-Patent",
        f'export SHENG_OS_PROFILE="{mac["os_profile"]}"',
        f'export UNIXNU_UNIQUE_CHIP_ID="{ident["unique_chip_id"]}"',
        f'export SHENG_SERIAL_NUMBER="{ident["serial_number"]}"',
        f'export SHENG_WIFI_MAC="{ident["wifi_mac_hex"]}"',
        f'export SHENG_RAM_GB="{hw["ram_gb"]}"',
        f'export SHENG_STORAGE_MODE="{st["mode"]}"',
        f'export SHENG_MACOS_PART_LABEL="{st["macos_part_label"]}"',
        f'export SHENG_VENDOR_HW="{fw["vendor_hw"]}"',
        f'export SHENG_COVER_KEYBOARD="{1 if bm["enable_cover_keyboard"] else 0}"',
        f'export SHENG_MENU_TAG_STYLE="{bm["tag_style"]}"',
        f'export SHENG_CAMERA_MODE="{mac["camera_mode"]}"',
        f'export SHENG_AWDL_PROBE="{1 if mac["awdl_probe"] else 0}"',
        "",
    ])


def emit_resolved_artifacts(resolved: dict[str, Any], out_dir: Path) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": out_dir / "resolved-profile.json",
        "board_override": out_dir / "board.override.toml",
        "unixnu_toml": out_dir / "unixnu.toml",
        "build_env": out_dir / "build.env",
        "uefi_defines": out_dir / "uefi_defines.json",
    }
    write_text_lf(paths["json"], json.dumps(resolved, indent=2) + "\n")
    write_text_lf(paths["board_override"], render_board_override_toml(resolved))
    write_text_lf(paths["unixnu_toml"], render_unixnu_toml(resolved))
    write_text_lf(paths["build_env"], render_build_env(resolved))
    uefi_defs = {
        "ram_gb": resolved["hardware"]["ram_gb"],
        "uefi_high_ram_base": resolved["ram"]["uefi_high_ram_base"],
        "uefi_high_ram_max_end": resolved["ram"]["uefi_high_ram_max_end"],
        "vendor_hw": resolved["firmware"]["vendor_hw"],
        "build_id": resolved["firmware"]["build_id"],
        "disable_boot_guard": resolved["firmware"]["disable_boot_guard"],
        "silent_dxe": resolved["firmware"]["silent_dxe"],
        "enable_cover_keyboard": resolved["bootmenu"]["enable_cover_keyboard"],
        "boot_splash": resolved["bootmenu"]["boot_splash"],
        "tag_style": resolved["bootmenu"]["tag_style"],
    }
    write_text_lf(paths["uefi_defines"], json.dumps(uefi_defs, indent=2) + "\n")
    return paths
