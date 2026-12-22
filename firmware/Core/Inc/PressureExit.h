#pragma once

#include "PressureChannel.h"

// One slot per HELLO generation, updated inside PressureProbe::record.
// Serial numbers fence acquisition starts, even if the HAL tick repeats.
// All times except requestMs and origin are unsigned offsets from origin.
namespace PressureExit {
struct Reading {
  uint32_t serial, start, end;
  uint16_t raw;
  uint8_t vacuum, reason;
};

struct Recorder {
  enum Stage : uint8_t { Empty, Requested, Switched, FirstRead, Open, Armed,
                         Observed, Closed, Settled, Published };
  uint32_t boot = 0, session = 0, sequence = 0;
  uint32_t origin = 0, requestMs = 0, fence = 0, continuity = 0, rejects = 0;
  uint32_t pending = 0, started = 0;
  Reading slots[4]{};
  uint32_t switched = 0, handoffId = 0, opened = 0, armed = 0, timeout = 0, rate = 0;
  int32_t from = 0, target = 0, end = 0;
  uint32_t observed = 0, requested = 0, emitted = 0;
  uint32_t closed = 0, closeFence = 0, ticks = 0, decision = 0, latest = 0, fault = 0;
  int32_t prior = 0, saved = 0, restored = 0;
  Stage stage = Empty;
  uint8_t count = 0, slices = 0, reason = 0, stop = 0;
  bool hasBoot = false, invalid = false, reading = false, finished = false;
  bool high = false, low = false, reset = false, retired = false, travel = false;

  void bind(uint32_t value) {
    if (hasBoot && boot != value) invalid = true;
    boot = value;
    hasBoot = true;
  }

  void begin(uint32_t ms, uint32_t sinceHello, uint32_t owner, uint32_t cmd,
             uint32_t serial, int32_t before, int32_t restore,
             const PressureControlSample& s) {
    if (count) { count = 2; invalid = true; return; }
    count = 1;
    stage = Requested;
    origin = ms;
    requestMs = sinceHello;
    session = owner;
    sequence = cmd;
    fence = serial;
    prior = before;
    saved = restore;
    continuity = s.continuity;
    rejects = s.rejectCount;
    if (!s.freshAt(ms)) invalid = true;
  }

  bool active() const { return count == 1 && !finished; }

  void start(uint32_t serial, uint32_t ms) {
    if (!active()) return;
    if (reading) invalid = true;
    pending = serial;
    started = ms - origin;
    reading = true;
  }

  void finish(uint32_t serial, uint32_t ms, bool vacuum, const PressureControlSample& s) {
    if (!active()) return;
    if (!s.valid || continuity != s.continuity || rejects != s.rejectCount) invalid = true;
    // A transfer already reserved at entry can never be one of the pair.
    if (!reading && serial == fence && stage == Requested) return;
    if (!reading || pending != serial || vacuum != (stage == Requested)) invalid = true;
    reading = false;
    const Reading row{serial, started, ms - origin, s.incomingRaw,
                      uint8_t(vacuum), uint8_t(s.rejectReason)};
    if (stage == Requested) {
      slots[0] = slots[1];
      slots[1] = row;
    } else if (stage == Switched) {
      slots[2] = row;  // Freeze the first ordinary attempt, including a failure.
      stage = FirstRead;
    } else if (stage >= Closed && serial != closeFence) {
      slots[3] = row;
    }
  }

  void advance(Stage next) {
    if (next != stage + 1) invalid = true;
    stage = next;
  }

  void handoff(uint32_t serial, uint32_t ms) {
    if (!active()) return;
    advance(Switched);
    if (reading) invalid = true;
    handoffId = serial;
    switched = ms - origin;
  }

  void open(uint32_t ms, bool pin) {
    if (!active()) return;
    advance(Open);
    opened = ms - origin;
    high = pin;
  }

  void arm(uint32_t ms, int32_t pos, uint32_t hz, uint32_t budget) {
    if (!active()) return;
    advance(Armed);
    armed = ms - origin;
    from = pos;
    rate = hz;
    timeout = budget;
  }

  void observe(uint32_t ms, int32_t goal, int32_t pos, uint32_t wanted, uint32_t actual) {
    if (!active()) return;
    advance(Observed);
    observed = ms - origin;
    target = goal;
    end = pos;
    requested = wanted;
    emitted = actual;
  }

  void close(uint32_t serial, uint32_t ms, bool shut, uint8_t result) {
    if (!active()) return;
    advance(Closed);
    closeFence = serial;
    closed = ms - origin;
    low = shut;
    reason = result;
  }

  void settle(uint8_t waits, uint32_t elapsed, bool ok) {
    if (!active()) return;
    advance(Settled);
    slices = waits;
    ticks = elapsed;
    reset = ok;
  }

  void publish(uint32_t ms, uint32_t serial, int32_t value, uint32_t executed, uint32_t done) {
    if (!active()) return;
    advance(Published);
    if (reading) invalid = true;
    decision = ms - origin;
    latest = serial;
    restored = value;
    retired = executed == sequence && done == sequence;
    finished = true;
  }

  void fail(uint32_t ms, uint8_t flags, uint32_t id, bool moved) {
    if (!active()) return;
    decision = ms - origin;
    stop = flags;
    fault = id;
    travel = moved;
    finished = true;
  }

  bool complete() const {
    return hasBoot && !invalid && (!count ||
        (finished && stage == Published && high && low && reset && !reason && retired));
  }
};
static_assert(sizeof(Recorder) <= 256, "Bound EXIT recorder RAM");
}
