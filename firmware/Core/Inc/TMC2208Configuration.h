#pragma once

#include <cstdint>
#include "MotorStepMode.h"

namespace TMC2208Configuration {

static constexpr uint8_t kMres = MotorStepMode::mres;

struct Values {
  uint8_t mres = 2u;
  bool multistepFilter = false;
  bool doubleEdge = true;
  uint32_t gconf = 0u;
  uint32_t chopconf = 0u;
};

inline constexpr Values buildValues() {
  return Values{
      kMres,
      MotorStepMode::multistepFilter,
      MotorStepMode::doubleEdge,
      0x000000C1u,
      static_cast<uint32_t>(0x53u | MotorStepMode::chopBits),
  };
}

inline constexpr bool preservesMres2PhysicalRate(uint32_t rateHz) {
  return kMres == 3u && rateHz == 40000u;
}

inline constexpr bool preservesMres2PhysicalAcceleration(
    uint32_t accelerationStepsPerSec2) {
  return kMres == 3u && accelerationStepsPerSec2 == 140000u;
}

}  // namespace TMC2208Configuration
