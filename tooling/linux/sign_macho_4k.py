#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pure-Python 4 KiB-page Mach-O ad-hoc LC_CODE_SIGNATURE signer matching Apple codesign.

Replaces macOS `codesign -s -` on Linux so AMFI on macOS 27.3 validates every cross-compiled
arm64e Mach-O binary, dylib, and bundle (`pageSize = 12` / 4096 B, CodeDirectory v0x20400).
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import struct
import sys

MH_MAGIC_64 = 0xFEEDFACF
MH_EXECUTE = 0x2
LC_SYMTAB = 0x2
LC_DYSYMTAB = 0xB
LC_SEGMENT_64 = 0x19
LC_CODE_SIGNATURE = 0x1D
LC_DYLD_INFO = 0x22
LC_FUNCTION_STARTS = 0x26
LC_DATA_IN_CODE = 0x29
LC_DYLIB_CODE_SIGN_DRS = 0x2B
LC_LINKER_OPTIMIZATION_HINT = 0x2E
LC_DYLD_INFO_ONLY = 0x80000022
LC_DYLD_EXPORTS_TRIE = 0x80000033
LC_DYLD_CHAINED_FIXUPS = 0x80000034

CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CSMAGIC_REQUIREMENTS = 0xFADE0C01
CSMAGIC_BLOBWRAPPER = 0xFADE0B01
CSSLOT_CODEDIRECTORY = 0x0
CSSLOT_REQUIREMENTS = 0x2
CSSLOT_SIGNATURESLOT = 0x10000
CS_SUPPORTSEXECSEG = 0x20400
CS_ADHOC = 0x2
CS_EXECSEG_MAIN_BINARY = 0x1

PAGE_SIZE = 4096
PAGE_SHIFT = 12
VM_PAGE_SIZE = 0x4000
CMS_RESERVE_BYTES = 18000


def align_up(v: int, a: int) -> int:
    return (v + a - 1) & ~(a - 1)


def _max_linkedit_end(d: bytes | bytearray, cmd: int, off: int) -> int:
    if cmd == LC_SYMTAB:
        so, ns, sto, sts = struct.unpack_from("<4I", d, off + 8)
        return max(so + ns * 16 if ns else 0, sto + sts if sts else 0)
    if cmd == LC_DYSYMTAB:
        v = struct.unpack_from("<18I", d, off + 8)
        return max(
            v[6] + v[7] * 8 if v[7] else 0,
            v[8] + v[9] * 56 if v[9] else 0,
            v[10] + v[11] * 4 if v[11] else 0,
            v[12] + v[13] * 4 if v[13] else 0,
            v[14] + v[15] * 8 if v[15] else 0,
            v[16] + v[17] * 8 if v[17] else 0,
        )
    if cmd in (LC_DYLD_INFO, LC_DYLD_INFO_ONLY):
        v = struct.unpack_from("<10I", d, off + 8)
        return max((v[i] + v[i + 1] if v[i + 1] else 0) for i in range(0, 10, 2))
    if cmd in (
        LC_FUNCTION_STARTS,
        LC_DATA_IN_CODE,
        LC_DYLIB_CODE_SIGN_DRS,
        LC_LINKER_OPTIMIZATION_HINT,
        LC_DYLD_EXPORTS_TRIE,
        LC_DYLD_CHAINED_FIXUPS,
    ):
        do, ds = struct.unpack_from("<2I", d, off + 8)
        return do + ds if ds else 0
    return 0


def parse_macho(buf: bytes | bytearray) -> dict:
    if len(buf) < 32:
        raise ValueError("Mach-O buffer shorter than 32-byte header")
    magic, _, _, ftype, ncmds, scmds, _, _ = struct.unpack_from("<8I", buf, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(f"Expected 64-bit little-endian Mach-O (0xfeedfacf), got {hex(magic)}")
    off = 32
    text = le = cs = None
    min_sec, max_le = len(buf), 0
    for idx in range(ncmds):
        cmd, csz = struct.unpack_from("<2I", buf, off)
        if cmd == LC_SEGMENT_64:
            name = buf[off + 8 : off + 24].split(b"\0", 1)[0].decode("ascii", "replace")
            va, vs, fo, fs, _, _, ns, _ = struct.unpack_from("<4Q4I", buf, off + 24)
            info = dict(cmd_off=off, vmaddr=va, vmsize=vs, fileoff=fo, filesize=fs)
            if name == "__TEXT":
                text = info
            elif name == "__LINKEDIT":
                le = info
            elif fo > 0 and fs > 0:
                min_sec = min(min_sec, fo)
            for s in range(ns):
                so = struct.unpack_from("<I", buf, off + 72 + s * 80 + 48)[0]
                if so > 0:
                    min_sec = min(min_sec, so)
        elif cmd == LC_CODE_SIGNATURE:
            do, ds = struct.unpack_from("<2I", buf, off + 8)
            cs = dict(idx=idx, cmd_off=off, cmdsize=csz, dataoff=do, datasize=ds)
        else:
            max_le = max(max_le, _max_linkedit_end(buf, cmd, off))
        off += csz
    if text is None or le is None:
        raise ValueError("Mach-O missing __TEXT or __LINKEDIT segment")
    return dict(
        filetype=ftype,
        ncmds=ncmds,
        sizeofcmds=scmds,
        text=text,
        le=le,
        cs=cs,
        min_sec=min_sec,
        max_le=max_le,
    )


def strip_sig(buf: bytearray) -> bytearray:
    info = parse_macho(buf)
    cs = info["cs"]
    if cs is None:
        return buf
    cs_off = cs["dataoff"]
    if cs_off < info["max_le"]:
        raise ValueError("LC_CODE_SIGNATURE precedes __LINKEDIT data")
    end_cmds = 32 + info["sizeofcmds"]
    tail = bytes(buf[cs["cmd_off"] + cs["cmdsize"] : end_cmds])
    buf[cs["cmd_off"] : cs["cmd_off"] + len(tail)] = tail
    buf[cs["cmd_off"] + len(tail) : end_cmds] = b"\0" * cs["cmdsize"]
    struct.pack_into("<2I", buf, 16, info["ncmds"] - 1, info["sizeofcmds"] - cs["cmdsize"])
    le_fs = cs_off - info["le"]["fileoff"]
    struct.pack_into("<Q", buf, info["le"]["cmd_off"] + 32, align_up(le_fs, VM_PAGE_SIZE))
    struct.pack_into("<Q", buf, info["le"]["cmd_off"] + 48, le_fs)
    return bytearray(buf[:cs_off])


def sign_macho_4k(
    raw: bytes,
    ident: str,
    info_plist: bytes | None = None,
    code_res: bytes | None = None,
    flags: int = CS_ADHOC,
) -> tuple[bytes, str]:
    """Attach a 4 KiB-page ad-hoc LC_CODE_SIGNATURE to a 64-bit LE Mach-O image."""
    buf = strip_sig(bytearray(raw))
    info = parse_macho(buf)
    end_cmds = 32 + info["sizeofcmds"]
    if end_cmds + 16 > info["min_sec"]:
        raise ValueError("Insufficient Mach-O header pad for LC_CODE_SIGNATURE (link with -Wl,-headerpad_max_install_names)")
    cs_off = align_up(len(buf), 16)
    buf.extend(b"\0" * (cs_off - len(buf)))
    n_spec = 3 if code_res is not None else 2
    ident_b = ident.encode("utf-8") + b"\0"
    n_code = (cs_off + PAGE_SIZE - 1) // PAGE_SIZE
    cd_len = 88 + len(ident_b) + (n_spec + n_code) * 32
    sb_len = 36 + cd_len + 12 + 8
    cs_size = align_up(sb_len + CMS_RESERVE_BYTES, 16)

    struct.pack_into("<4I", buf, end_cmds, LC_CODE_SIGNATURE, 16, cs_off, cs_size)
    struct.pack_into("<2I", buf, 16, info["ncmds"] + 1, info["sizeofcmds"] + 16)
    le_fs = (cs_off + cs_size) - info["le"]["fileoff"]
    struct.pack_into("<Q", buf, info["le"]["cmd_off"] + 32, align_up(le_fs, VM_PAGE_SIZE))
    struct.pack_into("<Q", buf, info["le"]["cmd_off"] + 48, le_fs)

    req_b = struct.pack(">3I", CSMAGIC_REQUIREMENTS, 12, 0)
    cms_b = struct.pack(">2I", CSMAGIC_BLOBWRAPPER, 8)
    specs = [
        hashlib.sha256(info_plist).digest() if info_plist is not None else bytes(32),
        hashlib.sha256(req_b).digest(),
    ]
    if code_res is not None:
        specs.append(hashlib.sha256(code_res).digest())
    code_h = b"".join(
        hashlib.sha256(bytes(buf[i : min(i + PAGE_SIZE, cs_off)])).digest()
        for i in range(0, cs_off, PAGE_SIZE)
    )
    exec_flags = CS_EXECSEG_MAIN_BINARY if info["filetype"] == MH_EXECUTE else 0
    cl32, cl64 = (cs_off, 0) if cs_off < (1 << 32) else (0, cs_off)
    cd_hdr = struct.pack(
        ">9I4B4I4Q",
        CSMAGIC_CODEDIRECTORY,
        cd_len,
        CS_SUPPORTSEXECSEG,
        flags,
        88 + len(ident_b) + n_spec * 32,
        88,
        n_spec,
        n_code,
        cl32,
        32,
        2,
        0,
        PAGE_SHIFT,
        0,
        0,
        0,
        0,
        cl64,
        info["text"]["fileoff"],
        info["text"]["filesize"],
        exec_flags,
    )
    cd = cd_hdr + ident_b + b"".join(reversed(specs)) + code_h
    if len(cd) != cd_len:
        raise AssertionError(f"CodeDirectory size mismatch: {len(cd)} != {cd_len}")
    cdhash = hashlib.sha256(cd).hexdigest()[:40]
    sb = (
        struct.pack(
            ">3I6I",
            CSMAGIC_EMBEDDED_SIGNATURE,
            sb_len,
            3,
            CSSLOT_CODEDIRECTORY,
            36,
            CSSLOT_REQUIREMENTS,
            36 + len(cd),
            CSSLOT_SIGNATURESLOT,
            36 + len(cd) + 12,
        )
        + cd
        + req_b
        + cms_b
    )
    return bytes(buf) + sb + b"\0" * (cs_size - len(sb)), cdhash


def verify_macho_4k(raw: bytes) -> dict:
    """Verify embedded 4 KiB-page CodeDirectory page hashes against the Mach-O image."""
    info = parse_macho(raw)
    cs = info["cs"]
    if cs is None:
        raise ValueError("Mach-O has no LC_CODE_SIGNATURE")
    sb_off = cs["dataoff"]
    magic, sb_len, blob_count = struct.unpack_from(">3I", raw, sb_off)
    if magic != CSMAGIC_EMBEDDED_SIGNATURE:
        raise ValueError(f"Bad SuperBlob magic {hex(magic)}")
    cd_rel = None
    for i in range(blob_count):
        slot_type, slot_off = struct.unpack_from(">2I", raw, sb_off + 12 + 8 * i)
        if slot_type == CSSLOT_CODEDIRECTORY:
            cd_rel = slot_off
            break
    if cd_rel is None:
        raise ValueError("SuperBlob missing CSSLOT_CODEDIRECTORY")
    cd_off = sb_off + cd_rel
    cd_magic, cd_len, version, flags, hash_off, ident_off, n_spec, n_code, cl32, hash_sz, hash_type, _, pshift = struct.unpack_from(
        ">9I4B", raw, cd_off
    )
    if cd_magic != CSMAGIC_CODEDIRECTORY:
        raise ValueError(f"Bad CodeDirectory magic {hex(cd_magic)}")
    if pshift != PAGE_SHIFT:
        raise ValueError(f"Expected 4 KiB pageSize shift=12, got {pshift}")
    if hash_sz != 32 or hash_type != 2:
        raise ValueError(f"Expected SHA-256 (size=32,type=2), got size={hash_sz},type={hash_type}")
    ident = raw[cd_off + ident_off : cd_off + hash_off - n_spec * 32].split(b"\0", 1)[0].decode("utf-8")
    cdhash = hashlib.sha256(raw[cd_off : cd_off + cd_len]).hexdigest()[:40]
    code_limit = cl32 if cl32 else sb_off
    hashes_base = cd_off + hash_off
    for p in range(n_code):
        chunk = raw[p * PAGE_SIZE : min((p + 1) * PAGE_SIZE, code_limit)]
        expected = raw[hashes_base + p * 32 : hashes_base + (p + 1) * 32]
        actual = hashlib.sha256(chunk).digest()
        if actual != expected:
            raise ValueError(f"Code page {p} SHA-256 mismatch")
    return {
        "identifier": ident,
        "cdhash": cdhash,
        "version": version,
        "flags": flags,
        "page_size": 1 << pshift,
        "n_code_slots": n_code,
        "n_special_slots": n_spec,
        "code_limit": code_limit,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input_macho", type=Path)
    ap.add_argument("--identifier", help="Code signing identifier")
    ap.add_argument("--info-plist", type=Path, default=None)
    ap.add_argument("--code-resources", type=Path, default=None)
    ap.add_argument("--output", type=Path, default=None)
    ap.add_argument("--verify", action="store_true", help="Verify existing 4 KiB signature instead of signing")
    ap.add_argument("--cdhash", action="store_true", help="Print only the 40-char hex CDHash")
    a = ap.parse_args(argv)

    raw = a.input_macho.read_bytes()
    if a.verify:
        meta = verify_macho_4k(raw)
        print(meta["cdhash"] if a.cdhash else f"OK id={meta['identifier']} cdhash={meta['cdhash']} pages={meta['n_code_slots']}")
        return 0
    if not a.identifier:
        ap.error("--identifier is required when signing")
    signed, cdhash = sign_macho_4k(
        raw,
        a.identifier,
        a.info_plist.read_bytes() if a.info_plist else None,
        a.code_resources.read_bytes() if a.code_resources else None,
    )
    out = a.output or a.input_macho
    tmp = out.with_name(f".{out.name}.tmp.{os.getpid()}")
    tmp.write_bytes(signed)
    if out.exists() or a.output is None:
        os.chmod(tmp, a.input_macho.stat().st_mode)
    tmp.replace(out)
    print(cdhash if a.cdhash else f"CDHash: {cdhash}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
