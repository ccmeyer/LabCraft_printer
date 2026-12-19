#pragma once

#include "DiagnosticProfile.h"
#include "PressureChannel.h"
#include <cstdint>

// PG13 print and PG14 refuel. Zero means released. Bit 2 flags a change
// on either home input. Require a stable idle interval between presses.
struct LimitSwitchCheck {
  uint32_t since = 0, pressed = 0, held[2]{};
  unsigned state = 0, candidate = 0;
  bool failed = false;
  bool update(unsigned mask, uint32_t now) {
    if (failed || mask > 2) { failed = true; return false; }
    if (mask != candidate) { candidate = mask; since = now; }
    if (now - since < 100) return false;
    const unsigned expected[] = {0,1,0,2,0};
    if (state > 0 && mask == expected[state-1]) return state == 5;
    if (state >= 5 || mask != expected[state]) { failed = true; return false; }
    if (mask) pressed = since;
    else if (state) held[state/2-1] = since - pressed;
    return ++state == 5;
  }
};

// A single selected outlet. All step positions use the same logical units
// as Stepper::getPosition(). No position write or synthetic limit injection.
struct PressureLimitTrial {
  enum Phase : uint8_t { Off, Vent, Advance, Settle, Train, Returning, Recover, Ready, Finished };
  enum Fault : uint8_t { None, Scope, Switch, Ambient, Move, Setup, Pressure, Timeout, Sequence,
                         Ambiguous, Home, Overrun, Idle, Stalled };
  static constexpr int32_t Stage = 70000, Limit = 100000;
  static constexpr int32_t SetupLimit = 95000;
  static constexpr uint32_t MaxPulses = 1000, Tail = 3, TrainMs = 80000;
  static constexpr uint8_t Port = LC_PRESSURE_QUALIFICATION == 3 ? 1 : 0;
  static constexpr uint16_t Target = Port ? 2075 : 2512;

  volatile Phase phase = Off;
  volatile Fault fault = None;
  volatile bool raw = false, threshold = false, confirmed = false;
  volatile int32_t edgePos = 0, limitPos = 0;
  volatile uint32_t edgeTick = 0, limitTick = 0;
  int32_t stagePos = 0, firstPos = 0, stopPos = 0, tripPos = 0;
  volatile uint32_t started = 0, completed = 0;
  uint32_t before = 0, lastUs = 0, minUs = UINT32_MAX;
  uint32_t tripMs = 0, closedMs = 0, readyMs = 0, nextMs = 0, readyAge = 0;
  uint32_t maxAge = 0, setupMs = 0, motionMs = 0, runMs = 0;
  uint16_t ambient = 0, settled = 0, readyRaw = 0;
  bool inner = false, paused = false, vented = false, released = false, staged = false;
  int32_t tailPos[Tail]{};
  uint32_t tailTick[Tail]{}, tailUs[Tail]{}, tailAge[Tail]{};

  bool active() const { return phase != Off; }
  bool draining() const { return phase == Train && pending() && started != completed; }
  bool fail(Fault why) {
    if (!fault) fault = why;
    return false;
  }
  bool pending() const { return raw || threshold; }

  // Only the staged print setup uses the wider band (about 0.05 psi).
  // Printer still requires normal regulator readiness at every timer start.
  struct SetupWindow {
    uint32_t since = 0, continuity = 0;
    bool tracking = false;
    bool observe(const PressureControlSample& sample, uint32_t now, bool eligible) {
      constexpr int tolerance = Port ? 8 : 44;
      if (!eligible || !sample.freshAt(now) || sample.lastReadRejected ||
          sample.raw < Target - tolerance || sample.raw > Target + tolerance) {
        tracking = false;
        return false;
      }
      if (!tracking || continuity != sample.continuity) {
        tracking = true;
        continuity = sample.continuity;
        since = now;
      }
      return now - since >= 100u;
    }
  };

  // Written by EXTI or step tick before debounce. Preserve the first
  // observation even if the contact bounces or a later fault occurs.
  void edge(uint8_t ch, int32_t pos, uint32_t tick) {
    if (!active()) return;
    if (ch != Port) { fail(Switch); return; }
    if (phase == Returning && raw && !released) return;
    if (!raw) {
      edgePos = pos;
      edgeTick = tick;
      raw = true;
    }
    if (phase != Train) fail(Switch);
    else if (threshold || pos >= Limit) fail(Ambiguous);
  }
  bool blockEdge(bool forward, int32_t pos, bool asserted, uint32_t now) {
    if (!active()) return false;
    if (fault || phase == Finished || phase == Vent) return true;
    if (phase == Returning) {
      if (forward && asserted) return !fail(Switch);
      return false;
    }
    if (asserted) edge(Port, pos, now);
    if (pos >= Limit && !threshold) {
      limitPos = pos;
      limitTick = now;
      threshold = true;
      if (raw) fail(Ambiguous);
      if (phase != Train) fail(Overrun);
    }
    if (phase == Advance && (!forward || pos >= Stage)) fail(Move);
    if ((phase == Settle || (phase == Train && !started)) &&
        (pos < Stage - 2000 || pos >= SetupLimit)) fail(Setup);
    if (phase == Train && pos < Stage - 2000) fail(Move);
    if ((phase == Recover || phase == Ready) && (pos < 0 || pos >= 20000)) fail(Overrun);
    return fault || (pending() && phase == Train);
  }
  bool admit(uint8_t port, int32_t pos) {
    if (fault || port != Port || started != completed || started >= MaxPulses ||
        (phase != Train && phase != Ready) || (phase == Train && pending())) return false;
    if (phase == Train && pos >= Limit) {
      // The control task will timestamp and dispatch the normal home.
      return false;
    }
    if (phase == Train && pos < Stage) return fail(Move);
    if (phase == Train && !started && pos >= SetupLimit) return fail(Setup);
    if (phase == Ready && (started - before >= Tail || pos < 0 || pos >= 20000)) return fail(Sequence);
    return true;
  }
  void pulse(int32_t pos, uint32_t tick, uint32_t us, uint32_t age) {
    if (started) {
      const uint32_t gap = us - lastUs;
      if (gap < minUs) minUs = gap;
      if (gap < 50000 || gap > 15000000) fail(Sequence);
    } else firstPos = pos;
    if (age > maxAge) maxAge = age;
    if (age > 20) fail(Pressure);
    if (phase == Ready && started - before < Tail) {
      unsigned i = started - before;
      if (!i) nextMs = tick;
      tailTick[i] = tick; tailPos[i] = pos; tailUs[i] = us; tailAge[i] = age;
    }
    lastUs = us;
    ++started;
  }
  void finish(bool done) {
    if (!done || started != completed + 1) { fail(Sequence); return; }
    ++completed;
    if (phase == Ready && completed == before + Tail) phase = Finished;
    else if (completed >= MaxPulses) fail(Timeout);
  }
  bool trip(bool bySwitch, int32_t pos, uint32_t now) {
    if (fault || phase != Train || !started || started != completed ||
        started > MaxPulses - Tail) return fail(Sequence);
    if (bySwitch ? (!raw || !confirmed || threshold || pos >= Limit || pos != edgePos)
                 : (raw || !threshold || pos != Limit)) return fail(Ambiguous);
    before = completed;
    inner = bySwitch;
    tripMs = now;
    tripPos = pos;
    phase = Returning;
    return true;
  }
  void close(bool ok, uint32_t now) {
    if (fault || !ok || !paused || !vented || !released || phase != Returning ||
        now == tripMs || now - tripMs > 12000 || before != started) { fail(Home); return; }
    closedMs = now;
    phase = Recover;
  }
  void ready(uint32_t tick, uint32_t age, uint16_t value) {
    if (phase == Recover && !fault && age <= 20 && tick - closedMs > age &&
        tick - closedMs <= 10000) {
      readyMs = tick; readyAge = age; readyRaw = value; phase = Ready;
    }
  }
  bool passed() const {
    return phase == Finished && !fault && staged && completed == started && completed == before + Tail &&
        before && completed <= MaxPulses && paused && vented && released &&
        nextMs - readyMs < 10000 && minUs >= 50000 && maxAge <= 20 &&
        (inner ? (raw && confirmed && !threshold) : (threshold && !raw));
  }
};

#if LC_STAGED_LIMIT
inline PressureLimitTrial& limitTrial() {
  static PressureLimitTrial trial;
  return trial;
}
#endif
