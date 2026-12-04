#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Structural privacy, proprietary-blob, CRLF, and SPDX license compliance scanner.

Scans all non-ignored files in a repository tree using structural regexes and extension
denylists (never storing real secrets or personal identifiers in the scanner itself).
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]

ALLOWED_PLACEHOLDER_USERS = frozenset({
    "user",
    "builder",
    "runner",
    "ubuntu",
    "example",
    "yourname",
    "your-user",
})

FORBIDDEN_EXTENSIONS = frozenset({
    ".img",
    ".bin",
    ".mbn",
    ".fd",
    ".dmg",
    ".ipsw",
    ".aea",
    ".key",
    ".pem",
    ".p12",
    ".zst",
    ".bmp",
})

LF_REQUIRED_EXTENSIONS = frozenset({".c", ".h", ".py", ".sh", ".inf", ".toml", ".yml", ".yaml", ".md", ".json"})
LF_REQUIRED_NAMES = frozenset({"sheng-build", "Makefile", ".gitattributes", ".editorconfig", ".gitignore"})
SPDX_REQUIRED_EXTENSIONS = frozenset({".c", ".h", ".py", ".sh"})
SPDX_REQUIRED_NAMES = frozenset({"sheng-build", "Makefile"})

RE_PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
RE_GH_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
RE_WIN_USER_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]Users[\\/]([A-Za-z0-9._-]+)")
RE_LINUX_HOME_PATH = re.compile(r"(?<![A-Za-z0-9_])/home/([A-Za-z0-9._-]+)")
RE_PRIVATE_IP = re.compile(
    r"\b(?:10\.(?:0|[1-9]\d{0,2})\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b"
)


def _iter_repo_files(root: Path) -> list[Path]:
    if (root / ".git").exists():
        try:
            out = subprocess.check_output(
                ["git", "-c", "safe.directory=*", "-C", str(root), "ls-files", "-z", "-c", "-o", "--exclude-standard"],
            )
            rels = [p for p in out.decode("utf-8", errors="replace").split("\0") if p]
            return sorted(root / rel for rel in rels if (root / rel).is_file())
        except Exception:
            pass
    files: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in (".git", "__pycache__", "out", "build", "work", ".cache", "private") for part in rel_parts):
            continue
        files.append(p)
    return sorted(files)


def scan_repository(root: Path) -> list[str]:
    errors: list[str] = []
    root = Path(root)

    for path in _iter_repo_files(root):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        name = path.name

        if suffix in FORBIDDEN_EXTENSIONS:
            errors.append(f"{rel}: forbidden binary/blob extension '{suffix}'")
            continue

        raw = path.read_bytes()
        if (suffix in LF_REQUIRED_EXTENSIONS or name in LF_REQUIRED_NAMES) and b"\r\n" in raw:
            errors.append(f"{rel}: contains CRLF (must be Unix LF)")

        if suffix == ".patch":
            # Strip diff metadata check from SPDX rule cleanly, still scan content for leaks
            text = raw.decode("utf-8", errors="replace")
        else:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue

        if suffix in SPDX_REQUIRED_EXTENSIONS or name in SPDX_REQUIRED_NAMES:
            head = "\n".join(text.splitlines()[:6])
            if "SPDX-License-Identifier:" not in head:
                errors.append(f"{rel}: missing SPDX-License-Identifier header in top 6 lines")

        if RE_PRIVATE_KEY.search(text):
            errors.append(f"{rel}: contains PEM private key block")

        if RE_GH_TOKEN.search(text):
            errors.append(f"{rel}: contains plaintext GitHub token pattern")

        for m in RE_WIN_USER_PATH.finditer(text):
            user = m.group(1)
            if user.lower() not in ALLOWED_PLACEHOLDER_USERS and not user.startswith("<"):
                errors.append(f"{rel}: contains non-placeholder Windows user path 'Users/{user}'")

        for m in RE_LINUX_HOME_PATH.finditer(text):
            user = m.group(1)
            if user.lower() not in ALLOWED_PLACEHOLDER_USERS and not user.startswith("<"):
                errors.append(f"{rel}: contains non-placeholder Linux home path '/home/{user}'")

        for m in RE_PRIVATE_IP.finditer(text):
            ip = m.group(0)
            # Ignore RFC-like software version tuples if preceded by OS/v or inside chip/register hex
            start = max(0, m.start() - 12)
            ctx = text[start : m.end()]
            if not re.search(r"OS\d+\.\d+|version\s+" + re.escape(ip), ctx, re.IGNORECASE):
                errors.append(f"{rel}: contains private LAN / CGNAT IP '{ip}' (use RFC 5737 test IPs in docs)")

    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    args = ap.parse_args(argv)
    errors = scan_repository(args.root)
    if errors:
        print("PRIVACY / HYGIENE SCAN FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    files_n = len(_iter_repo_files(args.root))
    print(f"PASS: privacy, SPDX, LF, and no-blob checks clean across {files_n} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
