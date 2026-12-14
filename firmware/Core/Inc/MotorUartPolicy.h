#pragma once
#include <stdint.h>

namespace MotorUart {
// DIAG can be a pulse shorter than one timer period. Include pending EXTI
// bits even if a higher-priority step timer gets here first.
constexpr unsigned rightDiag = 1, leftDiag = 2, yDiag = 4, zDiag = 8;
inline unsigned sources(uint32_t portE, uint32_t portG, uint32_t pending) {
    return (((portE | pending) >> 2) & (rightDiag | leftDiag)) |
        (((portG | pending) & (1u << 15)) ? yDiag : 0u) |
        (((portE | pending) & (1u << 1)) ? zDiag : 0u);
}
struct Thresholds { uint8_t x, y, z; };
constexpr Thresholds motion{24, 20, 16};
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

}
