#pragma once

#include "DiagnosticProfile.h"
#include "PressureChannel.h"
#include <cstdio>

// PressureHome only. No persistent limit override, position write or staged move.
// The live instance is accessed inside task critical sections, or after teardown.
struct ReducedHomeTrial {
  enum class Phase : uint8_t { Idle, Train, Homing, Recovering, Ready, Failed };
  enum class Fault : uint8_t {
    None, Guard, Sequence, NoCrossing, UnexpectedHome, HomeFailed, EarlyPulse, Timeout
  };
  static constexpr int32_t Advance = 120;
  static constexpr uint32_t TrainMs = 12000;
  // LAB-118: print advanced 674 steps in the interrupted train, versus
  // 300..360 in LAB-116. Allow the extra 314..374 only after a refuel trip.
  static constexpr int32_t PrintLimit = 12750, RefuelLimit = 7400, PartnerAllowance = 400;
  struct Observation {
    uint8_t channel;
    int32_t position;
    uint32_t tick, age;
    bool valid, live;
  };
  struct Failure {
    Observation sample{};
    const char* reason = nullptr;
    Phase phase = Phase::Idle;
    uint8_t started = 0, done = 0;
    int32_t cap = 0;
  } first;
  Phase phase = Phase::Idle;
  Fault fault = Fault::None;
  uint8_t port = 0, starts = 0, completed = 0, after = 0;
  int32_t threshold = 0, tripPosition = 0;
  uint32_t tripMs = 0, closeMs = 0, readyMs = 0, readyAge = 0;
  uint16_t readyRaw = 0;
  bool paused = false, vented = false;

  bool active() const { return phase != Phase::Idle; }
  bool failed() const { return phase == Phase::Failed; }
  bool fail(Fault why) {
    if (active() && !failed()) { fault = why; phase = Phase::Failed; }
    return false;
  }
  void begin(uint8_t selected) {
    *this = {};
    phase = Phase::Train;
    port = selected;
    if (port > 1) stopFor("port", {port, 0, 0, 0, false, false});
  }
  int32_t ceiling(uint8_t ch) const {
    if (ch == 1) return RefuelLimit;
    return PrintLimit + (port == 1 && after ? PartnerAllowance : 0);
  }
  // Latch before cancellation or a still-draining one-shot can change the counts.
  bool stopFor(const char* reason, const Observation& v) {
    if (active() && !failed()) {
      first.sample = v;
      first.reason = reason;
      first.phase = phase;
      first.started = starts;
      first.done = completed;
      first.cap = ceiling(v.channel);
      fail(Fault::Guard);
    }
    return false;
  }
  bool guard(const Observation& v) {
    if (!active()) return true;
    if (v.channel > 1) return stopFor("port", v);
    if (!v.live) return stopFor("lease", v);
    if (!v.valid) return stopFor("invalid", v);
    if (v.age > PressureControlSample::MaxPulseAgeMs) return stopFor("stale", v);
    if (v.position > ceiling(v.channel)) return stopFor("high", v);
    if (v.position < 0 && !(v.channel == port && phase == Phase::Homing)) return stopFor("low", v);
    return !failed();
  }
  bool admit(const Observation& v) {
    if (!active() || !guard(v)) return false;
    const auto ch = v.channel;
    if (ch != starts % 2 || completed != starts || starts >= 20) return fail(Fault::Sequence);
    if (phase == Phase::Train && starts >= 16) return fail(Fault::NoCrossing);
    if (phase == Phase::Homing || (phase == Phase::Recovering && ch == port))
      return fail(Fault::EarlyPulse);
    if (ch == port && !threshold && (v.position < (ch ? 5800 : 11000) || v.position > (ch ? 6800 : 12200)))
      return stopFor("anchor", v);
    return active();
  }
  void started(uint8_t ch, int32_t pos) {
    if (ch == port && !threshold) threshold = pos + Advance;
    ++starts;
  }
  void finished(bool rollover) {
    if (!rollover || completed + 1 != starts) fail(Fault::Sequence);
    else ++completed;
  }
  bool take(uint8_t ch, int32_t pos, uint32_t now) {
    // Never interrupt a valve one-shot or split a pair to force a home.
    if (phase != Phase::Train || ch != port || !threshold || pos < threshold ||
        starts != completed || completed < 4 || completed > 16 || completed % 2) return false;
    phase = Phase::Homing;
    after = completed;
    tripPosition = pos;
    tripMs = now;
    return true;
  }
  void closed(bool success, uint32_t now) {
    if (!success || !vented || !paused || phase != Phase::Homing || starts != after ||
        now - tripMs == 0 || now - tripMs >= TrainMs) {
      fail(Fault::HomeFailed);
      return;
    }
    closeMs = now;
    phase = Phase::Recovering;
  }
  void observeReady(uint8_t ch, bool ready, uint32_t now, const PressureControlSample& sample) {
    if (phase != Phase::Recovering || ch != port || !ready || !sample.freshAt(now) ||
        !((sample.tickMs - closeMs) > 0 && (sample.tickMs - closeMs) <= now - closeMs)) return;
    readyMs = now;
    readyAge = now - sample.tickMs;
    readyRaw = sample.raw;
    phase = Phase::Ready;
  }
  bool passed() const {
    return phase == Phase::Ready && completed == 20 && starts == completed &&
           readyMs - tripMs < TrainMs;
  }
  int guardMetrics(char* buffer, size_t size, bool idle, unsigned rows, unsigned sc, unsigned ec) const {
    const auto& v = first.sample;
    if (!first.reason) return -1;
    return std::snprintf(buffer, size,
        "idle=%u;complete=0;count=%u;sc=%u;ec=%u;limit=guard;fault=%u;phase=%u;after=%u;why=%s;ch=%u;pos=%ld;at=%lu;age=%lu;valid=%u;live=%u;started=%u;done=%u;was=%u;cap=%ld",
        unsigned(idle), rows, sc, ec, unsigned(fault), unsigned(phase), unsigned(after),
        first.reason, unsigned(v.channel), (long)v.position, (unsigned long)v.tick, (unsigned long)v.age,
        unsigned(v.valid), unsigned(v.live), unsigned(first.started), unsigned(first.done),
        unsigned(first.phase), (long)first.cap);
  }
  bool canExportFailure(bool idle, bool frozen, bool authorized, bool aborted) const {
    return idle && frozen && authorized && !aborted && fault != Fault::UnexpectedHome;
  }
};

#if LC_REDUCED_HOME
inline ReducedHomeTrial& reducedHome() {
  static ReducedHomeTrial trial;
  return trial;
}

// Called with task scheduling suspended by the caller's critical section.
ReducedHomeTrial::Observation reducedObservation(uint8_t channel);
bool reducedInterlocks(uint8_t channel, bool checkVents);
#endif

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
