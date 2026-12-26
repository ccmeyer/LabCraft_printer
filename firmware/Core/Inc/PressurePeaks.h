#pragma once

#include "PressureCadence.h"

// One train per logger session. Only completed one-shots enter a window.
// The printer never consults these observations to make a control decision.
namespace PressurePeaks {

// This study can represent one train only. Ordinary Production sessions
// may mix many commands, including repeated 200-pair trains.
inline unsigned requestedPairs(bool paired, uint32_t rateHz, uint32_t count, bool cadence) {
  return DiagnosticProfile::Pressure && paired && rateHz == 20u &&
         count == (cadence ? 10u : 200u) ? count : 0u;
}

struct Pulse {
  uint32_t startUs, gapUs;
  uint16_t ordinal, waitMs[4];  // Ready (other), pressure, freshness, mixed
  uint8_t ageMs, reasons;
};
static_assert(sizeof(Pulse) == 20 && unsigned(PressureWait::Count) == 4, "Check peak log layout");

struct Recorder {
  Pulse window[5];  // adjacent end, print legs, refuel legs
  Pulse previous, current;
  uint32_t over[3], lastPoll;
  uint16_t pairs, completed;
  PressureWait reason;
  bool seenTrain, failed;

  void begin(unsigned requested) {
    if (seenTrain && (pairs || requested)) failed = true;
    seenTrain = true;
    if (requested && requested != 10 && requested != 200) failed = true;
    if (!failed) pairs = uint16_t(requested);
  }

  void poll(unsigned port, const PressureAdmission& sample, bool ready) {
    if (!pairs || failed) return;
    if (port != (completed & 1u) || current.ordinal || completed >= 2u * pairs) {
      failed = true;
      return;
    }
    if (current.reasons) {
      auto& total = current.waitMs[unsigned(reason)];
      const uint32_t delta = sample.now - lastPoll;
      if (delta > 65535u - total) { failed = true; return; }
      total = uint16_t(total + delta);
    }
    lastPoll = sample.now;
    reason = sample.reason(ready);
    current.reasons |= uint8_t(1u << unsigned(reason));
  }

  void started(unsigned port, const PressureAdmission& sample, uint32_t tick, uint32_t us) {
    if (!pairs || failed) return;
    poll(port, sample, true);
    const uint32_t age = tick - sample.sampleTick;
    const uint32_t gap = completed ? us - previous.startUs : 0;
    if (failed || !sample.valid || !sample.fresh || age > 20u ||
        (completed && (gap < 25000u || gap > 90000000u))) {
      failed = true;
      return;
    }
    current.ordinal = uint16_t(completed + 1u);
    current.startUs = us;
    current.ageMs = uint8_t(age);
    current.gapUs = gap;
  }

  void finish(unsigned port, bool done) {
    if (!pairs || failed) return;
    if (!done || !current.ordinal || port != (completed & 1u)) { failed = true; return; }
    if (completed) {
      if (current.gapUs > 75000u) ++over[0];
      if (current.gapUs > window[0].gapUs) window[0] = current;
    }
    if (completed >= 2) {
      auto* legs = &window[1 + 2 * port];
      const uint32_t span = previous.gapUs + current.gapUs;
      if (span > 110000u) ++over[1 + port];
      if (span > legs[0].gapUs + legs[1].gapUs) {
        legs[0] = previous;
        legs[1] = current;
      }
    }
    previous = current;
    current = {};
    ++completed;
  }

  bool complete(uint32_t print, uint32_t refuel) const {
    return !failed && (!pairs || (completed == 2u * pairs && print == pairs && refuel == pairs));
  }
};
static_assert(sizeof(Recorder) <= 168, "Review peak RAM budget");

} // namespace PressurePeaks
