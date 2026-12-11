#pragma once
#include "Socket6Config.h"

namespace Socket6 {
struct UartFailure {
    const char *reason = nullptr;
    const char *phase = "none";
    unsigned op = 0, position = 0, syncHigh = 0, syncLow = 0;
    uint32_t lateCycles = 0;
};

// Register traffic is allowed to progress only while the motion guard permits it.
template<class Clock> const char *uartPause(const Clock &clock, uint32_t cycles) {
    if (const char *stop = clock.service()) return stop;
    const uint32_t start = clock.now(), tick = clock.millis();
    while (clock.now() - start < cycles)
        if (clock.millis() - tick >= 25u) return "wait_timeout";
    return clock.millis() - tick < 25u ? nullptr : "wait_timeout";
}

// TIM11 emits one quarter-bit tick. Capture on that clock, then parse in the
// task. A delayed task cannot move a TX edge or an RX sample.
class ClockedFrame {
    const uint8_t *request;
    const unsigned releaseTick;
    const bool readReply;
    unsigned next = 0;
    // 120-bit turnaround, sync, seven bytes including allowed inter-byte
    // gaps, and the four-bit transmitter hold after the last stop.
    static constexpr unsigned sampleCount = 4 * (132 + 7 * 22 + 6);
    uint8_t captured[(sampleCount + 7) / 8]{};
public:
    ClockedFrame(const uint8_t *data, unsigned size, bool reading)
        : request(data), releaseTick(size * 40), readReply(reading) {}
    bool transmitting() const { return next <= releaseTick; }
    bool finishingSpeedEnable() const {
        return !readReply && request[2] == (uint8_t(WriteReg::CoolThreshold) | 0x80u) &&
               next == releaseTick - 4; // start of the final UART stop bit, after CRC
    }
    unsigned position() const { return transmitting() ? next / 4 : next - releaseTick - 1; }
    bool sample(unsigned i) const { return i < sampleCount && (captured[i / 8] & (1u << (i % 8))); }

    template<class Pin> bool tick(Pin &pin) {
        const unsigned index = next++;
        if (index < releaseTick) {
            if (index % 4 == 0) {
                const unsigned serialBit = index / 4;
                const unsigned framed = 0x200u | (unsigned(request[serialBit / 10]) << 1);
                pin.drive((framed >> (serialBit % 10)) & 1);
            }
        } else if (index == releaseTick) {
            pin.release();
            return !readReply;
        } else {
            const unsigned i = index - releaseTick - 1;
            if (pin.level()) captured[i / 8] |= uint8_t(1u << (i % 8));
            return i + 1 == sampleCount;
        }
        return false;
    }
};

template<class Line> class Uart {
    Line &line;
    const uint32_t quarter, bit;
    const uint8_t address;
    UartFailure current;
    bool fail(const char *reason) {
        if (!firstFailure.reason) {
            firstFailure = current;
            firstFailure.reason = reason;
        }
        return false;
    }
    const char *checkHigh(uint32_t cycles) {
        if (const char *stop = line.pause(cycles)) return stop;
        return line.level() ? nullptr : "line_low";
    }
    bool exchange(ClockedFrame &frame) {
        current.phase = "quiet";
        if (const char *stop = line.pause(256 * bit)) return fail(stop);
        line.startHigh();
        current.phase = "rise";
        const char *error = checkHigh(quarter);
        if (!error) {
            current.phase = "hold";
            error = checkHigh(80 * bit);
        }
        if (error) {
            line.release();
            return fail(error);
        }
        current.phase = "frame";
        error = line.clockFrame(frame, quarter, current.lateCycles);
        if (!error) return true;
        line.release();
        current.position = frame.position();
        return fail(error);
    }
    bool sync(const ClockedFrame &frame, unsigned &at) {
        uint16_t windows[4]{};
        for (; at < 4 * (120 + 12); ++at) {
            const bool high = frame.sample(at);
            if (high) ++current.syncHigh; else ++current.syncLow;
            auto &phase = windows[at % 4];
            phase = uint16_t(((phase << 1) | unsigned(high)) & 0x3ff);
            if (at >= 36 && phase == 0x141) { // start, LSB-first 0x05, stop
                at += 2;
                return frame.sample(at) || fail("sync_stop");
            }
        }
        return fail("no_sync");
    }
    bool receive(const ClockedFrame &frame, unsigned &at, uint8_t &value) {
        for (unsigned i = 0; i < 4 * 12; ++i) {
            if (!frame.sample(++at)) {
                at += 2;
                if (frame.sample(at)) return fail("rx_start");
                value = 0;
                for (unsigned b = 0; b < 8; ++b) {
                    at += 4;
                    if (frame.sample(at)) value |= uint8_t(1u << b);
                }
                at += 4;
                return frame.sample(at) || fail("rx_stop");
            }
        }
        return fail("no_byte");
    }
public:
    UartFailure firstFailure;
    Uart(Line &io, uint32_t quarterBit, uint8_t node = 0)
        : line(io), quarter(quarterBit), bit(4 * quarterBit), address(node) {}
    bool read(uint8_t reg, uint32_t &value) {
        current = UartFailure{};
        current.op = reg;
        uint8_t request[4], reply[8] = {5};
        readFrame(reg, request, address);
        ClockedFrame frame(request, sizeof(request), true);
        if (!exchange(frame)) return false;
        unsigned at = 0;
        if (!sync(frame, at)) return false;
        for (unsigned i = 1; i < sizeof(reply); ++i) {
            current.position = i;
            if (!receive(frame, at, reply[i])) return false;
        }
        if (decode(reply, reg, value)) return true;
        return fail(reply[1] != 0xff || reply[2] != reg ? "header" : "crc");
    }
    bool writeConfig(uint32_t value, bool chop = false) {
        return writeRegister(chop ? WriteReg::Chop : WriteReg::Config, value);
    }
    bool writeRegister(WriteReg reg, uint32_t value) {
        current = UartFailure{};
        current.op = uint8_t(reg) | 0x80;
        uint8_t bytes[8];
        registerFrame(reg, value, bytes, address);
        ClockedFrame frame(bytes, sizeof(bytes), false);
        return exchange(frame);
    }
};
}
