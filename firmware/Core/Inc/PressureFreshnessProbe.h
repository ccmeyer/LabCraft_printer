#pragma once

#include "PressureChannel.h"

// Only the pressure task consumes the one-shot, at its normal mux selection.
struct PressureFreshnessProbe {
  static constexpr uint8_t None = 0xffu;
  uint8_t pending = None;
  uint32_t armedAt = 0;
  bool consumed = false;
  uint32_t lastGood = 0;
  bool measuring = false;
  uint32_t count[2]{}, previous[2]{}, maxGap[2]{}, late[2]{};

  bool omit(uint8_t port, const PressureControlSample& sample, uint32_t now) {
    if (pending != port) return false;
    pending = None;
    if (now - armedAt >= 200u || !sample.freshAt(now)) return false;
    consumed = true;
    lastGood = sample.tickMs;
    return true;
  }

  void measurement(uint8_t port, uint32_t tick) {
    if (!measuring) return;
    ++count[port];
    const uint32_t gap = tick - previous[port];
    if (gap > maxGap[port]) maxGap[port] = gap;
    if (gap > PressureControlSample::MaxPulseAgeMs) ++late[port];
    previous[port] = tick;
  }
};

// Same admission function as the valve driver, with a counting callback as its only output.
inline unsigned countEligiblePressureStarts(const PressureControlSample& print,
                                            const PressureControlSample& refuel,
                                            bool requestPrint, bool requestRefuel, uint32_t now) {
  unsigned starts = 0;
  startEligiblePressurePulses(requestPrint, requestRefuel,
      [&](uint8_t port) { return (port == 0u ? print : refuel).freshAt(now); },
      [&](uint8_t) { ++starts; return true; });
  return starts;
}
