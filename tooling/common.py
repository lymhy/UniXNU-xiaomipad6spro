# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Shared stdlib-only helpers: Python 3.10+ TOML parsing, hashing, and partition guards."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

# Only `boot_a` may ever be targeted by automated fastboot flashing.
ALLOWED_FLASH_PARTITIONS = frozenset({"boot_a"})

FORBIDDEN_PARTITIONS = frozenset({
    "sda30",
    "macos",
    "userdata",
    "boot_b",
    "dtbo_a",
    "dtbo_b",
    "vendor_boot_a",
    "vendor_boot_b",
    "init_boot_a",
    "init_boot_b",
    "super",
    "vbmeta_a",
    "vbmeta_b",
    "vbmeta_system_a",
    "vbmeta_system_b",
    "persist",
    "xbl_a",
    "xbl_b",
    "xbl_config_a",
    "xbl_config_b",
    "abl_a",
    "abl_b",
    "tz_a",
    "tz_b",
    "hyp_a",
    "hyp_b",
    "devcfg_a",
    "devcfg_b",
    "linux",
    "debian",
    "esp",
})


class RepoError(RuntimeError):
    """Raised when configuration validation, packaging, or verification fails."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def write_text_lf(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text.replace("\r\n", "\n"))


def _strip_toml_comment(line: str) -> str:
    in_dq = False
    in_sq = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_dq:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        else:
            if ch == '"':
                in_dq = True
            elif ch == "'":
                in_sq = True
            elif ch == "#":
                return line[:idx]
    return line


def _split_toml_key_path(raw: str) -> list[str]:
    parts: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        while i < n and raw[i] in " \t":
            i += 1
        if i >= n:
            break
        if raw[i] in ('"', "'"):
            q = raw[i]
            i += 1
            start = i
            buf = []
            while i < n and raw[i] != q:
                if q == '"' and raw[i] == "\\" and i + 1 < n:
                    buf.append(raw[i + 1])
                    i += 2
                else:
                    buf.append(raw[i])
                    i += 1
            if i >= n:
                raise RepoError(f"Unterminated quoted TOML key: {raw!r}")
            i += 1
            parts.append("".join(buf) if q == '"' else raw[start : i - 1])
        else:
            start = i
            while i < n and raw[i] not in ". \t":
                i += 1
            parts.append(raw[start:i])
        while i < n and raw[i] in " \t":
            i += 1
        if i < n:
            if raw[i] != ".":
                raise RepoError(f"Expected '.' in TOML key path: {raw!r}")
            i += 1
    return parts


def _parse_toml_value(raw: str) -> Any:
    s = raw.strip()
    if not s:
        raise RepoError("Empty TOML value")
    if s == "true":
        return True
    if s == "false":
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        if s.startswith("'"):
            return s[1:-1]
        out: list[str] = []
        i = 1
        end = len(s) - 1
        escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
        while i < end:
            if s[i] == "\\" and i + 1 < end:
                nxt = s[i + 1]
                if nxt in escapes:
                    out.append(escapes[nxt])
                    i += 2
                    continue
                if nxt == "x" and i + 3 < end:
                    out.append(chr(int(s[i + 2 : i + 4], 16)))
                    i += 4
                    continue
            out.append(s[i])
            i += 1
        return "".join(out)
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        items: list[Any] = []
        cur: list[str] = []
        depth = 0
        in_dq = False
        in_sq = False
        esc = False
        for ch in inner:
            if esc:
                cur.append(ch)
                esc = False
                continue
            if in_dq:
                cur.append(ch)
                if ch == "\\":
                    esc = True
                elif ch == '"':
                    in_dq = False
                continue
            if in_sq:
                cur.append(ch)
                if ch == "'":
                    in_sq = False
                continue
            if ch == '"':
                in_dq = True
                cur.append(ch)
            elif ch == "'":
                in_sq = True
                cur.append(ch)
            elif ch in "[{":
                depth += 1
                cur.append(ch)
            elif ch in "]}":
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                piece = "".join(cur).strip()
                if piece:
                    items.append(_parse_toml_value(piece))
                cur = []
            else:
                cur.append(ch)
        tail = "".join(cur).strip()
        if tail:
            items.append(_parse_toml_value(tail))
        return items
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        table: dict[str, Any] = {}
        if not inner:
            return table
        # Simple inline tables without nested braces for pins/configs
        for part in inner.split(","):
            if "=" not in part:
                raise RepoError(f"Invalid inline table entry: {part!r}")
            k_raw, v_raw = part.split("=", 1)
            key_path = _split_toml_key_path(k_raw.strip())
            if len(key_path) != 1:
                raise RepoError(f"Unsupported nested inline key: {k_raw!r}")
            table[key_path[0]] = _parse_toml_value(v_raw.strip())
        return table
    clean = s.replace("_", "")
    if re.fullmatch(r"[+-]?0x[0-9a-fA-F]+", clean):
        return int(clean, 16)
    if re.fullmatch(r"[+-]?\d+", clean):
        return int(clean, 10)
    if re.fullmatch(r"[+-]?\d+\.\d+", clean):
        return float(clean)
    raise RepoError(f"Unsupported TOML value literal: {s!r}")


def _bracket_balance(text: str) -> int:
    depth = 0
    in_dq = False
    in_sq = False
    esc = False
    for ch in text:
        if esc:
            esc = False
            continue
        if in_dq:
            if ch == "\\":
                esc = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        else:
            if ch == '"':
                in_dq = True
            elif ch == "'":
                in_sq = True
            elif ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
    return depth


def parse_toml_text(text: str) -> dict[str, Any]:
    """Parse TOML using stdlib `tomllib` (3.11+) or clean stdlib fallback (3.10)."""
    try:
        import tomllib  # type: ignore[attr-defined]

        return tomllib.loads(text)
    except ModuleNotFoundError:
        pass

    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    lines = text.replace("\r\n", "\n").split("\n")
    idx = 0
    while idx < len(lines):
        raw_line = _strip_toml_comment(lines[idx]).strip()
        idx += 1
        if not raw_line:
            continue
        if raw_line.startswith("[[") and raw_line.endswith("]]"):
            path = _split_toml_key_path(raw_line[2:-2].strip())
            parent = root
            for part in path[:-1]:
                parent = parent.setdefault(part, {})
            arr = parent.setdefault(path[-1], [])
            new_tbl: dict[str, Any] = {}
            arr.append(new_tbl)
            current = new_tbl
            continue
        if raw_line.startswith("[") and raw_line.endswith("]"):
            path = _split_toml_key_path(raw_line[1:-1].strip())
            parent = root
            for part in path:
                nxt = parent.get(part)
                if nxt is None:
                    nxt = {}
                    parent[part] = nxt
                elif not isinstance(nxt, dict):
                    raise RepoError(f"TOML key conflict at section {path}")
                parent = nxt
            current = parent
            continue
        if "=" not in raw_line:
            raise RepoError(f"Expected '=' in TOML line: {raw_line!r}")
        key_raw, val_raw = raw_line.split("=", 1)
        val_buf = [val_raw.strip()]
        while _bracket_balance(" ".join(val_buf)) > 0 and idx < len(lines):
            nxt_line = _strip_toml_comment(lines[idx]).strip()
            idx += 1
            if nxt_line:
                val_buf.append(nxt_line)
        key_path = _split_toml_key_path(key_raw.strip())
        target = current
        for part in key_path[:-1]:
            target = target.setdefault(part, {})
        target[key_path[-1]] = _parse_toml_value(" ".join(val_buf))
    return root


def load_toml(path: Path) -> dict[str, Any]:
    return parse_toml_text(Path(path).read_text(encoding="utf-8"))


def format_toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, str):
        escaped = val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    if isinstance(val, (list, tuple)):
        return "[" + ", ".join(format_toml_value(x) for x in val) + "]"
    raise RepoError(f"Cannot serialize TOML value of type {type(val).__name__}")


def deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge_dicts(out[k], v)
        else:
            out[k] = v
    return out
