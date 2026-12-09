#pragma once
#include "Socket6Config.h"

namespace Socket6 {
struct UartFailure {
    const char *reason = nullptr;
    unsigned op = 0, position = 0, syncHigh = 0, syncLow = 0;
    uint32_t lateCycles = 0;
};
// One dedicated MCU pin and one address-zero carrier. A released PE1 may
// read LOW. Only an outgoing datagram gives the MCU ownership of the wire.
template<class Line> class Uart {
    Line &line;
    const uint32_t quarter, bit;
    UartFailure current;

    bool fail(const char *reason) {
        if (!firstFailure.reason) {
            firstFailure = current;
            firstFailure.reason = reason;
        }
        return false;
    }
    bool timed(uint32_t at, const char *reason) {
        if (line.waitUntil(at)) return true;
        const int32_t late = int32_t(line.now() - at);
        current.lateCycles = late > 0 ? uint32_t(late) : 0u;
        return fail(reason);
    }

    bool send(const uint8_t *bytes, unsigned size) {
        // A previous, interrupted read may still have a reply pending:
        // maximum SENDDELAY (120 bits), eight bytes, then four bits of hold.
        if (!line.pause(256 * bit)) return fail("quiet");
        line.startHigh();
        if (!timed(line.now() + quarter, "idle_time") || !line.level() ||
            !line.pause(80 * bit) || !line.level()) {
            line.release();
            return fail("idle_high");
        }
        uint32_t edge = line.now();
        for (unsigned i = 0; i < size; ++i) {
            const unsigned frame = 0x200u | (unsigned(bytes[i]) << 1);
            const unsigned bits = i + 1 == size ? 8 : 10;
            for (unsigned b = 0; b < bits; ++b) {
                current.position = 10 * i + b;
                line.drive((frame >> b) & 1);
                edge += bit;
                if (!timed(edge, "tx_time")) { line.release(); return false; }
            }
        }
        // Finish data bit 7 and the stop, then switch to input before an
        // interrupt can delay handoff into the reply. Recheck the entry time.
        const auto saved = line.lockTail();
        current.position = size * 10 - 2;
        bool ok = timed(edge, "tail_time");
        if (ok) {
            line.drive((bytes[size - 1] & 0x80u) != 0);
            ok = timed(edge + bit, "tail_time");
        }
        if (ok) {
            line.drive(true);
            ++current.position;
            ok = timed(edge + 2 * bit, "tail_time");
        }
        line.release();
        line.unlockTail(saved);
        return ok;
    }

    bool sync(uint32_t &sample) {
        // Search for the actual 8N1 sync character in four sampling phases.
        // Idle LOW after release is indistinguishable from a long start bit.
        uint16_t window[4]{};
        for (unsigned i = 0; i < 4 * (120 + 12); ++i) {
            sample += quarter;
            if (!timed(sample, "sync_time")) return false;
            auto &phase = window[i % 4];
            const bool high = line.level();
            if (high) ++current.syncHigh; else ++current.syncLow;
            phase = uint16_t(((phase << 1) | unsigned(high)) & 0x3ff);
            if (i >= 36 && phase == 0x141) { // start, LSB-first 0x05, stop
                sample += 2 * quarter;
                return timed(sample, "sync_time") && (line.level() || fail("sync_stop"));
            }
        }
        return fail("no_sync");
    }

    bool receive(uint32_t &sample, uint8_t &value) {
        // The previous stop was sampled near its center. Accept a bounded
        // inter-byte gap, then take all data samples relative to this start.
        for (unsigned i = 0; i < 4 * 12; ++i) {
            sample += quarter;
            if (!timed(sample, "rx_time")) return false;
            if (!line.level()) {
                sample += 2 * quarter;
                if (!timed(sample, "rx_time") || line.level()) return fail("rx_start");
                value = 0;
                for (unsigned b = 0; b < 8; ++b) {
                    sample += bit;
                    if (!timed(sample, "rx_time")) return false;
                    if (line.level()) value |= uint8_t(1u << b);
                }
                sample += bit;
                return timed(sample, "rx_time") && (line.level() || fail("rx_stop"));
            }
        }
        return fail("no_byte");
    }
public:
    UartFailure firstFailure;
    Uart(Line &io, uint32_t quarterBit) : line(io), quarter(quarterBit), bit(4 * quarterBit) {}

    bool read(uint8_t reg, uint32_t &value) {
        uint8_t request[4], reply[8] = {5};
        current = UartFailure{};
        current.op = reg;
        readFrame(reg, request);
        if (!send(request, sizeof(request))) return false;
        uint32_t sample = line.now();
        current.position = 0;
        if (!sync(sample)) return false;
        for (unsigned i = 1; i < sizeof(reply); ++i) {
            current.position = i;
            if (!receive(sample, reply[i])) return false;
        }
        // Four more bit times of peer output follow its final stop bit.
        if (!line.pause(5 * bit)) return fail("drain");
        if (decode(reply, reg, value)) return true;
        return fail(reply[1] != 0xff || reply[2] != reg ? "header" : "crc");
    }
    bool writeConfig(uint32_t value) {
        uint8_t bytes[8];
        current = UartFailure{};
        current.op = 0x80;
        configFrame(value, bytes);
        return send(bytes, sizeof(bytes));
    }
};
}
