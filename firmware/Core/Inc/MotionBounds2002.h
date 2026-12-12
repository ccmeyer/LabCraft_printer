#pragma once

#include "GantryTestHome.h"
#include <cstdint>

namespace MotionBounds2002 {
constexpr int32_t home = GantryTestHome::position;
constexpr int32_t outbound = 400;
struct Leg {
  int32_t xyTarget;
  bool rejectPost;
};
constexpr Leg headFreeLegs[] = {{outbound, false}, {home, true}, {home + 100, false}};
static_assert(home + 100 < outbound, "2002 follow-up must stay inside the out-and-back move");
}
