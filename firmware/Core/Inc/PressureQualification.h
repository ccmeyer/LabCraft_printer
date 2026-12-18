#pragma once

#include "DiagnosticProfile.h"
#include "PressureChannel.h"

// One setup window per port. The regulator task and the diagnostic task
// access the live observations under the same FreeRTOS critical section.
struct PressureSetupObservation {
  uint32_t startMs = 0, continuity = 0;
  int32_t origin = 0;
  uint16_t baseline = 0;
  int32_t movementMs = -1, rise1Ms = -1, rise5Ms = -1;
  bool active = false, usable = false;

  void begin(uint32_t now, int32_t position, const PressureControlSample& sample) {
    *this = {};
    active = true;
    startMs = now;
    origin = position;
    baseline = sample.raw;
    continuity = sample.continuity;
    usable = sample.freshAt(now);
  }

  void observe(uint32_t now, int32_t position, const PressureControlSample& sample) {
    if (!active) return;
    if (movementMs < 0 && position != origin)
      movementMs = static_cast<int32_t>(now - startMs);
    usable = usable && sample.freshAt(now) && sample.continuity == continuity;
    const uint32_t elapsed = sample.tickMs - startMs;
    if (!usable || !elapsed || elapsed > now - startMs) return;
    const int32_t delta = int32_t(sample.raw) - baseline;
    if (rise1Ms < 0 && delta >= 1) rise1Ms = static_cast<int32_t>(elapsed);
    if (rise5Ms < 0 && delta >= 5) rise5Ms = static_cast<int32_t>(elapsed);
  }
};

#if LC_PRESSURE_QUALIFICATION
inline PressureSetupObservation& pressureSetup(uint8_t port) {
  static PressureSetupObservation observations[2];
  return observations[port];
}
#endif
