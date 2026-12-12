#pragma once
#include "DualXQualification.h"

namespace GantryUart {
// DIAG can be a pulse shorter than one timer period. Include pending EXTI
// bits even if a higher-priority step timer gets here first.
constexpr unsigned yDiag = 4, zDiag = 8;
inline unsigned sources(uint32_t portE, uint32_t portG, uint32_t pending) {
    return DualX::sources(portE, pending) |
        (((portG | pending) & (1u << 15)) ? yDiag : 0u) |
        (((portE | pending) & (1u << 1)) ? zDiag : 0u);
}
struct Thresholds { uint8_t x, y, z; };
constexpr Thresholds motion{24, 20, 16};
constexpr Thresholds proof{20, 20, 0};
// The long quiet and idle-high intervals are minima. Yield between checks,
// while retaining the existing timeout even if the cycle counter stalls.
template<class Clock, class Yield>
const char *waitMinimum(const Clock &clock, uint32_t cycles, Yield yield) {
    const uint32_t start = clock.now(), tick = clock.millis();
    for (;;) {
        if (const char *reason = clock.service()) return reason;
        if (clock.millis() - tick >= 25u) return "wait_timeout";
        if (clock.now() - start >= cycles) return nullptr;
        yield();
    }
}

struct Counts {
    uint32_t z, y, right, left;
};

template<class Bus>
bool matches(Bus &bus, uint8_t expected) {
    uint32_t count;
    return bus.read(2, count) && count == expected;
}

// The checkout programmed the common current, chopper and speed window.
// Refuse a power-cycle or a stray write. Change just the two sensitivities.
template<class Bus>
bool arm(Bus &z, Bus &y, Bus &right, Bus &left, const Counts &verified, bool rightSensitive) {
    using Reg = Socket6::WriteReg;
    return matches(z, verified.z) && matches(y, verified.y) &&
        matches(right, verified.right) && matches(left, verified.left) &&
        right.writeRegister(Reg::StallThreshold, rightSensitive ? 255 : 0) &&
        matches(right, verified.right + 1) && matches(left, verified.left) &&
        left.writeRegister(Reg::StallThreshold, rightSensitive ? 0 : 255) &&
        matches(left, verified.left + 1) && matches(right, verified.right + 1) &&
        matches(z, verified.z) && matches(y, verified.y);
}

// Each socket is a separate single-wire bus. Check all four BEFORE writing,
// including the former address-1 X carrier. Verify every peer's final count
// against the original baseline to detect a remaining PDN bridge.
template<class Bus>
const char *checkout(Bus &z, Bus &y, Bus &right, Bus &left, Counts &before,
                     Counts &after, DualX::Identity &pair, Thresholds thresholds = proof) {
    auto identify = [](Bus &bus, uint32_t &count) {
        uint32_t io;
        return bus.read(6, io) && Socket6::validPins(io, 0) &&
            bus.read(2, count) && count <= 255;
    };
    if (!identify(z, before.z) || !identify(y, before.y) ||
        !identify(right, before.right) || !identify(left, before.left))
        return "native address or identity";
    if (Driver1Y::configure(z, 0, thresholds.z, thresholds.z != 0)) return "native Z configuration";
    if (Driver1Y::configure(y, 0, thresholds.y)) return "native Y configuration";
    if (const char *failure = DualX::configurePair(right, left, pair, thresholds.x, thresholds.x, true, 0))
        return failure;
    if (!identify(z, after.z) || !identify(y, after.y) ||
        !identify(right, after.right) || !identify(left, after.left))
        return "native final readback";
    if (after.z != uint8_t(before.z + 6) || after.y != uint8_t(before.y + 6) ||
        after.right != uint8_t(before.right + 6) || after.left != uint8_t(before.left + 6))
        return "native driver isolation";
    return nullptr;
}
}
