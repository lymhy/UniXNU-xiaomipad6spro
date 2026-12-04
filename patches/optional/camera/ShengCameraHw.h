// SPDX-License-Identifier: BSD-2-Clause-Patent
// Verified SM8550 (sheng / Xiaomi Pad 6S Pro) Stage-1 camera hardware facts and write allowlist.
// Every constant is verified against live DT (/sys/firmware/devicetree/base/soc@0) and Linux v6.12
// (gcc-sm8550.c, camcc-sm8550.c, pinctrl-sm8550.c). Nothing here touches MMIO.
#ifndef SHENG_CAMERA_HW_H
#define SHENG_CAMERA_HW_H

#include <stdbool.h>
#include <stdint.h>

namespace shengcamera {

// ----------------------------------------------------------------------------- Blocks
constexpr uint64_t kGcc = 0x00100000ULL;
constexpr uint64_t kCamCc = 0x0ade0000ULL, kCamCcBytes = 0x20000ULL;
constexpr uint64_t kTlmm = 0x0f100000ULL;
constexpr uint64_t kCci0 = 0x0ac15000ULL, kCci1 = 0x0ac16000ULL, kCciBytes = 0x1000ULL;
constexpr uint64_t kAppsSmmu = 0x15000000ULL, kAppsSmmuBytes = 0x100000ULL;

// Camera SMMU stream ID range (read-only survey; MDSS 0x1c00 is never touched)
constexpr uint16_t kCamSmmuSidMin = 0x800u, kCamSmmuSidMax = 0x83fu;

// ----------------------------------------------------------------------------- GCC (gcc-sm8550.c)
constexpr uint32_t kGccCamBcr = 0x26000u;
constexpr uint32_t kGccCamAhb = 0x26004u;
constexpr uint32_t kGccQmipCamNrtAhb = 0x26008u;
constexpr uint32_t kGccQmipCamRtAhb = 0x2600cu;
constexpr uint32_t kGccCamHfAxi = 0x26010u;
constexpr uint32_t kGccCamSfAxi = 0x2601cu;
constexpr uint32_t kGccCamXo = 0x26028u;

constexpr uint32_t kCbcrEnable = 1u << 0;
constexpr uint32_t kCbcrHwCtl = 1u << 1;
constexpr uint32_t kCbcrClkOff = 1u << 31;

// ----------------------------------------------------------------------------- CAMCC (camcc-sm8550.c)
constexpr uint32_t kCcFastAhbRcg = 0x10018u;
constexpr uint32_t kCcSlowAhbRcg = 0x10148u;
constexpr uint32_t kCcCci0Rcg = 0x13900u, kCcCci0Clk = 0x13a2cu;
constexpr uint32_t kCcCci1Rcg = 0x13a30u, kCcCci1Clk = 0x13b5cu;
constexpr uint32_t kCcCpasAhb = 0x13c90u, kCcCpasFastAhb = 0x13c9cu;
constexpr uint32_t kCcCamnocAxi = 0x13f0cu, kCcCamnocDcdXo = 0x13f18u;
constexpr uint32_t kCcTitanTopGdsc = 0x14058u;
constexpr uint32_t kCcCoreAhb = 0x1406cu;
constexpr uint32_t kCcGdscClk = 0x1419cu;
constexpr uint32_t kCcSleepRcg = 0x141a0u, kCcSleepClk = 0x142ccu;
constexpr uint32_t kCcDrvBcr = 0x142d0u, kCcDrvXo = 0x142d4u, kCcDrvAhb = 0x142d8u;
constexpr uint32_t kCcMclk2Rcg = 0x15260u, kCcMclk2Clk = 0x1538cu; // Rear S5KJN1
constexpr uint32_t kCcMclk4Rcg = 0x154c0u, kCcMclk4Clk = 0x155ecu; // Front OV32D40

// GDSC bits (POLL_CFG_GDSCR | RETAIN_FF_ENABLE)
constexpr uint32_t kGdscPwrOn = 1u << 31;
constexpr uint32_t kGdscRetainFf = 1u << 11;
constexpr uint32_t kGdscSwOverride = 1u << 2;
constexpr uint32_t kGdscHwControl = 1u << 1;
constexpr uint32_t kGdscCollapse = 1u << 0;
constexpr uint32_t kGdscWaitMask = 0xfffu << 12;
constexpr uint32_t kGdscWaitValues = (2u << 20) | (8u << 16) | (2u << 12);
constexpr uint32_t kGdscCfg = 4u;
constexpr uint32_t kGdscCfgUpDone = 1u << 16;
constexpr uint32_t kGdscCfgDownDone = 1u << 15;
constexpr unsigned kGdscPollUs = 2000u;

// RCG bits (CMD +0, CFG +4, M +8, N +0xc, D +0x10; source 0 = BI_TCXO 19.2 MHz)
constexpr uint32_t kRcgCmd = 0u, kRcgCfg = 4u, kRcgM = 8u, kRcgN = 0xcu, kRcgD = 0x10u;
constexpr uint32_t kRcgRootOff = 1u << 31, kRcgRootEn = 1u << 1, kRcgUpdate = 1u << 0;
constexpr uint32_t kRcgCfgMask = 0x371fu;
constexpr unsigned kRcgPollUs = 500u, kBranchPollUs = 500u;

// ----------------------------------------------------------------------------- TLMM (pinctrl-sm8550.c)
constexpr uint32_t kTlmmStride = 0x1000u;
constexpr uint32_t kTlmmPullMask = 3u;
constexpr uint32_t kTlmmFuncShift = 2u, kTlmmFuncMask = 0xfu << 2u;
constexpr uint32_t kTlmmDrvShift = 6u, kTlmmDrvMask = 7u << 6u;
constexpr uint32_t kTlmmOe = 1u << 9u;
constexpr uint32_t kTlmmEgpioPresent = 1u << 11u;
constexpr uint32_t kTlmmEgpioEnable = 1u << 12u;
constexpr uint32_t kTlmmIn = 1u << 0u, kTlmmOut = 1u << 1u;

constexpr uint64_t tlmmCfgPa(unsigned gpio) { return kTlmm + uint64_t(gpio) * kTlmmStride; }
constexpr uint64_t tlmmIoPa(unsigned gpio) { return tlmmCfgPa(gpio) + 4u; }

inline uint32_t sheng_tlmm_cfg_from_found(uint32_t found, unsigned func, unsigned drive_ma, unsigned pull, bool oe) {
    const uint32_t drv = drive_ma >= 2 ? ((drive_ma / 2u - 1u) & 7u) : 0u;
    uint32_t cfg = found & ~(kTlmmPullMask | kTlmmFuncMask | kTlmmDrvMask | kTlmmOe | kTlmmEgpioEnable);
    cfg |= ((func & 0xfu) << kTlmmFuncShift) | (drv << kTlmmDrvShift) | (pull & kTlmmPullMask);
    if (oe) cfg |= kTlmmOe;
    if (found & kTlmmEgpioPresent) cfg |= kTlmmEgpioEnable;
    return cfg;
}

enum PinIdx : unsigned {
    kPinRearMclk = 0,
    kPinRearSda,
    kPinRearScl,
    kPinRearReset,
    kPinFrontMclk,
    kPinFrontSda,
    kPinFrontScl,
    kPinFrontReset,
    kPinCount
};

struct CameraPin {
    unsigned gpio;
    uint8_t func;
    uint8_t drive_ma;
    uint8_t pull;
};

constexpr CameraPin kCameraPins[kPinCount] = {
    {102, 1, 2, 0}, // rear mclk2
    {112, 1, 2, 3}, // cci0_m1 sda
    {113, 1, 2, 3}, // cci0_m1 scl
    {118, 0, 2, 0}, // rear reset (active low)
    {104, 1, 2, 0}, // front mclk4
    {208, 1, 2, 3}, // cci1_m1 aon_cci sda
    {209, 1, 2, 3}, // cci1_m1 aon_cci scl
    {120, 0, 2, 0}, // front reset (active low)
};

// ----------------------------------------------------------------------------- Sensors & Rails
struct SensorRail {
    const char *cmd_db;
    uint16_t mv;
};

struct SensorSpec {
    uint64_t cci_pa;
    uint8_t cci_master;
    uint8_t i2c_addr;
    uint16_t id_reg;
    uint16_t id_expected;
    uint32_t mclk_rcg;
    uint32_t mclk_clk;
    uint32_t cci_rcg;
    uint32_t cci_clk;
    uint8_t pin_mclk;
    uint8_t pin_sda;
    uint8_t pin_scl;
    uint8_t pin_reset;
    uint8_t id_tries;
    uint8_t retry_ms;
    uint8_t reset_wait_ms;
    SensorRail rails[3];
};

constexpr SensorSpec kRearSpec = {
    kCci0, 1u, 0x10u, 0x0000u, 0x38e1u,
    kCcMclk2Rcg, kCcMclk2Clk, kCcCci0Rcg, kCcCci0Clk,
    kPinRearMclk, kPinRearSda, kPinRearScl, kPinRearReset,
    3u, 10u, 15u,
    {{"ldob4", 1800u}, {"ldom2", 1080u}, {"ldom4", 2800u}}
};

constexpr SensorSpec kFrontSpec = {
    kCci1, 1u, 0x10u, 0x300au, 0x5632u,
    kCcMclk4Rcg, kCcMclk4Clk, kCcCci1Rcg, kCcCci1Clk,
    kPinFrontMclk, kPinFrontSda, kPinFrontScl, kPinFrontReset,
    5u, 12u, 25u,
    {{"ldom5", 1800u}, {"ldom1", 1200u}, {"ldom3", 2800u}}
};

// ----------------------------------------------------------------------------- Stage-1 Write Allowlist
inline bool inRcgRange(uint64_t off, uint32_t base) {
    return off >= base && off <= base + 0x10u && ((off - base) & 3u) == 0u;
}

inline bool sheng_camera_writable(uint64_t pa) {
    if ((pa & 3u) != 0u) return false;

    // GCC: only camera AHB and camera XO branches
    if (pa == kGcc + kGccCamAhb || pa == kGcc + kGccCamXo) return true;

    // CAMCC: TITAN_TOP GDSC, critical branches, top/CPAS AHB, CCI0/1, MCLK2/4
    if (pa >= kCamCc && pa < kCamCc + kCamCcBytes) {
        const uint64_t off = pa - kCamCc;
        if (off == kCcTitanTopGdsc || off == kCcTitanTopGdsc + kGdscCfg) return true;
        if (off == kCcGdscClk || off == kCcSleepClk || off == kCcDrvXo || off == kCcDrvAhb) return true;
        if (off == kCcCoreAhb || off == kCcCpasAhb || off == kCcCpasFastAhb) return true;
        if (off == kCcCci0Clk || off == kCcCci1Clk || off == kCcMclk2Clk || off == kCcMclk4Clk) return true;
        if (inRcgRange(off, kCcFastAhbRcg) || inRcgRange(off, kCcSlowAhbRcg) ||
            inRcgRange(off, kCcCci0Rcg) || inRcgRange(off, kCcCci1Rcg) ||
            inRcgRange(off, kCcMclk2Rcg) || inRcgRange(off, kCcMclk4Rcg)) {
            return true;
        }
        return false;
    }

    // CCI0 / CCI1 register blocks
    if (pa >= kCci0 && pa < kCci0 + kCciBytes) return true;
    if (pa >= kCci1 && pa < kCci1 + kCciBytes) return true;

    // TLMM: only the 8 verified camera pins (cfg and io)
    for (unsigned i = 0; i < kPinCount; ++i) {
        const uint64_t cfg = tlmmCfgPa(kCameraPins[i].gpio);
        if (pa == cfg || pa == cfg + 4u) return true;
    }

    return false;
}

}  // namespace shengcamera

#endif
