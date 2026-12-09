#pragma once
#include "Socket6Config.h"

namespace Socket6 {
// One dedicated MCU pin and one address-zero carrier. A released PE1 may
// read LOW. Only an outgoing datagram gives the MCU ownership of the wire.
template<class Line> class Uart {
    Line &line;
    const uint32_t quarter, bit;

    bool send(const uint8_t *bytes, unsigned size) {
        // A previous, interrupted read may still have a reply pending:
        // maximum SENDDELAY (120 bits), eight bytes, then four bits of hold.
        if (!line.pause(256 * bit)) return false;
        line.startHigh();
        if (!line.waitUntil(line.now() + quarter) || !line.level() ||
            !line.pause(80 * bit) || !line.level()) {
            line.release();
            return false;
        }
        uint32_t edge = line.now();
        for (unsigned i = 0; i < size; ++i) {
            const unsigned frame = 0x200u | (unsigned(bytes[i]) << 1);
            const unsigned bits = i + 1 == size ? 8 : 10;
            for (unsigned b = 0; b < bits; ++b) {
                line.drive((frame >> b) & 1);
                edge += bit;
                if (!line.waitUntil(edge)) { line.release(); return false; }
            }
        }
        // Finish data bit 7 and the stop, then switch to input before an
        // interrupt can delay handoff into the reply. Recheck the entry time.
        const auto saved = line.lockTail();
        bool ok = line.waitUntil(edge);
        if (ok) {
            line.drive((bytes[size - 1] & 0x80u) != 0);
            ok = line.waitUntil(edge + bit);
        }
        if (ok) {
            line.drive(true);
            ok = line.waitUntil(edge + 2 * bit);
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
            if (!line.waitUntil(sample)) return false;
            auto &phase = window[i % 4];
            phase = uint16_t(((phase << 1) | unsigned(line.level())) & 0x3ff);
            if (i >= 36 && phase == 0x141) { // start, LSB-first 0x05, stop
                sample += 2 * quarter;
                return line.waitUntil(sample) && line.level();
            }
        }
        return false;
    }

    bool receive(uint32_t &sample, uint8_t &value) {
        // The previous stop was sampled near its center. Accept a bounded
        // inter-byte gap, then take all data samples relative to this start.
        for (unsigned i = 0; i < 4 * 12; ++i) {
            sample += quarter;
            if (!line.waitUntil(sample)) return false;
            if (!line.level()) {
                sample += 2 * quarter;
                if (!line.waitUntil(sample) || line.level()) return false;
                value = 0;
                for (unsigned b = 0; b < 8; ++b) {
                    sample += bit;
                    if (!line.waitUntil(sample)) return false;
                    if (line.level()) value |= uint8_t(1u << b);
                }
                sample += bit;
                return line.waitUntil(sample) && line.level();
            }
        }
        return false;
    }
public:
    Uart(Line &io, uint32_t quarterBit) : line(io), quarter(quarterBit), bit(4 * quarterBit) {}

    bool read(uint8_t reg, uint32_t &value) {
        uint8_t request[4], reply[8] = {5};
        readFrame(reg, request);
        if (!send(request, sizeof(request))) return false;
        uint32_t sample = line.now();
        if (!sync(sample)) return false;
        for (unsigned i = 1; i < sizeof(reply); ++i)
            if (!receive(sample, reply[i])) return false;
        // Four more bit times of peer output follow its final stop bit.
        return line.pause(5 * bit) && decode(reply, reg, value);
    }
    bool writeConfig(uint32_t value) {
        uint8_t bytes[8];
        configFrame(value, bytes);
        return send(bytes, sizeof(bytes));
    }
};
}
