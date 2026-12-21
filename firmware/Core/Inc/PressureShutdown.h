#pragma once

#include "PressureChannel.h"
#include "PressurePerformance.h"

// Qualification only. All stamps use TIM5, including the two ends of a
// longest accepted print interval. Zero is a real timestamp after wrap.
namespace PressureShutdown {
using PressurePerformance::Measurements;
using PressurePerformance::Stamp;

enum Pin : uint8_t { Unobserved, Low, High };

struct Visit {
  uint32_t us;
  uint16_t incoming, previous, committed;
  uint8_t reason, pin;
};

struct Port {
  Visit visits[6];
  uint32_t openUs, closeUs;
  uint8_t next, before, after;
  bool opened, closed;

  void add(uint32_t us, const PressureControlSample& sample, Pin pin) {
    if (closed || after == 4) return;
    unsigned slot;
    if (opened) slot = 2 + after++;
    else {
      slot = next;
      next ^= 1u;
      if (before < 2) ++before;
    }
    visits[slot] = {us, sample.incomingRaw, sample.previousRaw, sample.raw,
                    uint8_t(sample.rejectReason), uint8_t(pin)};
  }

  const Visit& at(unsigned slot) const {
    return visits[slot < 2 ? (next ^ slot) : slot];
  }
};

struct Recorder {
  Port ports[2];
  uint32_t gapStart, gapEnd;
  unsigned edges;
  bool armed, invalid, haveGap;

  void arm() {
    if (armed) invalid = true;
    armed = true;
  }

  // Ignore earlier homing and workload commands. After arming the only
  // permitted order is open print/refuel, then close print/refuel.
  void command(unsigned port, bool opening, uint32_t us) {
    if (!armed) return;
    if (edges >= 4 || port != (edges & 1u) || opening != (edges < 2)) {
      invalid = true;
      return;
    }
    ++edges;
    auto& p = ports[port];
    if (opening) {
      if (p.before != 2) invalid = true;
      p.openUs = us;
      p.opened = true;
    } else {
      if (p.after != 4) invalid = true;
      p.closeUs = us;
      p.closed = true;
    }
  }

  // Called at the very same stamp, immediately before Measurements::sensor
  // advances the accepted-sample clock. Retain the earliest maximum on ties.
  void sample(const Measurements& data, uint8_t port, Stamp at,
              const PressureControlSample& s, Pin pin) {
    ports[port].add(at.us, s, pin);
    if (port || !s.valid) return;
    const auto& prev = data.previous[PressurePerformance::FreshP];
    if (prev.known && (!haveGap || at.us - prev.at.us > gapEnd - gapStart)) {
      gapStart = prev.at.us;
      gapEnd = at.us;
      haveGap = true;
    }
  }

  bool complete(const Measurements& data) const {
    return !invalid && edges == 4 && haveGap &&
           gapEnd - gapStart == data.times[PressurePerformance::FreshP].stats.high;
  }
};
static_assert(sizeof(Recorder) <= 192, "Review shutdown recorder RAM budget");
} // namespace PressureShutdown
