#!/bin/bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Silence recurring `rapportd` Local Network permission prompts on macOS 27.3
# via NetworkExtension FeatureFlags override (non-destructive, reversible).
set -euo pipefail

PLIST="/Library/Preferences/FeatureFlags/Domain/NetworkExtension.plist"

usage() {
  cat <<'EOF'
Usage: disable-local-network-prompt.sh [--apply | --status | --rollback]

Options:
  --apply     Disable `macos_local_network` feature flag (requires sudo) and reboot prompt.
  --status    Show current NetworkExtension FeatureFlags override state.
  --rollback  Restore original NetworkExtension feature flag state (requires sudo).
EOF
}

case "${1:---status}" in
  --status)
    if [ -f "$PLIST" ]; then
      /usr/libexec/PlistBuddy -c "Print" "$PLIST" 2>/dev/null || cat "$PLIST"
    else
      echo "Not set ($PLIST does not exist)."
    fi
    ;;
  --apply)
    if [ "$(id -u)" -ne 0 ]; then
      echo "Run with sudo: sudo $0 --apply" >&2
      exit 1
    fi
    mkdir -p "$(dirname "$PLIST")"
    cat > "$PLIST" <<'XML'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>macos_local_network</key>
	<dict>
		<key>Enabled</key>
		<false/>
	</dict>
</dict>
</plist>
XML
    chown root:wheel "$PLIST"
    chmod 644 "$PLIST"
    echo "Applied $PLIST (macos_local_network = false). Reboot macOS to take effect."
    ;;
  --rollback)
    if [ "$(id -u)" -ne 0 ]; then
      echo "Run with sudo: sudo $0 --rollback" >&2
      exit 1
    fi
    rm -f "$PLIST"
    echo "Removed $PLIST. Reboot macOS to restore default Local Network prompt behavior."
    ;;
  -h|--help)
    usage
    ;;
  *)
    usage >&2
    exit 1
    ;;
esac
