#pragma once

#include "PressurePerformance.h"

namespace PressurePerformance {
// The interval origin is independent of the recorder. Never rewind an active
// pulse, a status attempt, fault flags or the shutdown evidence on RESET.
struct SnapshotCounts {
  uint32_t starts[2], sent[2], rejected[2], samples[IntervalCount];
};

struct SnapshotWindow {
  uint32_t sequence, since;
  SnapshotCounts origin;
};

struct DiagnosticSnapshot {
  SnapshotCounts total, delta;
  uint32_t flags, maximum[IntervalCount], holds[2][HoldCount];

  void take(const Measurements& source, SnapshotWindow& window, uint32_t ms,
            uint32_t sequence, bool reset) {
    flags = source.errors;
    for (unsigned i = 0; i < 2; ++i) {
      total.starts[i] = source.starts[i];
      total.sent[i] = source.sent[i];
      total.rejected[i] = source.rejected[i];
      for (unsigned j = 0; j < HoldCount; ++j) holds[i][j] = source.denied[i][j];
    }
    for (unsigned i = 0; i < IntervalCount; ++i) {
      total.samples[i] = source.times[i].stats.count;
      maximum[i] = source.times[i].stats.high;
    }
    if (reset) window = {sequence, ms, total};
    for (unsigned i = 0; i < 2; ++i) {
      delta.starts[i] = total.starts[i] - window.origin.starts[i];
      delta.sent[i] = total.sent[i] - window.origin.sent[i];
      delta.rejected[i] = total.rejected[i] - window.origin.rejected[i];
    }
    for (unsigned i = 0; i < IntervalCount; ++i)
      delta.samples[i] = total.samples[i] - window.origin.samples[i];
  }
};

struct SnapshotDrain {
  bool active;
  uint32_t started;

  void start(uint32_t tick) { active = true; started = tick; }
  bool ready(uint32_t tick, bool idle, bool interrupted) {
    if (interrupted || tick - started >= 1500u) active = false;
    return active && idle;
  }
};
}
