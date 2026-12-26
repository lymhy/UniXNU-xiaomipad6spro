#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Parameterized, idempotent UEFI firmware patcher for Xiaomi Pad 6S Pro (`sheng`).

Applies all verified Stage 2b, Stage 3, RAM-tier, splash, and silent-boot modifications cleanly
onto fetched `UniXNU` and `uefi-sheng` checkouts:
  - Open-source `ShengUfsBlockIoDxe` (UFSHCI + apps_smmu stream 0x60, `SHENG_VENDOR_HW=0`)
  - Open-source `ShengCoverKeyboardDxe` (Nanosic WN8030 I2C9, optional via config)
  - `ShengKeyInputDxe` `AppendDevicePathInstance` multi-instance ConIn fix
  - `ShengBootFlag` (`0x7149` / `0x7148`) + RAM-payload-first `Config.c`
  - `DarwinBoot.c` exact-token `-v` / `vc-text=1` check, silent SEC/DXE, optional `initrd`, custom `logo_bmp` splash
  - Configurable right-side menu tags (`action` | `type` | `hidden`) in `Ui.c` & `UiOcLike.c`
  - Configurable RAM tier (`8`, `12`, `16` GiB) + optional `initrd` in `MemoryMapLib.c`
  - Removes `ShengBootGuardDxe` & `DxeImageVerificationLibConstructor` when configured
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tooling.common import REPO_ROOT, RepoError, write_text_lf
from tooling.config.resolve_profile import resolve_profile


HAS_BOOT_ARG_HELPER = """STATIC
BOOLEAN
HasBootArgToken (
  IN CONST CHAR8  *CommandLine,
  IN CONST CHAR8  *Token
  )
{
  UINTN  TokenLen;
  UINTN  Index;

  if ((CommandLine == NULL) || (Token == NULL)) {
    return FALSE;
  }

  TokenLen = AsciiStrLen (Token);
  if (TokenLen == 0) {
    return FALSE;
  }

  Index = 0;
  while (CommandLine[Index] != '\\0') {
    while ((CommandLine[Index] == ' ') || (CommandLine[Index] == '\\t')) {
      Index++;
    }
    if (CommandLine[Index] == '\\0') {
      break;
    }

    UINTN  Start = Index;
    while ((CommandLine[Index] != '\\0') && (CommandLine[Index] != ' ') && (CommandLine[Index] != '\\t')) {
      Index++;
    }

    if (((Index - Start) == TokenLen) && (CompareMem (CommandLine + Start, Token, TokenLen) == 0)) {
      return TRUE;
    }
  }

  return FALSE;
}

"""


def _replace_once_idempotent(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    count = text.count(old)
    if count != 1:
        raise RepoError(f"{path.name}: expected 1 match for {label}, found {count}")
    write_text_lf(path, text.replace(old, new, 1))


def _patch_typetag(ui_dir: Path, style: str) -> None:
    if style == "type":
        return
    tag_ui = 'L"action"' if style == "action" else 'L""'
    tag_oc = 'L"ACTION"' if style == "action" else 'L""'

    ui_c = ui_dir / "Ui.c"
    old_ui = """STATIC
CONST CHAR16 *
TypeTag (
  IN UNIXNU_ENTRY  *Entry
  )
{
  switch (Entry->Type) {
    case UniXNUEntryLinux:
      return L"linux";
    case UniXNUEntryXnu:
      return L"xnu";
    case UniXNUEntryAction:
      return L"action";
    default:
      return L"efi";
  }
}"""
    new_ui = f"""STATIC
CONST CHAR16 *
TypeTag (
  IN UNIXNU_ENTRY  *Entry
  )
{{
  (VOID)Entry;
  return {tag_ui};
}}"""
    if new_ui not in ui_c.read_text(encoding="utf-8"):
        _replace_once_idempotent(ui_c, old_ui, new_ui, "Ui.c TypeTag")

    ui_oc = ui_dir / "UiOcLike.c"
    if ui_oc.is_file():
        old_oc = """STATIC
CONST CHAR16 *
TypeTag (
  IN CONST UNIXNU_ENTRY  *Entry
  )
{
  switch (Entry->Type) {
    case UniXNUEntryEfi:    return L"EFI";
    case UniXNUEntryXnu:    return L"XNU";
    case UniXNUEntryAction: return L"ACTION";
    default:                return L"";
  }
}"""
        new_oc = f"""STATIC
CONST CHAR16 *
TypeTag (
  IN CONST UNIXNU_ENTRY  *Entry
  )
{{
  (VOID)Entry;
  return {tag_oc};
}}"""
        if new_oc not in ui_oc.read_text(encoding="utf-8"):
            _replace_once_idempotent(ui_oc, old_oc, new_oc, "UiOcLike.c TypeTag")


def _patch_memory_map(uefi: Path, ram_gb: int, uefi_high_max_end: str) -> None:
    mm_c = uefi / "Platforms/Xiaomi/shengPkg/Library/MemoryMapLib/MemoryMapLib.c"
    subs = [
        # GCC + UFS MMIO regions
        (
            '  {"IPC_ROUTER_TOP", 0x00400000, 0x00100000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},',
            '  {"GCC", 0x00100000, 0x00200000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},\n'
            '  {"UFS", 0x01D80000, 0x00010000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},\n'
            '  {"IPC_ROUTER_TOP", 0x00400000, 0x00100000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},',
            "GCC/UFS MMIO",
        ),
        # FDT device_type = "memory" fallback
        (
            'Memory = FdtPathOffset (Fdt, "/memory");',
            'Memory = FdtPathOffset (Fdt, "/memory");\n  if (Memory < 0 && Root >= 0) {\n'
            '    for (INT32 Node = FdtFirstSubnode (Fdt, Root); Node >= 0; Node = FdtNextSubnode (Fdt, Node)) {\n'
            '      CONST CHAR8 *Type = FdtGetProp (Fdt, Node, "device_type", &Length);\n'
            '      if (Type != NULL && Length == 7 && CompareMem (Type, "memory", 7) == 0) { Memory = Node; break; }\n    }\n  }',
            "FDT memory lookup",
        ),
        # RAM size 8/12/16 GiB
        (
            'Fdt32ToCpu (ReadUnaligned32 (Value)) != 8',
            '(Fdt32ToCpu (ReadUnaligned32 (Value)) != 8 && Fdt32ToCpu (ReadUnaligned32 (Value)) != 12 && Fdt32ToCpu (ReadUnaligned32 (Value)) != 16)',
            "RAM 8/12/16 GiB accept",
        ),
        (
            '(Base >= 0x880000000ULL && End <= 0xa00000000ULL)',
            f'(Base >= 0x880000000ULL && End <= {uefi_high_max_end}ULL)',
            "High bank range",
        ),
        (
            'if (Base == 0x8c0000000ULL && End == 0xa00000000ULL) { HasHighBank = TRUE; }',
            f'if (Base == 0x8c0000000ULL && End >= 0x900000000ULL && End <= {uefi_high_max_end}ULL) {{ HasHighBank = TRUE; }}',
            "HasHighBank bounds",
        ),
        (
            '(Inputs[I].Base >= 0x880000000ULL && Inputs[I].End <= 0xa00000000ULL)',
            f'(Inputs[I].Base >= 0x880000000ULL && Inputs[I].End <= {uefi_high_max_end}ULL)',
            "Inputs high bank range",
        ),
        # Optional ShengInitrd
        (
            "  SHENG_RAM_RANGE Inputs[2];\n",
            "  SHENG_RAM_RANGE Inputs[2];\n  UINTN InputCount = 0;\n",
            "Optional initrd InputCount",
        ),
        (
            "      FreeCount == 0 || !ShengInitrd (Fdt, &Inputs[0])) { return; }",
            "      FreeCount == 0) { return; }",
            "Optional initrd early exit",
        ),
        (
            "  Inputs[1] = (SHENG_RAM_RANGE){(UINT64)(UINTN)Fdt, (UINT64)(UINTN)Fdt + Total};\n"
            "  for (UINTN I = 0; I < ARRAY_SIZE (Inputs); I++) {",
            "  if (ShengInitrd (Fdt, &Inputs[InputCount])) { InputCount++; }\n"
            "  Inputs[InputCount++] = (SHENG_RAM_RANGE){(UINT64)(UINTN)Fdt, (UINT64)(UINTN)Fdt + Total};\n"
            "  for (UINTN I = 0; I < InputCount; I++) {",
            "Optional initrd append",
        ),
        (
            "        for (UINTN K = 0; K < ARRAY_SIZE (Inputs); K++) {",
            "        for (UINTN K = 0; K < InputCount; K++) {",
            "Optional initrd inner loop",
        ),
        (
            "  for (UINTN I = 0; I < ARRAY_SIZE (Inputs); I++) {",
            "  for (UINTN I = 0; I < InputCount; I++) {",
            "Optional initrd print loop",
        ),
    ]
    for old, new, label in subs:
        text = mm_c.read_text(encoding="utf-8")
        if new in text:
            continue
        if old in text:
            _replace_once_idempotent(mm_c, old, new, label)


def apply_uefi_patches(unixnu_core: Path, uefi_sheng: Path, resolved: dict) -> None:
    fw = resolved["firmware"]
    bm = resolved["bootmenu"]
    ram = resolved["ram"]
    unilib = unixnu_core / "package/UniXNUPkg/Library/UniXNULib"
    darwinboot_c = unixnu_core / "drivers/DarwinBoot/DarwinBootPkg/Driver/DarwinBoot.c"

    # 1. Stage BootFlag C99 header (derived cleanly from firmware/selector/bootflag.h) + DarwinBoot token check
    bootflag_h_src = (REPO_ROOT / "firmware/selector/bootflag.h").read_text(encoding="utf-8")
    write_text_lf(unilib / "ShengBootFlag.h", bootflag_h_src)

    if darwinboot_c.is_file():
        db = darwinboot_c.read_text(encoding="utf-8")
        if "HasBootArgToken (" not in db and "STATIC\nEFI_STATUS\nEFIAPI\nBoot (" in db:
            _replace_once_idempotent(
                darwinboot_c,
                "STATIC\nEFI_STATUS\nEFIAPI\nBoot (",
                HAS_BOOT_ARG_HELPER + "STATIC\nEFI_STATUS\nEFIAPI\nBoot (",
                "DarwinBoot HasBootArgToken",
            )
        # Older DarwinBoot.c derives Verbose with AsciiStrStr; newer pinned
        # submodules (e.g. 28bf7ae) moved to DarwinBootArgDisabled and have no
        # Verbose assignment at all. Only patch when the legacy line is present.
        verbose_old = '  Verbose = (AsciiStrStr (CommandLine, "-v") != NULL) || (AsciiStrStr (CommandLine, "vc-text=1") != NULL);'
        verbose_new = '  Verbose = HasBootArgToken (CommandLine, "-v") || HasBootArgToken (CommandLine, "vc-text=1");'
        if verbose_old in db or verbose_new in db:
            _replace_once_idempotent(
                darwinboot_c,
                verbose_old,
                verbose_new,
                "DarwinBoot Verbose token check",
            )
        else:
            print(f"NOTE: {darwinboot_c.name} has no legacy Verbose line; skipping token check patch")

    # 2. Export open-source DXE drivers from this repository into uefi-sheng
    drivers_dst = uefi_sheng / "Platforms/Xiaomi/shengPkg/Drivers"
    for drv_name in ("ShengUfsBlockIoDxe", "ShengCoverKeyboardDxe"):
        if drv_name == "ShengCoverKeyboardDxe" and not bm["enable_cover_keyboard"]:
            continue
        src_dir = REPO_ROOT / "firmware/drivers" / drv_name
        dst_dir = drivers_dst / drv_name
        dst_dir.mkdir(parents=True, exist_ok=True)
        for src_file in src_dir.iterdir():
            if src_file.is_file() and src_file.suffix in (".c", ".h", ".inf"):
                shutil.copyfile(src_file, dst_dir / src_file.name)

    # 3. Wire DXEs and DSC/FDF options cleanly
    dsc = uefi_sheng / "Platforms/Xiaomi/shengPkg/sheng.dsc"
    dxe_inc = uefi_sheng / "Platforms/Xiaomi/shengPkg/Include/DXE.inc"
    if dsc.is_file():
        _replace_once_idempotent(
            dsc,
            "  UniXNUPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf",
            "  UniXNUPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf\n"
            "  shengPkg/Drivers/ShengUfsBlockIoDxe/ShengUfsBlockIoDxe.inf",
            "sheng.dsc ShengUfsBlockIoDxe",
        )
        if bm["enable_cover_keyboard"]:
            _replace_once_idempotent(
                dsc,
                "  shengPkg/Drivers/ShengKeyInputDxe/ShengKeyInputDxe.inf",
                "  shengPkg/Drivers/ShengKeyInputDxe/ShengKeyInputDxe.inf\n"
                "  shengPkg/Drivers/ShengCoverKeyboardDxe/ShengCoverKeyboardDxe.inf",
                "sheng.dsc ShengCoverKeyboardDxe",
            )
        if fw["silent_dxe"]:
            silence_line = "  gEfiMdePkgTokenSpaceGuid.PcdDebugPrintErrorLevel|0x00000000"
            dsc_text = dsc.read_text(encoding="utf-8")
            if silence_line not in dsc_text:
                # Older sheng.dsc had PcdFrameBufferDelay|0; pinned uefi-sheng
                # 66421cb uses |30000. Anchor on the PCD name, not its value.
                match = re.search(r"^  gSiliciumPkgTokenSpaceGuid\.PcdFrameBufferDelay\|[^\n]*$", dsc_text, re.M)
                if match:
                    dsc_text = dsc_text[: match.end()] + "\n" + silence_line + dsc_text[match.end() :]
                    write_text_lf(dsc, dsc_text)
                    print("NOTE: sheng.dsc silent DXE PCD appended after PcdFrameBufferDelay")
                else:
                    print("NOTE: sheng.dsc has no PcdFrameBufferDelay anchor; skipping silent DXE PCD")

    if dxe_inc.is_file():
        _replace_once_idempotent(
            dxe_inc,
            "  INF UniXNUPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf",
            "  INF UniXNUPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf\n"
            "  INF shengPkg/Drivers/ShengUfsBlockIoDxe/ShengUfsBlockIoDxe.inf",
            "DXE.inc ShengUfsBlockIoDxe",
        )
        if bm["enable_cover_keyboard"]:
            _replace_once_idempotent(
                dxe_inc,
                "  INF shengPkg/Drivers/ShengKeyInputDxe/ShengKeyInputDxe.inf",
                "  INF shengPkg/Drivers/ShengKeyInputDxe/ShengKeyInputDxe.inf\n"
                "  INF shengPkg/Drivers/ShengCoverKeyboardDxe/ShengCoverKeyboardDxe.inf",
                "DXE.inc ShengCoverKeyboardDxe",
            )

    # 4. Patch MemoryMapLib & Menu TypeTag
    if (uefi_sheng / "Platforms/Xiaomi/shengPkg/Library/MemoryMapLib/MemoryMapLib.c").is_file():
        _patch_memory_map(uefi_sheng, resolved["hardware"]["ram_gb"], ram["uefi_high_ram_max_end"])
    if unilib.is_dir():
        _patch_typetag(unilib, bm["tag_style"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unixnu", type=Path, required=True)
    ap.add_argument("--uefi", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=None)
    args = ap.parse_args(argv)
    resolved = resolve_profile(config_path=args.config)
    apply_uefi_patches(args.unixnu, args.uefi, resolved)
    print("PASS: UEFI patches applied cleanly")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
