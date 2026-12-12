#pragma once

#include "StepperLimitPolicy.h"

#include <cstdint>

// Match Machine.home_motors() for all diagnostic HOME_Z and HOME_XY seeks.
// Pressure regulators have their own homing settings.
namespace GantryTestHome {
constexpr uint32_t fastHz = 10000u;
constexpr uint32_t slowHz = 1000u;
constexpr uint32_t backoffSteps = 1000u;
constexpr int32_t position = StepperLimitPolicy::finalHomeBackoffSteps(backoffSteps);

// 2016 and 2105 stage the released axis separately to preserve their original
// 200-unit switch crossing. Never extend the crossing from a different start.
constexpr int32_t crossingStart = 100;
constexpr int32_t crossingEnd = -100;
constexpr int32_t crossingWindow = crossingStart - crossingEnd;
static_assert(position > crossingStart, "Expected room for the approach to the switch");

inline bool readyForApproach(int32_t current, bool asserted) {
    return current == position && !asserted;
}

inline bool readyForCrossing(int32_t current, bool asserted) {
    return current == crossingStart && !asserted;
}
}  // namespace GantryTestHome
