#pragma once

#include "PressureChannel.h"
#include "PressurePerformance.h"

namespace PressurePerformance {

// One snapshot for the entire session, including setup and shutdown. No raw
// word exists on acquisition failure. Keep the failed operation separately.
struct FirstRejection {
  uint32_t elapsedMs, timerUs, halError;
  uint32_t starts[2];
  uint16_t incoming, previous;
  uint8_t port, reason, halStatus;
  bool selectFailed, active;

  void observe(const Measurements& data, uint32_t openedMs, Stamp at,
               uint8_t channel, const PressureControlSample& sample,
               bool selectFailure, uint8_t status, uint32_t error, bool regulating) {
    if (reason || sample.valid) return;
    elapsedMs = at.ms - openedMs;
    timerUs = at.us;
    halError = error;
    starts[0] = data.starts[0];
    starts[1] = data.starts[1];
    incoming = sample.incomingRaw;
    previous = sample.previousRaw;
    port = channel;
    reason = static_cast<uint8_t>(sample.rejectReason);
    halStatus = status;
    selectFailed = selectFailure;
    active = regulating;
  }
};

static_assert(sizeof(FirstRejection) <= 32, "Review first-rejection RAM budget");
} // namespace PressurePerformance
