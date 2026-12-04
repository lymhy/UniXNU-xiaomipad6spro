# Opt-In SM8550 Camera Probe Scaffolding (`macos.camera_mode = 1|2`)

## Purpose

Foundational SM8550 camera power-domain (`MMCX`/`MXC`/`MM1` ref-counted RPMh voting shared with `QcomIris` via `ShengMmVotes`), CAMCC (`TITAN_TOP` GDSC, RCG, MCLK2/4), TLMM allowlist (`ShengCameraHw.h`), and CCI v2 / software bitbang I2C (`ShengCameraCci.h`) probe for rear (`S5KJN1` on CCI0) and front (`OV32D40` on CCI1) sensors.

- **`camera_mode = 0`** (default): disabled at boot; touches no camera MMIO.
- **`camera_mode = 1`**: read-only L1 hardware survey (GCC branches, TLMM pins, Apps SMMU `0x800..0x83f`).
- **`camera_mode = 2`**: L1 + L2 VRM rails + GDSC + CCI Chip-ID readback + strict reverse teardown (`camssDown`).

Full MIPI CSI-2 / CSIPHY / CSID / IFE DMA + `CMIOExtension` ISP milestones are tracked in [TODO.md](../../../docs/TODO.md).
