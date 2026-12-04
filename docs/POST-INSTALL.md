# Post-Install macOS 27.3 Usage & Maintenance

## 1. Silence Recurring `rapportd` Local Network Prompts

On macOS 27.3, `rapportd` / local network privacy checks can repeatedly prompt to allow local network access. Apply our non-destructive, reversible NetworkExtension FeatureFlags override inside macOS:

```bash
sudo bash tooling/macos/disable-local-network-prompt.sh --apply
# Then reboot macOS once.

# To check status or revert at any time:
bash tooling/macos/disable-local-network-prompt.sh --status
sudo bash tooling/macos/disable-local-network-prompt.sh --rollback
```

---

## 2. `Power off` Behavior with USB-C Cable Attached

When triggering `Power off` (either in the UEFI boot menu or macOS shutdown):
- **With USB-C cable unplugged (battery power)**: the tablet powers off completely and stays off.
- **With USB-C power / host cable plugged in**: Qualcomm PMIC VBUS detection automatically wakes/reboots the SoC after shutdown — this is standard Snapdragon PMIC hardware behavior across Android/Linux/macOS, not a firmware bug.

---

## 3. Switching Operating Systems

| Method | Action |
|---|---|
| **UEFI Menu (Recommended)** | Choose `macOS 27.3`, `Debian Linux`, `HyperOS`, `Fastboot`, `Restart`, or `Power off` using keyboard cover (`Up`/`Down`/`Enter`/`1-6`) or touchscreen / volume buttons. |
| **Hardware Vol-Up on Cold Boot** | Hold `Vol-Up` while powering on to skip the UEFI menu and cold-boot directly into `HyperOS`. |
| **Hardware Vol-Down on Cold Boot** | Hold `Vol-Down` while powering on to enter `Fastboot`. |

---

## 4. SSH Access & Optional Research Toggles

- If `enable_sshd = true` (default), add your SSH public key to `~/.ssh/authorized_keys` inside macOS and disable password login if desired.
- Avoid enabling `macos.platform_sleep = true` on daily drivers until suspend/DarkWake (`B1` in [`docs/TODO.md`](TODO.md)) is solved.
- Keep `macos.camera_mode = 0` unless explicitly testing [`patches/optional/camera/`](../patches/optional/camera/README.md).
