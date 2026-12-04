// SPDX-License-Identifier: BSD-2-Clause-Patent
// Ref-counted RPMh multimedia domain votes (MMCX, MXC, MM1) shared between
// VideoProbe (QcomIris) and ShengCameraProbe on Xiaomi Pad 6S Pro (sheng, SM8550).
#ifndef SHENG_MM_VOTES_H
#define SHENG_MM_VOTES_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    SHENG_MM_CLIENT_VIDEO = 0,
    SHENG_MM_CLIENT_CAMERA = 1,
    SHENG_MM_CLIENT_COUNT = 2
};

enum {
    SHENG_MM_LEVEL_OFF = 0,
    SHENG_MM_LEVEL_LOW_SVS = 64,
    SHENG_MM_LEVEL_NOM = 256
};

struct ShengMmVoteReq {
    uint32_t mmcx_level;
    uint32_t mxc_level;
    bool mm1;
};

struct ShengMmVoteState {
    struct ShengMmVoteReq clients[SHENG_MM_CLIENT_COUNT];
    uint32_t display_floor_mmcx;
    struct ShengMmVoteReq applied;
    bool initialized;
};

static inline struct ShengMmVoteReq sheng_mm_votes_compute(const struct ShengMmVoteState *st) {
    struct ShengMmVoteReq out = {0, 0, false};
    if (!st) return out;
    out.mmcx_level = st->display_floor_mmcx;
    for (unsigned i = 0; i < SHENG_MM_CLIENT_COUNT; ++i) {
        if (st->clients[i].mmcx_level > out.mmcx_level) out.mmcx_level = st->clients[i].mmcx_level;
        if (st->clients[i].mxc_level > out.mxc_level) out.mxc_level = st->clients[i].mxc_level;
        if (st->clients[i].mm1) out.mm1 = true;
    }
    return out;
}

static inline bool sheng_mm_votes_plan_delta(const struct ShengMmVoteState *st,
                                             struct ShengMmVoteReq target,
                                             bool *send_mxc,
                                             bool *send_mmcx,
                                             bool *send_mm1) {
    if (!st || !send_mxc || !send_mmcx || !send_mm1) return false;
    if (!st->initialized) {
        *send_mxc = true;
        *send_mmcx = true;
        *send_mm1 = target.mm1;
        return true;
    }
    *send_mxc = (target.mxc_level != st->applied.mxc_level);
    *send_mmcx = (target.mmcx_level != st->applied.mmcx_level);
    *send_mm1 = (target.mm1 != st->applied.mm1);
    return *send_mxc || *send_mmcx || *send_mm1;
}

#ifndef SHENG_MM_VOTES_HOST_TEST
bool sheng_mm_votes_acquire(unsigned client, uint32_t mmcx_level, uint32_t mxc_level, bool mm1, uint32_t *found_mask_out);
bool sheng_mm_votes_release(unsigned client);
uint32_t sheng_mm_votes_active_mask(void);
bool sheng_rpmh_vrm_vote(const char *cmd_db_name, uint16_t mv, bool enable, bool hpm);
#endif

#ifdef __cplusplus
}
#endif

#endif
