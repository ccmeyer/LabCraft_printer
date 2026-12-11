#pragma once
#include "Driver1YPolicy.h"
#include <algorithm>

namespace DualX {
constexpr unsigned right = 1u, left = 2u;
inline unsigned sources(uint32_t levels, uint32_t pending) {
    return ((levels | pending) >> 2) & (right | left);
}
inline const char *sourceName(unsigned mask) {
    return mask == right ? "X-right PE2 DIAG" : mask == left ? "X-left PE3 DIAG" : "both X DIAG";
}

// Nominal 160 active X edges/mm from the 384-well X pitch. Geometry is
// provisionally 6 mm. Never widen the MCU cutoff when learning the reference.
struct ContactReference {
    static constexpr uint32_t estimate = 960, tolerance = 32;
    static constexpr uint32_t minimum = 2*tolerance, maximum = estimate + 160, hardCap = maximum + 128;
    uint32_t value = 0, count = 0, threshold = 0, samples[3]{};
    bool observe(uint32_t offset, uint32_t setting) {
        if (value || count >= 3 || offset < minimum || offset > maximum) return false;
        if (setting != threshold) { count = 0; threshold = setting; }
        for (unsigned i = 0; i < count; ++i)
            if (offset > samples[i] + 2*tolerance || samples[i] > offset + 2*tolerance) return false;
        samples[count++] = offset;
        if (count == 3) {
            const auto a = samples[0], b = samples[1], c = samples[2];
            const auto low = std::min(a, std::min(b, c));
            const auto high = std::max(a, std::max(b, c));
            const auto median = a + b + c - low - high;
            if (median - low > tolerance || high - median > tolerance) return false;
            value = median;
        }
        return true;
    }
};
struct Identity {
    uint32_t before[2]{}, afterRight[2]{}, afterLeft[2]{};
};

// The configure operation has six acknowledged writes. Observe the other node
// at each boundary to detect aliased lines, and accept the 8-bit IFCNT wrap.
template<class Right, class Left> const char *configurePair(Right &r, Left &l, Identity &witness,
                                               uint8_t rightThreshold, uint8_t leftThreshold, bool stallEnabled = true) {
    auto counts = [&](uint32_t (&out)[2]) {
        return r.read(2, out[0]) && l.read(2, out[1]) && out[0] <= 255 && out[1] <= 255;
    };
    uint32_t rp, lp;
    if (!r.read(6, rp) || !l.read(6, lp) || !Socket6::validPins(rp, 0) ||
        !Socket6::validPins(lp, 1) || !counts(witness.before)) return "X identity or address";
    if (Driver1Y::configure(r, 0, rightThreshold, stallEnabled) || !counts(witness.afterRight) ||
        witness.afterRight[0] != uint8_t(witness.before[0] + 6) ||
        witness.afterRight[1] != witness.before[1]) return "X-right configuration or isolation";
    if (Driver1Y::configure(l, 1, leftThreshold, stallEnabled) || !counts(witness.afterLeft) ||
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
