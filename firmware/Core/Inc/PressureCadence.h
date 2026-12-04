#pragma once

#include <cstdint>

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
  uint32_t due = 0, first = 0, firstAge = 0, start = 0, startAge = 0;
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

  void timerStarted(const PressureAdmission& sample, uint32_t timerTick) {
    started = true;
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
