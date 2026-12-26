#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Zero-macOS / Zero-Xcode Linux cross-toolchain bootstrapper (glibc x86_64 or aarch64).
set -euo pipefail

WORKDIR="${WORKDIR:-$HOME/unixnu-sheng-build}"
UNIXNU_CORE="${UNIXNU_CORE:-$WORKDIR/src/UniXNU}"
UNIXNU_TOOLCHAIN="${UNIXNU_TOOLCHAIN:-/opt/unixnu-linux}"
USER_LLVM_BIN="${USER_LLVM_BIN:-/usr/lib/llvm-22/bin}"
JOBS="${JOBS:-$(nproc)}"

mkdir -p "$WORKDIR"/{bin,tools,sdk,inputs,out}

if [ ! -f "$UNIXNU_CORE/scripts/linux/setup-toolchain.py" ]; then
  echo "ERROR: UniXNU checkout not found at $UNIXNU_CORE (run './sheng-build fetch' first)." >&2
  exit 1
fi

echo "==> [1/4] Building UniXNU XNU Clang + cctools-port (1030.6.3-ld64-956.6) + mig + iig + lzfse..."
if [ "$(id -u)" -eq 0 ]; then
  python3 "$UNIXNU_CORE/scripts/linux/setup-toolchain.py" "$UNIXNU_TOOLCHAIN" -j "$JOBS"
else
  sudo python3 "$UNIXNU_CORE/scripts/linux/setup-toolchain.py" "$UNIXNU_TOOLCHAIN" -j "$JOBS"
fi
python3 "$UNIXNU_CORE/scripts/linux/setup-toolchain.py" --check "$UNIXNU_TOOLCHAIN"

echo "==> [2/4] Verifying ld64-956.6 (rejecting ld64-609)..."
if ! "$UNIXNU_TOOLCHAIN/CommandLineTools/usr/bin/ld" -v 2>&1 | grep -q "ld64-956.6"; then
  echo "FATAL: Expected ld64-956.6 (cctools-port 1030.6.3-ld64-956.6); do not use master/ld64-609!" >&2
  exit 1
fi

echo "==> [3/4] Installing TianoCompress (if missing)..."
if [ ! -x "$WORKDIR/bin/TianoCompress" ] && ! command -v TianoCompress >/dev/null 2>&1; then
  # edk2 main dropped the TianoCompress BaseTools target; pin to a tag that still builds it.
  git clone --depth 1 --branch edk2-stable202411 https://github.com/tianocore/edk2.git "$WORKDIR/tools/edk2-tiano"
  # Build ONLY TianoCompress: the full BaseTools C build also compiles
  # BrotliCompress, whose brotli submodule is absent from a shallow clone.
  make -C "$WORKDIR/tools/edk2-tiano/BaseTools/Source/C" -j "$JOBS" Common TianoCompress
  cp -L "$WORKDIR/tools/edk2-tiano/BaseTools/Source/C/bin/TianoCompress" "$WORKDIR/bin/TianoCompress"
fi

# Ubuntu's lld package does not install the ld64.lld multi-call name.
if ! command -v ld64.lld >/dev/null 2>&1; then
  LLD_BIN="$(command -v ld.lld || command -v lld)"
  sudo ln -sf "$(readlink -f "$LLD_BIN")" /usr/local/bin/ld64.lld
fi

echo "==> [4/4] Generating userspace lld-24 darwin-cc/darwin-cxx wrappers..."
LLD24_BIN="$(command -v ld64.lld-24 || command -v ld64.lld || true)"
if [ -z "$LLD24_BIN" ]; then
  echo "WARN: ld64.lld-24 / ld64.lld not found yet; install lld-24 before building GPU/audio bundles." >&2
else
  cat > "$WORKDIR/bin/ld64.lld" <<EOF
#!/usr/bin/env bash
exec "$LLD24_BIN" "\$@"
EOF
  cat > "$WORKDIR/bin/darwin-cc" <<EOF
#!/usr/bin/env bash
SDK="\${MACOS_SDK:-$WORKDIR/sdk/MacOSX.sdk}"
CLANG="$USER_LLVM_BIN/clang"
is_link=1
for arg in "\$@"; do
  case "\$arg" in -c|-S|-E|-fsyntax-only|-M|-MM|--version|-dumpmachine|-dumpversion|-print-*) is_link=0; break ;; esac
done
if [ "\$is_link" -eq 1 ]; then
  exec "\$CLANG" -target arm64e-apple-macos27.0 -isysroot "\$SDK" -B"$WORKDIR/bin" -fuse-ld=lld "\$@"
else
  exec "\$CLANG" -target arm64e-apple-macos27.0 -isysroot "\$SDK" "\$@"
fi
EOF
  cat > "$WORKDIR/bin/darwin-cxx" <<EOF
#!/usr/bin/env bash
SDK="\${MACOS_SDK:-$WORKDIR/sdk/MacOSX.sdk}"
CLANGXX="$USER_LLVM_BIN/clang++"
is_link=1
for arg in "\$@"; do
  case "\$arg" in -c|-S|-E|-fsyntax-only|-M|-MM|--version|-dumpmachine|-dumpversion|-print-*) is_link=0; break ;; esac
done
if [ "\$is_link" -eq 1 ]; then
  exec "\$CLANGXX" -target arm64e-apple-macos27.0 -nostdinc++ -isystem "\$SDK/usr/include/c++/v1" -isysroot "\$SDK" -B"$WORKDIR/bin" -fuse-ld=lld "\$@"
else
  exec "\$CLANGXX" -target arm64e-apple-macos27.0 -nostdinc++ -isystem "\$SDK/usr/include/c++/v1" -isysroot "\$SDK" "\$@"
fi
EOF
  chmod +x "$WORKDIR/bin/ld64.lld" "$WORKDIR/bin/darwin-cc" "$WORKDIR/bin/darwin-cxx"
fi

# The CLT clang shim defaults to /opt/unixnu-linux/llvm/bin/clang; our prefix
# is $UNIXNU_TOOLCHAIN, so publish the real clang for all subsequent steps.
if [ -n "${GITHUB_ENV:-}" ] && [ -x "$UNIXNU_TOOLCHAIN/llvm/bin/clang" ]; then
  echo "CROSS_CLANG=$UNIXNU_TOOLCHAIN/llvm/bin/clang" >> "$GITHUB_ENV"
fi

echo "PASS: Toolchain setup completed ($UNIXNU_TOOLCHAIN)."
