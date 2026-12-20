#pragma once

#include "PressureChannel.h"
#include "RegulatorMotionPolicy.h"

// Keep the portable calculations small on STM32. Do not change the
// optimization settings for any of the calling drivers or timer code.
#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize ("Os")
#endif

namespace PressureResponse {

// Task owners publish each transition in one critical section. A release
// from an interrupted pulse cannot reactivate a canceled quiet period.
struct QuietWindow {
  enum class Phase : uint8_t { Idle, Preparing, Settling };
  Phase phase = Phase::Idle;
  uint32_t deadline = 0;

  bool active() const { return phase != Phase::Idle; }
  void begin() { phase = Phase::Preparing; }
  void finish(uint32_t now, uint32_t duration) {
    if (phase != Phase::Preparing) return;
    deadline = now + duration;
    phase = Phase::Settling;
  }
  void poll(uint32_t now) {
    if (phase == Phase::Settling && int32_t(now - deadline) >= 0) phase = Phase::Idle;
  }
};

enum class Failure : uint8_t {
  None, Invalid, Stale, Flat, WrongWay, Slow, Travel, VentOpen, Safety, RepeatedHome,
  TargetRange, PeerRange, Ambient, Unavailable
};

inline RegulatorMotion::Reason wireReason(Failure failure) {
  using Reason = RegulatorMotion::Reason;
  switch (failure) {
    case Failure::Invalid: return Reason::PressureInvalid;
    case Failure::Stale: return Reason::PressureStale;
    case Failure::Flat: return Reason::PressureFlat;
    case Failure::WrongWay: return Reason::PressureWrongWay;
    case Failure::Slow: return Reason::PressureTimeout;
    case Failure::Travel: return Reason::PressureTravel;
    case Failure::VentOpen: return Reason::PressureVent;
    case Failure::Safety: return Reason::PressureSafety;
    case Failure::RepeatedHome: return Reason::PressureRepeatedHome;
    case Failure::Unavailable: return Reason::PressureUnavailable;
    // Diagnostic-only checks do not report a production control fault.
    default: return Reason::InvalidReference;
  }
}

inline const char* name(Failure f) {
  switch (f) {
    case Failure::Invalid: return "invalid";
    case Failure::Stale: return "stale";
    case Failure::Flat: return "flat";
    case Failure::WrongWay: return "wrong_way";
    case Failure::Slow: return "timeout";
    case Failure::Travel: return "travel";
    case Failure::VentOpen: return "vent_open";
    case Failure::Safety: return "safety";
    case Failure::RepeatedHome: return "repeat_home";
    case Failure::TargetRange: return "target_range";
    case Failure::PeerRange: return "peer_range";
    case Failure::Ambient: return "ambient";
    case Failure::Unavailable: return "unavailable";
    default: return "none";
  }
}

struct Vent {
  bool open = false, seen = false;
  uint32_t tick = 0;
  void command(bool opening, uint32_t now) {
    if (opening && !open) { tick = now; seen = true; }
    open = opening;
  }
  bool opening(uint32_t now) const { return open && now - tick <= 100u; }
};

inline Failure diagnose(const PressureControlSample& s, uint32_t now, bool safety,
                        bool selected, bool staging, uint16_t target) {
  if (safety) return Failure::Safety;
  if (!s.valid || s.lastReadRejected) return Failure::Invalid;
  if (!s.freshAt(now)) return Failure::Stale;
  if (selected && (s.raw > target + 220 || s.raw < 1500)) return Failure::TargetRange;
  if (s.raw < 1550 || s.raw > 1725) {
    if (!selected) return Failure::PeerRange;
    if (staging) return Failure::Ambient;
  }
  return Failure::None;
}

struct Evidence {
  Failure failure = Failure::None;
  uint8_t port = 0;
  PressureChannel::Reason reject = PressureChannel::Reason::None;
  uint16_t incoming = 0, previous = 0;
  uint32_t age = 0, sinceVent = UINT32_MAX, elapsed = 0, travel = 0;
  bool ventOpen = false;
  void capture(Failure f, uint8_t channel, const PressureControlSample& s,
               uint32_t now, Vent vent, uint32_t ms = 0, uint32_t steps = 0) {
    if (failure != Failure::None) return;
    *this = {f, channel, s.rejectReason, s.incomingRaw, s.previousRaw,
             now - s.tickMs, vent.seen ? now - vent.tick : UINT32_MAX, ms, steps, vent.open};
  }
};

struct Limits {
  uint32_t lagMs, minTravel, maxMs, maxTravel;
};

// LC-001 open-air traces and margins are documented in the M4 plan.
// Scale larger targets from the qualified 1 and 0.5 psi pressure spans.
// Never extend the independent physical or 100,000-step guards.
inline Limits limits(uint8_t port, uint32_t error) {
  const uint32_t span = port ? 437u : 874u;
  const uint32_t extra = error > span ? error - span : 0u;
  const uint32_t travel = (port ? 15000u : 25000u) + 20u * extra;
  return {port ? 230u : 280u, port ? 400u : 500u,
          (port ? 4000u : 5000u) + 3u * extra, travel < 90000u ? travel : 90000u};
}

inline uint32_t distance(int32_t a, int32_t b) {
  return a >= b ? uint32_t(a) - uint32_t(b) : uint32_t(b) - uint32_t(a);
}

// Backstop a consumer that cannot observe readiness, including a request
// made while regulation is off. No pressure or motor is started by a wait.
struct ReadyWait {
  bool timing = false;
  uint32_t since = 0;
  Failure check(uint32_t now, bool suspended, bool active, bool vent) {
    if (suspended) { timing = false; return Failure::None; }
    if (!timing) { timing = true; since = now; }
    if (now - since >= 500u && (!active || vent))
      return vent ? Failure::VentOpen : Failure::Unavailable;
    return now - since >= 20000u ? Failure::Slow : Failure::None;
  }
};

// Passive checks require new conversions on both sides of homing. A stable
// ambient reading proves neither a pressure response nor mechanical travel.
struct SensorCheck {
  uint32_t tick = 0, continuity = 0;
  uint16_t low = 0, high = 0;
  uint8_t count = 0;
  bool observe(const PressureControlSample& s, uint32_t now, uint32_t start,
               bool safety, bool ambient) {
    if (safety || !s.freshAt(now) || s.tickMs - start == 0 || s.tickMs - start > now - start ||
        (ambient && (s.raw < 1550 || s.raw > 1725))) {
      count = 0;
      return false;
    }
    if (continuity != s.continuity) count = 0;
    if (count && tick == s.tickMs) return count >= 3;
    tick = s.tickMs;
    continuity = s.continuity;
    if (!count || s.raw < low) low = s.raw;
    if (!count || s.raw > high) high = s.raw;
    if (ambient && high - low > 12) {
      low = high = s.raw;
      count = 0;
    }
    if (count < 3) ++count;
    return count >= 3;
  }
};

struct Monitor {
  Evidence first{};
  bool settling = true;
  bool awaitingReturn = false;
  uint32_t elapsed = 0, travel = 0;

  void begin(uint32_t now, bool returning = false) {
    *this = {};
    boundary = now;
    awaitingReturn = returning;
  }
  // Keep absolute budgets across reversals, holds and missed observations.
  void hold() { tracking = false; direction = 0; }
  void resume(uint32_t now) {
    // The motor was held. Do not charge the idle interval or accept a
    // pre-resume sample. Keep the original budget and return obligation.
    hold();
    settling = true;
    boundary = now;
  }
  void disturbed() { direction = 0; }
  bool afterBoundary(const PressureControlSample& s, uint32_t now) const {
    return !settling || (s.tickMs != boundary && s.tickMs - boundary <= now - boundary);
  }
  void ready() {
    settling = awaitingReturn = false;
    active = false;
    elapsed = travel = 0;
    hold();
  }

  Failure observe(uint8_t port, const PressureControlSample& s, Vent vent, uint32_t now,
                  int32_t position, int32_t requested, int32_t control, int8_t drive, bool qualified,
                  bool waitingForTarget = false) {
    if (vent.open) return fail(Failure::VentOpen, port, s, vent, now);
    if (!s.freshAt(now)) {
      if (!invalid) {
        invalid = true;
        badSince = now;
        first.capture(s.valid ? Failure::Stale : Failure::Invalid, port, s, now, vent, elapsed, travel);
      }
      direction = 0;
      if (now - badSince >= 150u) return first.failure;
    } else if (invalid && s.validRun >= 3) {
      first = {};
      invalid = false;
    }
    // An enabled channel without a request still supervises its sensor and
    // valve. No pressure change is due and no readiness can be earned yet.
    if (waitingForTarget) return Failure::None;
    if (!active) {
      budget = limits(port, distance(requested, s.raw));
      active = true;
    }
    if (tracking) {
      elapsed += now - lastTick;
      travel += distance(position, lastPosition);
    }
    tracking = true;
    lastTick = now;
    lastPosition = position;
    if (travel >= budget.maxTravel) return fail(Failure::Travel, port, s, vent, now);
    if (elapsed >= budget.maxMs) return fail(Failure::Slow, port, s, vent, now);
    // A sample that first qualifies at or beyond either bound is too late.
    if (qualified && !invalid) {
      ready();
      return Failure::None;
    }
    // The controller owns reversals and small corrections. Compare only
    // fresh samples taken during sustained travel toward the active setpoint.
    const int32_t error = control - int32_t(s.raw);
    if (invalid || !drive || drive * error < 16) {
      direction = 0;
      return Failure::None;
    }
    if (direction != drive) {
      direction = drive;
      origin = position;
      baseline = s.raw;
      started = now;
      misses = 0;
      lastSample = s.tickMs;
      return Failure::None;
    }
    if (s.tickMs == lastSample) return Failure::None;
    lastSample = s.tickMs;
    if (now - started < budget.lagMs || distance(position, origin) < budget.minTravel)
      return Failure::None;
    const int32_t gain = drive * (int32_t(s.raw) - baseline);
    if (gain >= 5) {
      direction = 0;
      return Failure::None;
    }
    if (++misses < 3) return Failure::None;
    return fail(gain <= -8 ? Failure::WrongWay : Failure::Flat, port, s, vent, now);
  }

  bool sensorBlocked() const { return invalid; }

private:
  Limits budget{};
  bool tracking = false, active = false, invalid = false;
  uint32_t boundary = 0, lastTick = 0, started = 0, lastSample = 0, badSince = 0;
  int32_t origin = 0, lastPosition = 0;
  uint16_t baseline = 0;
  int8_t direction = 0;
  uint8_t misses = 0;
  Failure fail(Failure f, uint8_t port, const PressureControlSample& s, Vent vent, uint32_t now) {
    first.capture(f, port, s, now, vent, elapsed, travel);
    return first.failure;
  }
};

} // namespace PressureResponse

#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC pop_options
#endif
