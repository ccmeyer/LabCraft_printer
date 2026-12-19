#pragma once

#include "DiagnosticProfile.h"
#include "PressureChannel.h"

// PressureHome only. No persistent limit override, position write or staged move.
// The live instance is accessed inside task critical sections, or after teardown.
struct ReducedHomeTrial {
  enum class Phase : uint8_t { Idle, Train, Homing, Recovering, Ready, Failed };
  enum class Fault : uint8_t {
    None, Guard, Sequence, NoCrossing, UnexpectedHome, HomeFailed, EarlyPulse, Timeout
  };
  static constexpr int32_t Advance = 120;
  static constexpr uint32_t TrainMs = 12000;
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
    if (port > 1) fail(Fault::Guard);
  }
  bool guard(uint8_t ch, int32_t pos, bool live) {
    if (!active()) return true;
    // Software bounds around the M1B.2B setup and dispense region. During
    // the selected return stroke the normal home switch logic owns travel.
    if (!live || ch > 1 || pos > (ch ? 7400 : 12750) ||
        (pos < 0 && !(ch == port && phase == Phase::Homing))) return fail(Fault::Guard);
    return !failed();
  }
  bool admit(uint8_t ch, int32_t pos) {
    if (failed()) return false;
    if (ch != starts % 2 || completed != starts || starts >= 20) return fail(Fault::Sequence);
    if (phase == Phase::Train && starts >= 16) return fail(Fault::NoCrossing);
    if (phase == Phase::Homing || (phase == Phase::Recovering && ch == port))
      return fail(Fault::EarlyPulse);
    if (ch == port && !threshold && (pos < (ch ? 5800 : 11000) || pos > (ch ? 6800 : 12200)))
      return fail(Fault::Guard);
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
};

#if LC_REDUCED_HOME
inline ReducedHomeTrial& reducedHome() {
  static ReducedHomeTrial trial;
  return trial;
}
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
