// SPDX-License-Identifier: BSD-2-Clause-Patent
// Parameterized Qualcomm CCI v2 master (CCI0/CCI1, master 0/1) and open-drain software I2C helper.
#ifndef SHENG_CAMERA_CCI_H
#define SHENG_CAMERA_CCI_H

#include <stdint.h>

namespace shengcamera {

// CCI v2 register map (qcom,msm8996-cci / qcom,sm8550-cci)
constexpr uint32_t kCciHwVersion = 0x000u;
constexpr uint32_t kCciResetCmd = 0x004u;
constexpr uint32_t kCciQueueStart = 0x008u;
constexpr uint32_t kCciHaltReq = 0x034u;
constexpr uint32_t kCciResetAll = 0x0f73f3f7u;
constexpr uint32_t kCciResetM0 = 0x000003f7u;
constexpr uint32_t kCciResetM1 = 0x0003f001u;

constexpr uint32_t cciSclCtl(unsigned m) { return 0x100u + 0x100u * m; }
constexpr uint32_t cciSdaCtl0(unsigned m) { return 0x104u + 0x100u * m; }
constexpr uint32_t cciSdaCtl1(unsigned m) { return 0x108u + 0x100u * m; }
constexpr uint32_t cciSdaCtl2(unsigned m) { return 0x10cu + 0x100u * m; }
constexpr uint32_t cciMiscCtl(unsigned m) { return 0x110u + 0x100u * m; }
constexpr uint32_t cciReadData(unsigned m) { return 0x118u + 0x100u * m; }
constexpr uint32_t cciReadLevel(unsigned m) { return 0x11cu + 0x100u * m; }
constexpr uint32_t cciExecCount(unsigned m, unsigned q) { return 0x300u + 0x200u * m + 0x100u * q; }
constexpr uint32_t cciCurCount(unsigned m, unsigned q) { return 0x304u + 0x200u * m + 0x100u * q; }
constexpr uint32_t cciLoad(unsigned m, unsigned q) { return 0x310u + 0x200u * m + 0x100u * q; }

constexpr uint32_t kCciIrqGlobalClear = 0xc00u;
constexpr uint32_t kCciIrqMask = 0xc04u;
constexpr uint32_t kCciIrqClear = 0xc08u;
constexpr uint32_t kCciIrqStatus = 0xc0cu;

constexpr uint32_t cciRdDone(unsigned m) { return 1u << (12u * m); }
constexpr uint32_t cciQReport(unsigned m, unsigned q) { return 1u << (12u * m + 4u + 4u * q); }
constexpr uint32_t cciHaltAck(unsigned m) { return 1u << (25u + m); }
constexpr uint32_t cciNack(unsigned m, unsigned q) { return 1u << (27u + 2u * m + q); }
constexpr uint32_t cciErrors(unsigned m) { return m ? 0x60ee6000u : 0x18000ee6u; }
constexpr uint32_t kCciRstDone = 1u << 24u;

constexpr uint32_t kCciSetParam = 1u, kCciReport = 8u, kCciWrite = 9u, kCciRead = 10u, kCciReportIrq = 1u << 8u;
constexpr unsigned kCciMaxWrite = 11u, kCciMaxRead = 12u, kCciTimeoutMs = 100u;

struct CciTiming {
    uint16_t thigh, tlow, tsuSto, tsuSta, thdDat, thdSta, tbuf;
    uint8_t stretch;
    uint16_t trdhld, tsp;
};

constexpr CciTiming kCciXo100k = {78, 114, 28, 28, 10, 77, 118, 0, 6, 1};
constexpr CciTiming kCciXo400k = {20, 28, 21, 21, 13, 18, 32, 0, 6, 3};

enum class CciResult : uint8_t {
    ok = 0,
    nack = 1,
    error = 2,
    timeout = 3,
    resetTimeout = 4,
    queueBusy = 5,
    tooLong = 6,
    notReady = 7,
    badRead = 8,
    allowlist = 9
};

struct CciIo {
    void *ctx = nullptr;
    uint32_t (*rd)(void *ctx, uint32_t off) = nullptr;
    bool (*wr)(void *ctx, uint32_t off, uint32_t value) = nullptr;
    void (*udelay)(void *ctx, unsigned us) = nullptr;
};

class CciMaster {
  public:
    CciMaster() = default;
    CciMaster(const CciIo &io, unsigned master) : io_(io), m_(master & 1u) {}

    uint32_t version = 0;
    uint32_t lastStatus = 0;
    uint32_t origIrqMask = 0;
    bool ready = false;

    CciResult init(unsigned khz) {
        if (!io_.rd || !io_.wr || !io_.udelay) return CciResult::notReady;
        version = io_.rd(io_.ctx, kCciHwVersion);
        origIrqMask = io_.rd(io_.ctx, kCciIrqMask);
        const uint32_t mask = cciRdDone(m_) | cciQReport(m_, 0) | cciQReport(m_, 1) | kCciRstDone | cciHaltAck(m_) | cciErrors(m_);
        if (!io_.wr(io_.ctx, kCciIrqMask, mask)) return CciResult::allowlist;
        clearIrq(0xffffffffu);
        if (!io_.wr(io_.ctx, kCciResetCmd, kCciResetAll)) return CciResult::allowlist;
        if (!waitBits(kCciRstDone)) return CciResult::resetTimeout;
        clearIrq(lastStatus);

        const CciTiming &t = (khz >= 400u) ? kCciXo400k : kCciXo100k;
        if (!io_.wr(io_.ctx, cciSclCtl(m_), (uint32_t(t.thigh) << 16) | t.tlow) ||
            !io_.wr(io_.ctx, cciSdaCtl0(m_), (uint32_t(t.tsuSto) << 16) | t.tsuSta) ||
            !io_.wr(io_.ctx, cciSdaCtl1(m_), (uint32_t(t.thdDat) << 16) | t.thdSta) ||
            !io_.wr(io_.ctx, cciSdaCtl2(m_), t.tbuf) ||
            !io_.wr(io_.ctx, cciMiscCtl(m_), (uint32_t(t.stretch) << 8) | (uint32_t(t.trdhld) << 4) | t.tsp)) {
            return CciResult::allowlist;
        }
        ready = true;
        return CciResult::ok;
    }

    CciResult write(uint8_t addr7, const uint8_t *bytes, unsigned count) {
        if (!ready) return CciResult::notReady;
        if (!count || count > kCciMaxWrite) return CciResult::tooLong;
        const unsigned q = 0u;
        if (io_.rd(io_.ctx, cciCurCount(m_, q))) return CciResult::queueBusy;
        if (!io_.wr(io_.ctx, cciLoad(m_, q), kCciSetParam | (uint32_t(addr7 & 0x7fu) << 4))) return CciResult::allowlist;
        uint8_t packed[12] = {uint8_t(kCciWrite | (count << 4))};
        for (unsigned i = 0; i < count; ++i) packed[1u + i] = bytes[i];
        for (unsigned i = 0; i < count + 1u; i += 4u) {
            const uint32_t w = uint32_t(packed[i]) | (uint32_t(packed[i + 1u]) << 8) |
                               (uint32_t(packed[i + 2u]) << 16) | (uint32_t(packed[i + 3u]) << 24);
            if (!io_.wr(io_.ctx, cciLoad(m_, q), w)) return CciResult::allowlist;
        }
        if (!io_.wr(io_.ctx, cciLoad(m_, q), kCciReport | kCciReportIrq)) return CciResult::allowlist;
        return runQueue(q, cciQReport(m_, q));
    }

    CciResult readReg16(uint8_t addr7, uint16_t reg16, uint16_t &valBeOut) {
        const uint8_t addrBytes[2] = {uint8_t(reg16 >> 8), uint8_t(reg16 & 0xffu)};
        CciResult r = write(addr7, addrBytes, 2u);
        if (r != CciResult::ok) return r;

        const unsigned q = 1u;
        if (io_.rd(io_.ctx, cciCurCount(m_, q))) return CciResult::queueBusy;
        if (!io_.wr(io_.ctx, cciLoad(m_, q), kCciSetParam | (uint32_t(addr7 & 0x7fu) << 4)) ||
            !io_.wr(io_.ctx, cciLoad(m_, q), kCciRead | (2u << 4))) {
            return CciResult::allowlist;
        }
        r = runQueue(q, cciRdDone(m_));
        if (r != CciResult::ok) return r;

        const unsigned words = io_.rd(io_.ctx, cciReadLevel(m_));
        if (words != 1u) {
            for (unsigned i = 0; i < words && i < 8u; ++i) (void)io_.rd(io_.ctx, cciReadData(m_));
            return CciResult::badRead;
        }
        const uint32_t w = io_.rd(io_.ctx, cciReadData(m_));
        // Byte 0 is echoed slave address; byte 1 is MSB, byte 2 is LSB.
        const uint8_t msb = uint8_t((w >> 8) & 0xffu);
        const uint8_t lsb = uint8_t((w >> 16) & 0xffu);
        valBeOut = uint16_t((uint16_t(msb) << 8) | lsb);
        return CciResult::ok;
    }

    void quiesce() {
        if (!io_.rd || !io_.wr) return;
        (void)io_.wr(io_.ctx, kCciIrqMask, origIrqMask);
        clearIrq(io_.rd(io_.ctx, kCciIrqStatus));
        ready = false;
    }

  private:
    void clearIrq(uint32_t bits) {
        (void)io_.wr(io_.ctx, kCciIrqClear, bits);
        (void)io_.wr(io_.ctx, kCciIrqGlobalClear, 1u);
    }

    bool waitBits(uint32_t bits) {
        for (unsigned waited = 0u;; waited += 10u) {
            lastStatus = io_.rd(io_.ctx, kCciIrqStatus);
            if (lastStatus & (bits | cciErrors(m_))) {
                return (lastStatus & bits) != 0u && (lastStatus & cciErrors(m_)) == 0u;
            }
            if (waited >= kCciTimeoutMs * 1000u) return false;
            io_.udelay(io_.ctx, 10u);
        }
    }

    CciResult runQueue(unsigned q, uint32_t doneBit) {
        if (!io_.wr(io_.ctx, cciExecCount(m_, q), io_.rd(io_.ctx, cciCurCount(m_, q))) ||
            !io_.wr(io_.ctx, kCciQueueStart, 1u << (2u * m_ + q))) {
            return CciResult::allowlist;
        }
        const bool done = waitBits(doneBit);
        const uint32_t status = lastStatus;
        clearIrq(status);
        if (done) return CciResult::ok;

        const CciResult why = (status & (cciNack(m_, 0) | cciNack(m_, 1))) ? CciResult::nack
                              : (status & cciErrors(m_))                   ? CciResult::error
                                                                           : CciResult::timeout;
        recover();
        lastStatus = status;
        return why;
    }

    void recover() {
        (void)io_.wr(io_.ctx, kCciHaltReq, 1u << m_);
        (void)waitBits(cciHaltAck(m_));
        clearIrq(lastStatus);
        (void)io_.wr(io_.ctx, kCciResetCmd, m_ ? kCciResetM1 : kCciResetM0);
        (void)waitBits(kCciRstDone);
        clearIrq(lastStatus);
    }

    CciIo io_ = {};
    unsigned m_ = 1u;
};

// Open-drain software I2C helper (used when sheng-camera-front-bitbang=1 on gpio208/209)
struct BitLineIo {
    void *ctx = nullptr;
    void (*sda)(void *ctx, bool release) = nullptr;
    void (*scl)(void *ctx, bool release) = nullptr;
    bool (*readSda)(void *ctx) = nullptr;
    bool (*readScl)(void *ctx) = nullptr;
    void (*delayUs)(void *ctx, unsigned us) = nullptr;
};

enum class BitI2cResult : uint8_t { ok = 0, nackAddr = 1, nackData = 2, busBusy = 3, stretchTimeout = 4 };

class ShengBitI2c {
  public:
    void configure(const BitLineIo &io, unsigned halfUs = 5u, unsigned stretchUs = 20000u) {
        io_ = io;
        half_ = halfUs;
        stretch_ = stretchUs;
    }

    BitI2cResult readReg16(uint8_t addr7, uint16_t reg16, uint16_t &valBeOut) {
        const uint8_t w[2] = {uint8_t(reg16 >> 8), uint8_t(reg16 & 0xffu)};
        uint8_t r[2] = {};
        if ((!io_.readSda(io_.ctx) || !io_.readScl(io_.ctx)) && !recover()) return BitI2cResult::busBusy;
        const BitI2cResult rc = transfer(addr7, w, 2u, r, 2u);
        stop();
        io_.delayUs(io_.ctx, 2u * half_ + 4u);
        if (rc == BitI2cResult::ok) valBeOut = uint16_t((uint16_t(r[0]) << 8) | r[1]);
        return rc;
    }

  private:
    bool recover() {
        io_.sda(io_.ctx, true);
        for (unsigned i = 0; i < 9u && !io_.readSda(io_.ctx); ++i) {
            io_.scl(io_.ctx, false);
            io_.delayUs(io_.ctx, half_);
            if (!sclHigh()) return false;
            io_.delayUs(io_.ctx, half_);
        }
        stop();
        return io_.readSda(io_.ctx) && io_.readScl(io_.ctx);
    }

    BitI2cResult transfer(uint8_t addr7, const uint8_t *w, unsigned wn, uint8_t *r, unsigned rn) {
        BitI2cResult e = BitI2cResult::ok;
        if (!start()) return BitI2cResult::busBusy;
        if (!writeByte(uint8_t(addr7 << 1), &e)) return e != BitI2cResult::ok ? e : BitI2cResult::nackAddr;
        for (unsigned i = 0; i < wn; ++i) {
            if (!writeByte(w[i], &e)) return e != BitI2cResult::ok ? e : BitI2cResult::nackData;
        }
        if (!start()) return BitI2cResult::busBusy;
        if (!writeByte(uint8_t((addr7 << 1) | 1u), &e)) return e != BitI2cResult::ok ? e : BitI2cResult::nackAddr;
        for (unsigned i = 0; i < rn; ++i) {
            if (!readByte(&r[i], i + 1u < rn, &e)) return e;
        }
        return BitI2cResult::ok;
    }

    bool sclHigh() {
        io_.scl(io_.ctx, true);
        for (unsigned waited = 0u; !io_.readScl(io_.ctx); waited += 5u) {
            if (waited >= stretch_) return false;
            io_.delayUs(io_.ctx, 5u);
        }
        return true;
    }

    bool start() {
        io_.sda(io_.ctx, true);
        io_.delayUs(io_.ctx, half_);
        if (!sclHigh()) return false;
        io_.delayUs(io_.ctx, half_);
        if (!io_.readSda(io_.ctx)) return false;
        io_.sda(io_.ctx, false);
        io_.delayUs(io_.ctx, half_);
        io_.scl(io_.ctx, false);
        io_.delayUs(io_.ctx, half_);
        return true;
    }

    void stop() {
        io_.sda(io_.ctx, false);
        io_.delayUs(io_.ctx, half_);
        (void)sclHigh();
        io_.delayUs(io_.ctx, half_);
        io_.sda(io_.ctx, true);
        io_.delayUs(io_.ctx, half_);
    }

    bool bit(bool release, BitI2cResult *e) {
        io_.sda(io_.ctx, release);
        io_.delayUs(io_.ctx, half_);
        if (!sclHigh()) {
            *e = BitI2cResult::stretchTimeout;
            return false;
        }
        io_.delayUs(io_.ctx, half_);
        const bool lvl = io_.readSda(io_.ctx);
        io_.scl(io_.ctx, false);
        return lvl;
    }

    bool writeByte(uint8_t byte, BitI2cResult *e) {
        for (int i = 7; i >= 0; --i) {
            (void)bit(((byte >> i) & 1u) != 0u, e);
            if (*e != BitI2cResult::ok) return false;
        }
        const bool nack = bit(true, e);
        return *e == BitI2cResult::ok && !nack;
    }

    bool readByte(uint8_t *byte, bool ack, BitI2cResult *e) {
        uint8_t v = 0;
        for (unsigned i = 0; i < 8u; ++i) {
            v = uint8_t((v << 1) | (bit(true, e) ? 1u : 0u));
            if (*e != BitI2cResult::ok) return false;
        }
        (void)bit(!ack, e);
        *byte = v;
        return *e == BitI2cResult::ok;
    }

    BitLineIo io_ = {};
    unsigned half_ = 5u, stretch_ = 20000u;
};

}  // namespace shengcamera

#endif
