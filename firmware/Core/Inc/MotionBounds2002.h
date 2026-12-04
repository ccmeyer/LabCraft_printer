#pragma once

#include <cstdint>

namespace MotionBounds2002 {
constexpr int32_t home = 100;
constexpr int32_t outbound = 400;
struct Leg {
  int32_t xyTarget;
  bool rejectPost;
};
constexpr Leg headFreeLegs[] = {{outbound, false}, {home, true}, {200, false}};
}
