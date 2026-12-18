#pragma once

#include <cstdint>
#include "DiagnosticProfile.h"

// TIM5 is a free-running 1 MHz counter. A successful start, including a
// delayed one, is the only anchor for the next paired phase.
struct PairedPulseClock {
  static constexpr uint32_t RefuelPrepUs = 2000;
  enum class Window { Wait, Ready, Fault };
  static Window check(bool clockOk, bool idle, uint32_t leftUs,
                      uint32_t waitMs, uint32_t intervalUs) {
    if (!clockOk) return Window::Fault;
    if (idle && leftUs == 0u) return Window::Ready;
    // At 1 MHz even a full 16-bit one-shot ends within 66 ms.
    return waitMs >= intervalUs / 1000u + 70u ? Window::Fault : Window::Wait;
  }
  uint32_t lastUs = 0;
  bool armed = false;

  static uint32_t intervalUs(uint32_t hz) {
    return hz ? 500000u / hz + (500000u % hz != 0u) : 500000u;
  }
  void started(uint32_t now) { lastUs = now; armed = true; }
  uint32_t remaining(uint32_t now, uint32_t interval, bool prepareRefuel) const {
    if (!armed) return 0;
    const uint32_t elapsed = now - lastUs;
    if (elapsed >= interval) return 0;
    const uint32_t left = interval - elapsed;
    if (!prepareRefuel) return left;
    return left > RefuelPrepUs ? left - RefuelPrepUs : 0u;
  }
};

class PressureSessionLease {
public:
  void begin(uint32_t run, uint32_t now) {
    id = run;
    renewed = now;
    confirmed = false;
    armed = true;
  }
  bool handles(uint32_t run) const { return id != 0 && id == run; }
  bool active() const { return armed; }
  void confirm(uint32_t now) {
    if (armed && now - renewed < (confirmed ? 1500u : 3000u)) {
      renewed = now;
      confirmed = true;
    }
  }
  bool live(uint32_t now) const { return armed && confirmed && now - renewed < 1500u; }
  void end() { armed = false; }

private:
  volatile uint32_t id = 0, renewed = 0;
  volatile bool confirmed = false, armed = false;
};

// Production 2019 receives ordinary operator clearance only inside its one Z gate.
// The periodic 0x7c RESUME renews the motion lease independently.
class ServiceMotionLease : public PressureSessionLease {
public:
  static constexpr uint32_t ClearanceMs = 60000u;
  void beginService(uint32_t run, uint32_t now) {
    serviceId = run;
    gateOpen = false;
    cleared = false;
    begin(run, now);
  }
  bool serviceActive() const { return active() && handles(serviceId); }
  void openGate(uint32_t now) { opened = now; cleared = false; gateOpen = true; }
  bool gateLive(uint32_t now) const {
    return serviceActive() && gateOpen && live(now) && now - opened < ClearanceMs;
  }
  void acknowledge(uint32_t run, uint32_t now) {
    if (run == serviceId && gateLive(now)) cleared = true;
  }
  bool takeClearance(uint32_t now) {
    if (!cleared || !gateLive(now)) return false;
    gateOpen = false;
    return true;
  }
  bool retiredService(uint32_t run) const { return serviceId && serviceId == run; }
private:
  volatile uint32_t serviceId = 0, opened = 0;
  volatile bool gateOpen = false, cleared = false;
};

// At a readiness poll, attribute time only to conditions the MCU actually
// observed. A stale value cannot establish the current pneumatic pressure.
enum class PressureWait : uint8_t { Ready, Pressure, Freshness, Mixed, Count };

struct PressureAdmission {
  uint32_t now = 0, sampleTick = 0;
  bool valid = false, fresh = false, independentlyReady = false;

  PressureWait reason(bool admitted) const {
    if (admitted) return PressureWait::Ready;
    if (fresh) return PressureWait::Pressure;
    return independentlyReady ? PressureWait::Freshness : PressureWait::Mixed;
  }
};

struct PressureCadencePulse {
#if LC_PRESSURE_QUALIFICATION
  int32_t position = 0;
  bool vent = false;
#endif
  uint32_t due = 0, first = 0, firstAge = 0, start = 0, startAge = 0;
  uint32_t startUs = 0;
  bool completed = false;
  uint32_t waitMs[static_cast<unsigned>(PressureWait::Count)]{};
  uint32_t previous = 0;
  PressureWait reason = PressureWait::Ready;
  uint8_t observedReasons = 0;
  uint8_t port = 0;
  bool seen = false, started = false, startFresh = false, firstValid = false, timedOut = false;

  void observe(const PressureAdmission& sample, bool admitted) {
    if (seen) waitMs[static_cast<unsigned>(reason)] += sample.now - previous;
    else {
      seen = true;
      first = sample.now;
      firstAge = sample.now - sample.sampleTick;
      firstValid = sample.valid;
    }
    previous = sample.now;
    reason = sample.reason(admitted);
    observedReasons |= static_cast<uint8_t>(1u << static_cast<unsigned>(reason));
  }

  void timerStarted(const PressureAdmission& sample, uint32_t timerTick, uint32_t us) {
    started = true;
    startUs = us;
    start = timerTick;
    startAge = timerTick - sample.sampleTick;
    startFresh = sample.fresh;
  }
};

struct PressureCadence {
  static constexpr unsigned Capacity = 20;  // Ten print/refuel cycles in 2104.
  PressureCadencePulse rows[Capacity]{};
  unsigned size = 0;
  bool active = false, overflow = false;

  bool separated(unsigned i) const {
    if (i >= size || !rows[i].started || !rows[i].completed) return false;
    if (i == 0) return true;
    const auto& prior = rows[i - 1];
    const uint32_t gap = rows[i].startUs - prior.startUs;
    // Even with counter wrap, a gap cannot exceed the entire 2104 run budget.
    return prior.started && prior.completed && gap >= PairedPulseClock::intervalUs(20) &&
           gap <= 90000000u;
  }

  PressureCadencePulse* next(uint8_t port, uint32_t due) {
    if (!active) return nullptr;
    if (size == Capacity) { overflow = true; return nullptr; }
    auto& row = rows[size++];
    row = {};
    row.port = port;
    row.due = due;
    return &row;
  }
};
