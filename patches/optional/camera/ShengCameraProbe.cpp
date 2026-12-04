// SPDX-License-Identifier: BSD-2-Clause-Patent
// Xiaomi Pad 6S Pro (sheng, SM8550) Stage-1 Camera Probe (boot arg: sheng-camera=0|1|2, default 0 OFF).
//   sheng-camera=0 : disabled (returns immediately before touching hardware/locks/threads)
//   sheng-camera=1 : L1 read-only survey (GCC, TLMM 8 camera pins, Apps SMMU 0x800..0x83f, and CAMCC only if already clocked)
//   sheng-camera=2 : L1 survey + L2 sensor power-up (VRM rails + CAMCC + MCLK + CCI/bitbang), Chip ID readback, strict reverse Undo
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <string.h>
#include "AppsSmmuLock.h"
#include "ShengMmVotes.h"
#include "ShengCameraHw.h"
#include "ShengCameraCci.h"

extern "C" bool sm8550_gcc_update32(volatile uint32_t *reg, uint32_t clear, uint32_t set) __attribute__((weak_import));

// Exported to BootLog.c [camera] row:
// [0] mode, [1] stage, [2] gcc_cam_ahb, [3] gcc_cam_xo, [4] titan_before, [5] titan_after,
// [6] smmu_cam_smrs, [7] cci0_hwver, [8] cci1_hwver,
// [9] rear_stage, [10] rear_err, [11] rear_id, [12] rear_irq,
// [13] front_stage, [14] front_err, [15] front_id, [16] front_irq,
// [17] mm_vote_mask, [18] refused_writes, [19] undo_warnings, [20..23] reserved
extern "C" {
volatile uint32_t native_camera_stats[24];
}

namespace {

using namespace shengcamera;

enum ErrCode : uint32_t {
    kErrOk = 0,
    kErrAlloc = 1,
    kErrMap = 2,
    kErrVotes = 3,
    kErrGcc = 4,
    kErrGdsc = 5,
    kErrBranch = 6,
    kErrRcg = 7,
    kErrAllowlist = 8,
    kErrRail = 9,
    kErrCciInit = 10,
    kErrIdRead = 11,
    kErrIdMismatch = 12,
};

struct Region {
    IOMemoryMap *map = nullptr;
    uintptr_t va = 0;
    uint64_t pa = 0;
    uint64_t size = 0;
};

struct PinSaved {
    bool saved = false;
    uint32_t cfg = 0;
    uint32_t io = 0;
};

struct ProbeState {
    uint32_t mode = 0;
    uint32_t which = 0;       // 0=both, 1=rear, 2=front
    uint32_t cciKhz = 100u;   // 100 or 400
    uint32_t frontBitbang = 0;

    Region gcc26, camcc, cci0, cci1;
    Region pins[kPinCount];

    bool mmVoted = false;
    bool gccAhbUndo = false, gccXoUndo = false;
    bool ccCritUndo[4] = {};
    bool titanUndo = false;
    uint32_t titanFound = 0;
    bool slowAhbRcgUndo = false, fastAhbRcgUndo = false;
    uint32_t slowAhbCfgFound = 0, fastAhbCfgFound = 0;
    bool coreAhbUndo = false, cpasAhbUndo = false, cpasFastAhbUndo = false;
};

ProbeState *gSt = nullptr;

bool mapRegion(Region &r, uint64_t pa, uint64_t size) {
    IODeviceMemory *mem = IODeviceMemory::withRange(pa, size);
    r.map = mem ? mem->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (mem) mem->release();
    r.va = r.map ? static_cast<uintptr_t>(r.map->getVirtualAddress()) : 0;
    r.pa = pa;
    r.size = size;
    return r.va != 0;
}

void unmapRegion(Region &r) {
    if (r.map) r.map->release();
    r = {};
}

uint32_t rdVa(uintptr_t base, uint32_t off) {
    return *reinterpret_cast<volatile uint32_t *>(base + off);
}

bool wrVaChecked(uintptr_t base, uint64_t basePa, uint32_t off, uint32_t val) {
    const uint64_t pa = basePa + off;
    if (!sheng_camera_writable(pa)) {
        __atomic_add_fetch(&native_camera_stats[18], 1u, __ATOMIC_RELAXED);
        return false;
    }
    *reinterpret_cast<volatile uint32_t *>(base + off) = val;
    __asm__ volatile("dsb sy" ::: "memory");
    return true;
}

bool branchIsOn(uint32_t v) {
    return (v & kCbcrEnable) != 0u && ((v & kCbcrClkOff) == 0u || (v & kCbcrHwCtl) != 0u);
}

bool pollVa(uintptr_t base, uint32_t off, uint32_t mask, uint32_t want, unsigned maxUs) {
    for (unsigned us = 0u;; us += 10u) {
        if ((rdVa(base, off) & mask) == want) return true;
        if (us >= maxUs) return false;
        IODelay(10);
    }
}

bool gccBranchOn(ProbeState &st, uint32_t regOff, bool &undo) {
    const uint32_t rel = regOff - 0x26000u;
    const uint32_t v = rdVa(st.gcc26.va, rel);
    if (branchIsOn(v)) {
        undo = false;
        return true;
    }
    const uint64_t pa = kGcc + regOff;
    if (!sheng_camera_writable(pa)) {
        __atomic_add_fetch(&native_camera_stats[18], 1u, __ATOMIC_RELAXED);
        return false;
    }
    if (sm8550_gcc_update32) {
        volatile uint32_t *ptr = reinterpret_cast<volatile uint32_t *>(st.gcc26.va + rel);
        if (!sm8550_gcc_update32(ptr, 0u, kCbcrEnable)) return false;
    } else {
        if (!wrVaChecked(st.gcc26.va, kGcc + 0x26000u, rel, v | kCbcrEnable)) return false;
    }
    undo = true;
    if (rdVa(st.gcc26.va, rel) & kCbcrHwCtl) return true;
    for (unsigned us = 0u; us < kBranchPollUs; us += 10u) {
        const uint32_t cur = rdVa(st.gcc26.va, rel);
        if (!(cur & kCbcrClkOff) || (cur & kCbcrHwCtl)) return true;
        IODelay(10);
    }
    return false;
}

void gccBranchOff(ProbeState &st, uint32_t regOff, bool &undo) {
    if (!undo) return;
    undo = false;
    const uint32_t rel = regOff - 0x26000u;
    if (!sheng_camera_writable(kGcc + regOff)) return;
    if (sm8550_gcc_update32) {
        volatile uint32_t *ptr = reinterpret_cast<volatile uint32_t *>(st.gcc26.va + rel);
        (void)sm8550_gcc_update32(ptr, kCbcrEnable, 0u);
    } else {
        (void)wrVaChecked(st.gcc26.va, kGcc + 0x26000u, rel, rdVa(st.gcc26.va, rel) & ~kCbcrEnable);
    }
}

bool ccBranchOn(ProbeState &st, uint32_t off, bool &undo, bool allowHwCtl = false) {
    const uint32_t v = rdVa(st.camcc.va, off);
    if ((v & kCbcrEnable) && (!(v & kCbcrClkOff) || (allowHwCtl && (v & kCbcrHwCtl)))) {
        undo = false;
        return true;
    }
    if (!wrVaChecked(st.camcc.va, kCamCc, off, v | kCbcrEnable)) return false;
    undo = true;
    for (unsigned us = 0u; us < kBranchPollUs; us += 10u) {
        const uint32_t cur = rdVa(st.camcc.va, off);
        if (!(cur & kCbcrClkOff) || (allowHwCtl && (cur & kCbcrHwCtl))) return true;
        IODelay(10);
    }
    return false;
}

void ccBranchOff(ProbeState &st, uint32_t off, bool &undo) {
    if (!undo) return;
    undo = false;
    const uint32_t v = rdVa(st.camcc.va, off);
    (void)wrVaChecked(st.camcc.va, kCamCc, off, v & ~kCbcrEnable);
    if (!pollVa(st.camcc.va, off, kCbcrClkOff, kCbcrClkOff, kBranchPollUs)) {
        __atomic_add_fetch(&native_camera_stats[19], 1u, __ATOMIC_RELAXED);
    }
}

bool rcgSet(ProbeState &st, uint32_t rcgOff, uint32_t cfg) {
    const uint32_t cmd = rdVa(st.camcc.va, rcgOff + kRcgCmd);
    if (!wrVaChecked(st.camcc.va, kCamCc, rcgOff + kRcgCmd, cmd | kRcgRootEn)) return false;
    bool ok = pollVa(st.camcc.va, rcgOff + kRcgCmd, kRcgRootOff, 0u, kRcgPollUs);
    if (ok) {
        const uint32_t old = rdVa(st.camcc.va, rcgOff + kRcgCfg);
        ok = wrVaChecked(st.camcc.va, kCamCc, rcgOff + kRcgCfg, (old & ~kRcgCfgMask) | (cfg & kRcgCfgMask));
        ok = ok && wrVaChecked(st.camcc.va, kCamCc, rcgOff + kRcgCmd, rdVa(st.camcc.va, rcgOff + kRcgCmd) | kRcgUpdate);
        ok = ok && pollVa(st.camcc.va, rcgOff + kRcgCmd, kRcgUpdate, 0u, kRcgPollUs);
    }
    (void)wrVaChecked(st.camcc.va, kCamCc, rcgOff + kRcgCmd, rdVa(st.camcc.va, rcgOff + kRcgCmd) & ~kRcgRootEn);
    return ok;
}

bool pinSave(ProbeState &st, unsigned idx, PinSaved &ps) {
    if (idx >= kPinCount || !st.pins[idx].va) return false;
    if (!ps.saved) {
        ps.cfg = rdVa(st.pins[idx].va, 0u);
        ps.io = rdVa(st.pins[idx].va, 4u);
        ps.saved = true;
    }
    return true;
}

bool pinSetOut(ProbeState &st, unsigned idx, PinSaved &ps, bool high) {
    if (!pinSave(st, idx, ps)) return false;
    const uint64_t cfgPa = tlmmCfgPa(kCameraPins[idx].gpio);
    const uint32_t cfg = sheng_tlmm_cfg_from_found(ps.cfg, 0u, kCameraPins[idx].drive_ma, 0u, true);
    return wrVaChecked(st.pins[idx].va, cfgPa, 4u, high ? kTlmmOut : 0u) &&
           wrVaChecked(st.pins[idx].va, cfgPa, 0u, cfg);
}

bool pinSetLevel(ProbeState &st, unsigned idx, bool high) {
    const uint64_t cfgPa = tlmmCfgPa(kCameraPins[idx].gpio);
    return wrVaChecked(st.pins[idx].va, cfgPa, 4u, high ? kTlmmOut : 0u);
}

bool pinSetFunc(ProbeState &st, unsigned idx, PinSaved &ps) {
    if (!pinSave(st, idx, ps)) return false;
    const uint64_t cfgPa = tlmmCfgPa(kCameraPins[idx].gpio);
    const CameraPin &p = kCameraPins[idx];
    const uint32_t cfg = sheng_tlmm_cfg_from_found(ps.cfg, p.func, p.drive_ma, p.pull, false);
    return wrVaChecked(st.pins[idx].va, cfgPa, 0u, cfg);
}

bool pinSetOpenDrain(ProbeState &st, unsigned idx, PinSaved &ps) {
    if (!pinSave(st, idx, ps)) return false;
    const uint64_t cfgPa = tlmmCfgPa(kCameraPins[idx].gpio);
    const uint32_t cfg = sheng_tlmm_cfg_from_found(ps.cfg, 0u, kCameraPins[idx].drive_ma, 3u, false);
    return wrVaChecked(st.pins[idx].va, cfgPa, 4u, 0u) &&
           wrVaChecked(st.pins[idx].va, cfgPa, 0u, cfg);
}

void pinRestore(ProbeState &st, unsigned idx, PinSaved &ps) {
    if (!ps.saved || !st.pins[idx].va) return;
    const uint64_t cfgPa = tlmmCfgPa(kCameraPins[idx].gpio);
    (void)wrVaChecked(st.pins[idx].va, cfgPa, 4u, ps.io & kTlmmOut);
    (void)wrVaChecked(st.pins[idx].va, cfgPa, 0u, ps.cfg);
    ps.saved = false;
}

void surveyL1(ProbeState &st) {
    native_camera_stats[2] = rdVa(st.gcc26.va, kGccCamAhb - 0x26000u);
    native_camera_stats[3] = rdVa(st.gcc26.va, kGccCamXo - 0x26000u);

    // Survey Apps SMMU (read-only) for camera stream IDs 0x800..0x83f
    Region smmu;
    if (mapRegion(smmu, kAppsSmmu, kAppsSmmuBytes)) {
        AppsSmmuLock smmuGuard;
        if (smmuGuard.ready()) {
            const uint32_t idr0 = rdVa(smmu.va, 0x20u);
            unsigned count = idr0 & 255u;
            if (count > 128u) count = 128u;
            uint32_t hits = 0u;
            for (unsigned i = 0; i < count; ++i) {
                const uint32_t smr = rdVa(smmu.va, 0x800u + 4u * i);
                if (!(smr & 0x80000000u)) continue;
                const uint16_t mask = uint16_t((smr >> 16) & 0x7fffu);
                const uint16_t id = uint16_t(smr & 0x7fffu);
                for (uint16_t sid = kCamSmmuSidMin; sid <= kCamSmmuSidMax; ++sid) {
                    if (((id ^ sid) & ~mask) == 0u) {
                        ++hits;
                        break;
                    }
                }
            }
            native_camera_stats[6] = hits;
        }
        unmapRegion(smmu);
    }

    // Only read CAMCC if GCC camera AHB is already clocked
    if (branchIsOn(native_camera_stats[2])) {
        native_camera_stats[4] = rdVa(st.camcc.va, kCcTitanTopGdsc);
    }
    native_camera_stats[1] = 1u;
}

bool camssUp(ProbeState &st, uint32_t &errOut) {
    if (!sheng_mm_votes_acquire(SHENG_MM_CLIENT_CAMERA, SHENG_MM_LEVEL_LOW_SVS, SHENG_MM_LEVEL_LOW_SVS, false, nullptr)) {
        errOut = kErrVotes;
        return false;
    }
    st.mmVoted = true;
    native_camera_stats[17] = sheng_mm_votes_active_mask();

    if (!gccBranchOn(st, kGccCamAhb, st.gccAhbUndo) || !gccBranchOn(st, kGccCamXo, st.gccXoUndo)) {
        errOut = kErrGcc;
        return false;
    }
    native_camera_stats[2] = rdVa(st.gcc26.va, kGccCamAhb - 0x26000u);
    native_camera_stats[3] = rdVa(st.gcc26.va, kGccCamXo - 0x26000u);

    static const uint32_t kCrit[4] = {kCcDrvAhb, kCcDrvXo, kCcGdscClk, kCcSleepClk};
    for (unsigned i = 0; i < 4u; ++i) {
        if (!ccBranchOn(st, kCrit[i], st.ccCritUndo[i])) {
            errOut = kErrBranch;
            return false;
        }
    }

    const uint32_t gdscBefore = rdVa(st.camcc.va, kCcTitanTopGdsc);
    st.titanFound = gdscBefore;
    native_camera_stats[4] = gdscBefore;
    if (!(gdscBefore & kGdscPwrOn) || (gdscBefore & kGdscCollapse)) {
        const uint32_t init = (gdscBefore & ~(kGdscHwControl | kGdscSwOverride | kGdscWaitMask)) | kGdscWaitValues;
        if (!wrVaChecked(st.camcc.va, kCamCc, kCcTitanTopGdsc, init) ||
            !wrVaChecked(st.camcc.va, kCamCc, kCcTitanTopGdsc, init & ~kGdscCollapse)) {
            errOut = kErrAllowlist;
            return false;
        }
        bool gdscUp = false;
        for (unsigned us = 0u; us < kGdscPollUs; us += 10u) {
            if ((rdVa(st.camcc.va, kCcTitanTopGdsc + kGdscCfg) & kGdscCfgUpDone) ||
                (rdVa(st.camcc.va, kCcTitanTopGdsc) & kGdscPwrOn)) {
                gdscUp = true;
                break;
            }
            IODelay(10);
        }
        if (!gdscUp) {
            errOut = kErrGdsc;
            return false;
        }
        st.titanUndo = true;
        IODelay(1);
        (void)wrVaChecked(st.camcc.va, kCamCc, kCcTitanTopGdsc, rdVa(st.camcc.va, kCcTitanTopGdsc) | kGdscRetainFf);
    }
    native_camera_stats[5] = rdVa(st.camcc.va, kCcTitanTopGdsc);

    const uint32_t slowCfg = rdVa(st.camcc.va, kCcSlowAhbRcg + kRcgCfg);
    if ((slowCfg & kRcgCfgMask) != 0u) {
        st.slowAhbCfgFound = slowCfg;
        st.slowAhbRcgUndo = true;
        if (!rcgSet(st, kCcSlowAhbRcg, 0u)) {
            errOut = kErrRcg;
            return false;
        }
    }
    const uint32_t fastCfg = rdVa(st.camcc.va, kCcFastAhbRcg + kRcgCfg);
    if ((fastCfg & kRcgCfgMask) != 0u) {
        st.fastAhbCfgFound = fastCfg;
        st.fastAhbRcgUndo = true;
        if (!rcgSet(st, kCcFastAhbRcg, 0u)) {
            errOut = kErrRcg;
            return false;
        }
    }
    if (!ccBranchOn(st, kCcCpasAhb, st.cpasAhbUndo, true) ||
        !ccBranchOn(st, kCcCpasFastAhb, st.cpasFastAhbUndo, true) ||
        !ccBranchOn(st, kCcCoreAhb, st.coreAhbUndo, true)) {
        errOut = kErrBranch;
        return false;
    }
    return true;
}

void camssDown(ProbeState &st) {
    ccBranchOff(st, kCcCoreAhb, st.coreAhbUndo);
    ccBranchOff(st, kCcCpasFastAhb, st.cpasFastAhbUndo);
    ccBranchOff(st, kCcCpasAhb, st.cpasAhbUndo);
    if (st.fastAhbRcgUndo) {
        st.fastAhbRcgUndo = false;
        (void)rcgSet(st, kCcFastAhbRcg, st.fastAhbCfgFound);
    }
    if (st.slowAhbRcgUndo) {
        st.slowAhbRcgUndo = false;
        (void)rcgSet(st, kCcSlowAhbRcg, st.slowAhbCfgFound);
    }
    if (st.titanUndo) {
        st.titanUndo = false;
        (void)wrVaChecked(st.camcc.va, kCamCc, kCcTitanTopGdsc, rdVa(st.camcc.va, kCcTitanTopGdsc) | kGdscCollapse);
        if (!pollVa(st.camcc.va, kCcTitanTopGdsc + kGdscCfg, kGdscCfgDownDone, kGdscCfgDownDone, kGdscPollUs)) {
            __atomic_add_fetch(&native_camera_stats[19], 1u, __ATOMIC_RELAXED);
        }
        if (st.titanFound & kGdscCollapse) {
            (void)wrVaChecked(st.camcc.va, kCamCc, kCcTitanTopGdsc, st.titanFound);
        }
    }
    static const uint32_t kCrit[4] = {kCcDrvAhb, kCcDrvXo, kCcGdscClk, kCcSleepClk};
    for (int i = 3; i >= 0; --i) ccBranchOff(st, kCrit[i], st.ccCritUndo[i]);
    gccBranchOff(st, kGccCamXo, st.gccXoUndo);
    gccBranchOff(st, kGccCamAhb, st.gccAhbUndo);
    if (st.mmVoted) {
        st.mmVoted = false;
        (void)sheng_mm_votes_release(SHENG_MM_CLIENT_CAMERA);
        native_camera_stats[17] = sheng_mm_votes_active_mask();
    }
}

struct CciCtx {
    ProbeState *st;
    uintptr_t va;
    uint64_t pa;
};

uint32_t cciRdCb(void *c, uint32_t off) {
    return rdVa(static_cast<CciCtx *>(c)->va, off);
}
bool cciWrCb(void *c, uint32_t off, uint32_t val) {
    CciCtx *x = static_cast<CciCtx *>(c);
    return wrVaChecked(x->va, x->pa, off, val);
}
void delayCb(void *, unsigned us) { IODelay(us); }

struct BitCtx {
    ProbeState *st;
    unsigned sdaIdx;
    unsigned sclIdx;
};

void bitLine(BitCtx *b, unsigned idx, bool release) {
    const uint64_t cfgPa = tlmmCfgPa(kCameraPins[idx].gpio);
    const uint32_t v = rdVa(b->st->pins[idx].va, 0u);
    (void)wrVaChecked(b->st->pins[idx].va, cfgPa, 0u, release ? (v & ~kTlmmOe) : (v | kTlmmOe));
}
void bitSda(void *c, bool rel) { bitLine(static_cast<BitCtx *>(c), static_cast<BitCtx *>(c)->sdaIdx, rel); }
void bitScl(void *c, bool rel) { bitLine(static_cast<BitCtx *>(c), static_cast<BitCtx *>(c)->sclIdx, rel); }
bool bitReadSda(void *c) {
    BitCtx *b = static_cast<BitCtx *>(c);
    return (rdVa(b->st->pins[b->sdaIdx].va, 4u) & kTlmmIn) != 0u;
}
bool bitReadScl(void *c) {
    BitCtx *b = static_cast<BitCtx *>(c);
    return (rdVa(b->st->pins[b->sclIdx].va, 4u) & kTlmmIn) != 0u;
}

void probeSensor(ProbeState &st, bool isRear) {
    const SensorSpec &sp = isRear ? kRearSpec : kFrontSpec;
    volatile uint32_t &stStage = native_camera_stats[isRear ? 9u : 13u];
    volatile uint32_t &stErr = native_camera_stats[isRear ? 10u : 14u];
    volatile uint32_t &stId = native_camera_stats[isRear ? 11u : 15u];
    volatile uint32_t &stIrq = native_camera_stats[isRear ? 12u : 16u];
    volatile uint32_t &stVer = native_camera_stats[isRear ? 7u : 8u];

    const bool useBitbang = (!isRear && st.frontBitbang != 0u);
    PinSaved pinReset, pinMclk, pinSda, pinScl;
    bool railUndo[3] = {};
    bool cciRcgUndo = false, cciClkUndo = false, cciActive = false;
    bool mclkRcgUndo = false, mclkClkUndo = false;
    uint32_t cciCfgFound = 0u, mclkCfgFound = 0u;

    CciCtx cctx{&st, isRear ? st.cci0.va : st.cci1.va, sp.cci_pa};
    CciMaster cci(CciIo{&cctx, cciRdCb, cciWrCb, delayCb}, sp.cci_master);
    BitCtx bctx{&st, sp.pin_sda, sp.pin_scl};
    ShengBitI2c bitI2c;

    uint16_t readId = 0u;
    bool idMatched = false;

    auto setFail = [&](uint32_t step, uint32_t err) {
        stStage = step;
        stErr = err;
    };

    // 1. Assert reset low before powering supplies
    if (!pinSetOut(st, sp.pin_reset, pinReset, false)) {
        setFail(1u, kErrAllowlist);
        goto down;
    }

    // 2. Bring up bus (CCI or software open-drain on gpio208/209)
    if (!useBitbang) {
        const uint32_t cfg = rdVa(st.camcc.va, sp.cci_rcg + kRcgCfg);
        if ((cfg & kRcgCfgMask) != 0u) {
            cciCfgFound = cfg;
            cciRcgUndo = true;
            if (!rcgSet(st, sp.cci_rcg, 0u)) {
                setFail(2u, kErrRcg);
                goto down;
            }
        }
        if (!ccBranchOn(st, sp.cci_clk, cciClkUndo)) {
            setFail(2u, kErrBranch);
            goto down;
        }
        if (!pinSetFunc(st, sp.pin_sda, pinSda) || !pinSetFunc(st, sp.pin_scl, pinScl)) {
            setFail(2u, kErrAllowlist);
            goto down;
        }
        if (cci.init(st.cciKhz) != CciResult::ok) {
            stVer = cci.version;
            stIrq = cci.lastStatus;
            setFail(2u, kErrCciInit);
            goto down;
        }
        cciActive = true;
        stVer = cci.version;
    } else {
        if (!pinSetOpenDrain(st, sp.pin_sda, pinSda) || !pinSetOpenDrain(st, sp.pin_scl, pinScl)) {
            setFail(2u, kErrAllowlist);
            goto down;
        }
        bitI2c.configure(BitLineIo{&bctx, bitSda, bitScl, bitReadSda, bitReadScl, delayCb}, 5u, 20000u);
    }
    stStage = 2u;

    // 3. Power up VRM rails (VDDIO -> DVDD -> AVDD)
    for (unsigned r = 0u; r < 3u; ++r) {
        if (!sheng_rpmh_vrm_vote(sp.rails[r].cmd_db, sp.rails[r].mv, true, true)) {
            setFail(3u, kErrRail);
            goto down;
        }
        railUndo[r] = true;
        IODelay(r == 1u && isRear ? 2000u : 500u);
    }
    if (!isRear) IOSleep(6);
    stStage = 3u;

    // 4. Enable MCLK (XO 19.2 MHz) + MCLK TLMM pin
    {
        const uint32_t cfg = rdVa(st.camcc.va, sp.mclk_rcg + kRcgCfg);
        if ((cfg & kRcgCfgMask) != 0u) {
            mclkCfgFound = cfg;
            mclkRcgUndo = true;
        }
        if (!rcgSet(st, sp.mclk_rcg, 0u)) {
            setFail(4u, kErrRcg);
            goto down;
        }
        if (!ccBranchOn(st, sp.mclk_clk, mclkClkUndo)) {
            setFail(4u, kErrBranch);
            goto down;
        }
        if (!pinSetFunc(st, sp.pin_mclk, pinMclk)) {
            setFail(4u, kErrAllowlist);
            goto down;
        }
        IOSleep(isRear ? 2u : 12u);
    }
    stStage = 4u;

    // 5. Release active-low reset and wait
    if (!pinSetLevel(st, sp.pin_reset, true)) {
        setFail(5u, kErrAllowlist);
        goto down;
    }
    IOSleep(sp.reset_wait_ms);
    stStage = 5u;

    // 6. Read Chip ID
    for (unsigned t = 0u; t < sp.id_tries; ++t) {
        if (t) IOSleep(sp.retry_ms);
        uint16_t val = 0u;
        bool ok = false;
        if (!useBitbang) {
            const CciResult rc = cci.readReg16(sp.i2c_addr, sp.id_reg, val);
            stIrq = cci.lastStatus;
            ok = (rc == CciResult::ok);
        } else {
            const BitI2cResult rc = bitI2c.readReg16(sp.i2c_addr, sp.id_reg, val);
            stIrq = uint32_t(rc);
            ok = (rc == BitI2cResult::ok);
        }
        if (!ok) continue;
        readId = val;
        stId = val;
        if (val == sp.id_expected) {
            idMatched = true;
            break;
        }
    }
    if (idMatched) {
        stStage = 6u;
        stErr = kErrOk;
    } else if (readId != 0u) {
        setFail(6u, kErrIdMismatch);
    } else {
        setFail(6u, kErrIdRead);
    }

down:
    // Strict reverse teardown (Undo)
    if (pinReset.saved) (void)pinSetLevel(st, sp.pin_reset, false);
    ccBranchOff(st, sp.mclk_clk, mclkClkUndo);
    if (mclkRcgUndo) (void)rcgSet(st, sp.mclk_rcg, mclkCfgFound);
    pinRestore(st, sp.pin_mclk, pinMclk);

    for (int r = 2; r >= 0; --r) {
        if (railUndo[r]) {
            if (!sheng_rpmh_vrm_vote(sp.rails[r].cmd_db, 0u, false, false)) {
                __atomic_add_fetch(&native_camera_stats[19], 1u, __ATOMIC_RELAXED);
            }
            if (r == 1 && isRear) IODelay(2000u);
        }
    }

    if (cciActive) cci.quiesce();
    ccBranchOff(st, sp.cci_clk, cciClkUndo);
    if (cciRcgUndo) (void)rcgSet(st, sp.cci_rcg, cciCfgFound);
    pinRestore(st, sp.pin_scl, pinScl);
    pinRestore(st, sp.pin_sda, pinSda);
    pinRestore(st, sp.pin_reset, pinReset);

    IOLog("cam: %s st=%u err=%u id=%04x irq=%x\n", isRear ? "rear" : "front",
          stStage, stErr, stId, stIrq);
}

void cleanupAll(ProbeState *st) {
    if (!st) return;
    for (unsigned i = 0u; i < kPinCount; ++i) unmapRegion(st->pins[i]);
    unmapRegion(st->cci1);
    unmapRegion(st->cci0);
    unmapRegion(st->camcc);
    unmapRegion(st->gcc26);
    IOFreeData(st, sizeof(ProbeState));
}

void cameraWorker(void *, wait_result_t) {
    IOSleep(4000);
    ProbeState *st = gSt;
    gSt = nullptr;
    if (!st) {
        native_camera_stats[1] = 100u + kErrAlloc;
        thread_terminate(current_thread());
        return;
    }

    bool mapped = mapRegion(st->gcc26, kGcc + 0x26000u, 0x1000u) &&
                  mapRegion(st->camcc, kCamCc, kCamCcBytes) &&
                  mapRegion(st->cci0, kCci0, kCciBytes) &&
                  mapRegion(st->cci1, kCci1, kCciBytes);
    for (unsigned i = 0u; mapped && i < kPinCount; ++i) {
        mapped = mapRegion(st->pins[i], tlmmCfgPa(kCameraPins[i].gpio), 0x1000u);
    }
    if (!mapped) {
        native_camera_stats[1] = 100u + kErrMap;
        cleanupAll(st);
        thread_terminate(current_thread());
        return;
    }

    surveyL1(*st);

    if (st->mode >= 2u) {
        uint32_t camssErr = 0u;
        if (camssUp(*st, camssErr)) {
            native_camera_stats[1] = 2u;
            if (st->which == 0u || st->which == 1u) probeSensor(*st, true);
            if (st->which == 0u || st->which == 2u) probeSensor(*st, false);
            native_camera_stats[1] = 3u;
        } else {
            native_camera_stats[1] = 200u + camssErr;
        }
        camssDown(*st);
    }

    IOLog("cam: done mode=%u st=%u rear=%u/%u/%04x front=%u/%u/%04x rej=%u\n",
          native_camera_stats[0], native_camera_stats[1],
          native_camera_stats[9], native_camera_stats[10], native_camera_stats[11],
          native_camera_stats[13], native_camera_stats[14], native_camera_stats[15],
          native_camera_stats[18]);

    cleanupAll(st);
    thread_terminate(current_thread());
}

}  // namespace

extern "C" void sheng_camera_probe(void) {
    uint32_t mode = 0u;
    if (!PE_parse_boot_argn("sheng-camera", &mode, sizeof(mode)) || mode == 0u) {
        return;
    }

    ProbeState *st = static_cast<ProbeState *>(IOMallocData(sizeof(ProbeState)));
    if (!st) {
        native_camera_stats[0] = mode;
        native_camera_stats[1] = 100u + kErrAlloc;
        return;
    }
    memset(st, 0, sizeof(ProbeState));
    st->mode = mode;
    st->cciKhz = 100u;
    (void)PE_parse_boot_argn("sheng-camera-which", &st->which, sizeof(st->which));
    (void)PE_parse_boot_argn("sheng-camera-cci-khz", &st->cciKhz, sizeof(st->cciKhz));
    (void)PE_parse_boot_argn("sheng-camera-front-bitbang", &st->frontBitbang, sizeof(st->frontBitbang));

    native_camera_stats[0] = mode;
    gSt = st;

    thread_t thread = nullptr;
    if (kernel_thread_start(cameraWorker, nullptr, &thread) == KERN_SUCCESS) {
        thread_deallocate(thread);
    } else {
        gSt = nullptr;
        IOFreeData(st, sizeof(ProbeState));
        native_camera_stats[1] = 100u + kErrAlloc;
    }
}
