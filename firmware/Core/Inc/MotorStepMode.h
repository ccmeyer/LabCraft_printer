#pragma once
#include <stdint.h>

// Both carrier generations use the same logical coordinate scale.
namespace MotorStepMode {
constexpr uint8_t mres = 3;
constexpr bool doubleEdge = true;
constexpr bool multistepFilter = false;
constexpr uint32_t chopBits = (uint32_t(mres) << 24) | (1u << 28) | (uint32_t(doubleEdge) << 29);
}
