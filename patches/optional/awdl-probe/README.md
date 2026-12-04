# Opt-In WCN7850 AWDL Frame TX Micro-Probe (`macos.awdl_probe = true`)

## Purpose

Prepares and tests raw IEEE 802.11 management/data frame injection paths in `ath12k` (`WCN7850`) toward native `awdl0` / AirDrop support (see [APPLE-CONTINUITY-TODO.md](../../../docs/APPLE-CONTINUITY-TODO.md)).

- **Zero steady-state overhead** when idle.
- Triggered only manually as root on macOS:

```bash
sudo sysctl -w machdep.sheng_awdl_probe=5
sleep 2
sysctl machdep.sheng_awdl_probe_result
```

## Modes

- `1`: `WMI_MGMT_TX_SEND_CMDID` unassociated Action frame (`mgmt_psf`)
- `2`: Multicast Data (`NATIVE_WIFI`)
- `3`: Multicast Data (`TO_FW+RAW`)
- `4`: Unicast Data (`TO_FW+RAW`)
- `5`: Sequential sweep (`1..4`) with WBM/FW/TQM counter deltas
