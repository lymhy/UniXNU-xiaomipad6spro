// SPDX-License-Identifier: BSD-2-Clause-Patent
// Ref-counted RPMh multimedia domain votes and VRM regulator helper over apps RSC DRV-2 TCS 2.
#include "ShengMmVotes.h"
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <kern/locks.h>
#include <string.h>
#include "RpmhDrv2Lock.h"
extern "C" {
#include "QcomRpmh.h"
}

namespace {

constexpr uint64_t kRscBase = 0x17a20000ULL, kRscSize = 0x10000ULL;
constexpr uint64_t kCmdDbBase = 0x81c60000ULL;
constexpr size_t kCmdDbSize = 0x20000u;
constexpr uint32_t kRscTcs = 0xd00u;
constexpr unsigned kOwnedTcs = 2u;

IOLock *volatile gMmLock = nullptr;
IOMemoryMap *gRscMap = nullptr;
volatile uint8_t *gRscVa = nullptr;
QcomRscLayout gLayout = {};
QcomRpmhResource gMmcx = {}, gMxc = {}, gMm1 = {};
uint32_t gFoundMask = 0;
bool gRscReady = false;

ShengMmVoteState gState = {
    {{0, 0, false}, {0, 0, false}},
    SHENG_MM_LEVEL_LOW_SVS, // Display floor: never drop mmcx below LOW_SVS underneath live DPU/MDSS
    {0, 0, false},
    false,
};

IOLock *getLock() {
    IOLock *cur = __atomic_load_n(&gMmLock, __ATOMIC_ACQUIRE);
    if (cur) return cur;
    IOLock *fresh = IOLockAlloc();
    if (!fresh) return nullptr;
    IOLock *expected = nullptr;
    if (!__atomic_compare_exchange_n(&gMmLock, &expected, fresh, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        IOLockFree(fresh);
        return expected;
    }
    return fresh;
}

uint32_t rd32(uint64_t at) {
    return *reinterpret_cast<volatile uint32_t *>(gRscVa + at);
}

void wr32(uint64_t at, uint32_t val) {
    *reinterpret_cast<volatile uint32_t *>(gRscVa + at) = val;
    __asm__ volatile("dsb sy" ::: "memory");
}

bool mapRscLocked() {
    if (gRscReady && gRscVa) return true;
    IODeviceMemory *mem = IODeviceMemory::withRange(kRscBase, kRscSize);
    if (!mem) return false;
    IOMemoryMap *m = mem->map(kIOMapAnywhere | kIOMapInhibitCache);
    mem->release();
    if (!m) return false;
    gRscMap = m;
    gRscVa = reinterpret_cast<volatile uint8_t *>(m->getVirtualAddress());
    gLayout = qcom_rsc_layout(rd32(0));
    gRscReady = true;
    return true;
}

bool lookupCmdDbLocked(const char *const *names, QcomRpmhResource *out, unsigned count, uint32_t *foundMaskOut) {
    uint8_t *db = static_cast<uint8_t *>(IOMallocData(kCmdDbSize));
    IODeviceMemory *mem = IODeviceMemory::withRange(kCmdDbBase, kCmdDbSize);
    IOMemoryMap *dbMap = mem ? mem->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (mem) mem->release();
    bool allOk = (db != nullptr && dbMap != nullptr);
    uint32_t mask = 0;
    if (allOk) {
        const volatile uint8_t *src = reinterpret_cast<const volatile uint8_t *>(dbMap->getVirtualAddress());
        for (size_t i = 0; i < kCmdDbSize; i += 4) {
            const uint32_t w = *reinterpret_cast<const volatile uint32_t *>(src + i);
            memcpy(db + i, &w, 4);
        }
        for (unsigned i = 0; i < count; ++i) {
            if (qcom_cmd_db_find(db, kCmdDbSize, names[i], &out[i]) == QcomRpmhOk) {
                mask |= (1u << i);
            } else {
                allOk = false;
            }
        }
    }
    if (dbMap) dbMap->release();
    if (db) IOFreeData(db, kCmdDbSize);
    if (foundMaskOut) *foundMaskOut = mask;
    return allOk;
}

bool ensureMmResourcesLocked() {
    if (!mapRscLocked()) return false;
    if (gFoundMask == 7u) return true;
    static const char *const kNames[3] = {"mmcx.lvl", "mxc.lvl", "MM1"};
    QcomRpmhResource res[3] = {};
    uint32_t mask = 0;
    (void)lookupCmdDbLocked(kNames, res, 3, &mask);
    gMmcx = res[0];
    gMxc = res[1];
    gMm1 = res[2];
    gFoundMask = mask;
    return mask == 7u;
}

bool sendRpmhBatch(const uint32_t *addrs, const uint32_t *vals, unsigned count) {
    if (!gRscReady || !count || count > 4) return false;
    RpmhDrv2Lock drvGuard;
    if (!drvGuard.ready()) return false;
    QcomRpmhWrite writes[18] = {};
    const unsigned n = qcom_rpmh_active_request(&gLayout, kOwnedTcs, addrs, vals, count, writes, 18);
    if (!n) return false;
    for (unsigned i = 0; i < n; ++i) wr32(kRscTcs + writes[i].offset, writes[i].value);
    const uint32_t irqBit = 1u << kOwnedTcs;
    bool done = false;
    for (unsigned ms = 0; ms < 25; ++ms) {
        if (ms > 0) IOSleep(1);
        else IOSleep(2);
        if (rd32(kRscTcs + gLayout.irq_status) & irqBit) {
            done = true;
            break;
        }
        // Fallback completion check on last command CMD_STATUS bit 16
        bool allDone = true;
        for (unsigned c = 0; c < count; ++c) {
            const uint32_t off = kRscTcs + gLayout.tcs_stride * kOwnedTcs + gLayout.cmd_stride * c + gLayout.cmd_data + 4u;
            if ((rd32(off) & (1u << 16)) == 0) {
                allDone = false;
                break;
            }
        }
        if (allDone) {
            done = true;
            break;
        }
    }
    const unsigned m = qcom_rpmh_finish(&gLayout, kOwnedTcs, writes, 18);
    for (unsigned i = 0; i < m; ++i) wr32(kRscTcs + writes[i].offset, writes[i].value);
    return done;
}

bool applyStateLocked(ShengMmVoteState *nextState) {
    const ShengMmVoteReq target = sheng_mm_votes_compute(nextState);
    bool sendMxc = false, sendMmcx = false, sendMm1 = false;
    if (!sheng_mm_votes_plan_delta(nextState, target, &sendMxc, &sendMmcx, &sendMm1)) {
        gState = *nextState;
        return true;
    }

    uint32_t mxcIdx = 0, mmcxIdx = 0;
    if (sendMxc && qcom_rpmh_level_index(&gMxc, target.mxc_level, &mxcIdx) != QcomRpmhOk) return false;
    if (sendMmcx && qcom_rpmh_level_index(&gMmcx, target.mmcx_level, &mmcxIdx) != QcomRpmhOk) return false;

    uint32_t addrs[4] = {};
    uint32_t vals[4] = {};
    unsigned cnt = 0;
    if (sendMxc) {
        addrs[cnt] = gMxc.address;
        vals[cnt] = mxcIdx;
        ++cnt;
    }
    if (sendMmcx) {
        addrs[cnt] = gMmcx.address;
        vals[cnt] = mmcxIdx;
        ++cnt;
    }
    if (sendMm1) {
        addrs[cnt] = gMm1.address;
        vals[cnt] = (1u << 30) | (1u << 29) | (target.mm1 ? 1u : 0u);
        ++cnt;
    }

    if (cnt > 0 && !sendRpmhBatch(addrs, vals, cnt)) return false;

    nextState->applied = target;
    nextState->initialized = true;
    gState = *nextState;
    return true;
}

}  // namespace

extern "C" bool sheng_mm_votes_acquire(unsigned client, uint32_t mmcx_level, uint32_t mxc_level, bool mm1, uint32_t *found_mask_out) {
    if (client >= SHENG_MM_CLIENT_COUNT) return false;
    IOLock *lock = getLock();
    if (!lock) return false;
    IOLockLock(lock);
    const bool ready = ensureMmResourcesLocked();
    if (found_mask_out) *found_mask_out = gFoundMask;
    bool ok = false;
    if (ready) {
        ShengMmVoteState next = gState;
        if (mmcx_level > next.clients[client].mmcx_level) next.clients[client].mmcx_level = mmcx_level;
        if (mxc_level > next.clients[client].mxc_level) next.clients[client].mxc_level = mxc_level;
        next.clients[client].mm1 = next.clients[client].mm1 || mm1;
        ok = applyStateLocked(&next);
    }
    IOLockUnlock(lock);
    return ok;
}

extern "C" bool sheng_mm_votes_release(unsigned client) {
    if (client >= SHENG_MM_CLIENT_COUNT) return false;
    IOLock *lock = getLock();
    if (!lock) return false;
    IOLockLock(lock);
    bool ok = false;
    if (gRscReady && gFoundMask == 7u) {
        ShengMmVoteState next = gState;
        next.clients[client] = {0, 0, false};
        ok = applyStateLocked(&next);
    }
    IOLockUnlock(lock);
    return ok;
}

extern "C" uint32_t sheng_mm_votes_active_mask(void) {
    IOLock *lock = getLock();
    if (!lock) return 0;
    IOLockLock(lock);
    uint32_t mask = 0;
    for (unsigned i = 0; i < SHENG_MM_CLIENT_COUNT; ++i) {
        if (gState.clients[i].mmcx_level || gState.clients[i].mxc_level || gState.clients[i].mm1) mask |= (1u << i);
    }
    IOLockUnlock(lock);
    return mask;
}

extern "C" bool sheng_rpmh_vrm_vote(const char *cmd_db_name, uint16_t mv, bool enable, bool hpm) {
    if (!cmd_db_name || !*cmd_db_name) return false;
    IOLock *lock = getLock();
    if (!lock) return false;
    IOLockLock(lock);
    bool ok = mapRscLocked();
    QcomRpmhResource res = {};
    if (ok) ok = lookupCmdDbLocked(&cmd_db_name, &res, 1, nullptr);
    if (ok && res.address) {
        uint32_t addrs[3] = {};
        uint32_t vals[3] = {};
        unsigned cnt = 0;
        if (enable) {
            if (hpm) {
                addrs[cnt] = res.address + 8u;
                vals[cnt] = 7u;
                ++cnt;
            }
            if (mv > 0) {
                addrs[cnt] = res.address;
                vals[cnt] = mv;
                ++cnt;
            }
            addrs[cnt] = res.address + 4u;
            vals[cnt] = 1u;
            ++cnt;
        } else {
            addrs[0] = res.address + 4u;
            vals[0] = 0u;
            cnt = 1u;
        }
        ok = sendRpmhBatch(addrs, vals, cnt);
    } else {
        ok = false;
    }
    IOLockUnlock(lock);
    return ok;
}
