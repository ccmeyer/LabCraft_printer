#pragma once
#include "Driver1YPolicy.h"
#include "Driver1Measurement.h"


namespace DualX {
constexpr unsigned right = 1u, left = 2u;
inline unsigned sources(uint32_t levels, uint32_t pending) {
    return ((levels | pending) >> 2) & (right | left);
}
inline const char *sourceName(unsigned mask) {
    return mask == right ? "X-right PE2 DIAG" : mask == left ? "X-left PE3 DIAG" : "both X DIAG";
}

// LC-001 fixture admission requires independent optical-to-frame bounds.
struct ContactWindow {
    static constexpr uint32_t first = 928, last = 992, allowance = 320;
    static constexpr uint32_t protectionEnd = first + allowance;
    static constexpr uint32_t cutoff(bool fast) { return fast ? 2500u : 2000u; }
    static bool protectedStop(const Driver1Y::Measurement &m, uint32_t x) {
        return m.stopped && m.confirmed && m.reachedContact && x >= m.raw + last &&
               x <= m.raw + protectionEnd;
    }
};
struct Identity {
    uint32_t before[2]{}, afterRight[2]{}, afterLeft[2]{};
};

// The configure operation has six acknowledged writes. Observe the other node
// at each boundary to detect aliased lines, and accept the 8-bit IFCNT wrap.
template<class Right, class Left> const char *configurePair(Right &r, Left &l, Identity &witness,
                                               uint8_t rightThreshold, uint8_t leftThreshold, bool stallEnabled = true,
                                               uint8_t leftAddress = 1) {
    auto counts = [&](uint32_t (&out)[2]) {
        return r.read(2, out[0]) && l.read(2, out[1]) && out[0] <= 255 && out[1] <= 255;
    };
    uint32_t rp, lp;
    if (!r.read(6, rp) || !l.read(6, lp) || !Socket6::validPins(rp, 0) ||
        !Socket6::validPins(lp, leftAddress) || !counts(witness.before)) return "X identity or address";
    if (Driver1Y::configure(r, 0, rightThreshold, stallEnabled) || !counts(witness.afterRight) ||
        witness.afterRight[0] != uint8_t(witness.before[0] + 6) ||
        witness.afterRight[1] != witness.before[1]) return "X-right configuration or isolation";
    if (Driver1Y::configure(l, leftAddress, leftThreshold, stallEnabled) || !counts(witness.afterLeft) ||
        witness.afterLeft[0] != witness.afterRight[0] ||
        witness.afterLeft[1] != uint8_t(witness.before[1] + 6)) return "X-left configuration or isolation";
    return nullptr;
}

// The released 2208 writer already produced the complete eight-byte datagram.
// Absolute deadlines avoid accumulating one GPIO call's delay per bit.
template<class Pin> bool transmit2208(Pin &pin, const uint8_t (&bytes)[8], uint32_t bitCycles) {
    uint32_t deadline = pin.now();
    for (uint8_t byte : bytes) {
        unsigned frame = 0x200u | (unsigned(byte) << 1);
        for (unsigned slot = 0; slot < 10; ++slot) {
            const bool high = (frame >> slot) & 1u;
            pin.drive(high);
            deadline += bitCycles;
            if (!pin.waitUntil(deadline, bitCycles) || pin.level() != high) {
                pin.drive(true);
                return false;
            }
        }
    }
    return true;
}
}
