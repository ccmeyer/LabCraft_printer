#pragma once

#include "HomeInterruptionPolicy.h"
#include <cstdio>
#include <cstdint>

namespace RegulatorHome {
using HomeInterruptionPolicy::Outcome;

// One per stepper. Arm before dispatch so even a missing worker has a fresh
// record. Only sample() runs in the step interrupt, using its existing read.
struct Trace {
  uint32_t ms = 0, edges = 0;
  uint16_t tries = 0, starts = 0;
  volatile uint16_t assertions = 0, releases = 0;
  volatile bool armed = false, level = false;
  bool initial = false, entered = false, enabled = false, timer = false;
  bool seen = false, ok = false;
  uint8_t last = 255;
  const char* phase = "none";
  const char* why = nullptr;

  void begin(uint32_t tick, uint32_t count, bool asserted) {
    *this = Trace{};
    ms = tick;
    edges = count;
    initial = level = asserted;
    armed = true;
  }

  void sample(bool asserted) {
    if (!armed || level == asserted) return;
    level = asserted;
    auto& counter = asserted ? assertions : releases;
    if (counter != UINT16_MAX) ++counter;
  }

  void move(uint8_t status, bool en, bool tmr) {
    if (!armed) return;
    if (tries != UINT16_MAX) ++tries;
    last = status;
    if (status == 0 && starts != UINT16_MAX) ++starts; // DirectMoveStartStatus::Started
    enabled |= en;
    timer |= tmr;
  }

  void finish(uint32_t tick, uint32_t count, bool asserted) {
    if (!armed) return;
    sample(asserted);
    armed = false;
    ms = tick - ms;
    edges = count - edges;
  }

  template<class Home>
  void resolve(const Home& home, Outcome worker, bool done, bool timedOut) {
    using Phase = typename Home::Phase;
    if (entered) {
      seen = home.limitSeen;
      switch (home.phase) {
        case Phase::NotStarted: break;
        case Phase::InitialCheck: phase = "check"; break;
        case Phase::InitialRelease: phase = "release"; break;
        case Phase::CoarseSeek: phase = "coarse"; break;
        case Phase::Probe: phase = "probe"; break;
        case Phase::PreFineRelease: phase = "pre_fine"; break;
        case Phase::FineSeek: phase = "fine"; break;
        case Phase::FinalBackoff: phase = "backoff"; break;
      }
    }
    // A cancellation after the pair deadline must not erase which worker
    // was missing at the deadline. Never use a previous home as evidence.
    ok = done && entered && home.success && worker == Outcome::Succeeded;
    if (!done) why = timedOut ? "pair_timeout" : "interrupted";
    else if (worker == Outcome::Canceled) why = "canceled";
    else if (!entered) why = "no_worker";
    else if (ok) why = "ok";
    else if (home.phase == Phase::NotStarted) why = "busy";
    else if (home.moveTimeoutCount) why = "move_timeout";
    else if (home.moveStartFailureCount) why = "start_rejected";
    else if (!why) why = home.success ? "worker_failed" : "terminal";
  }

  bool format(unsigned ch, char* buf, size_t capacity) const {
    if (armed || !why || ch > 1) return false;
    const int n = std::snprintf(buf, capacity,
        "kind=progress;stage=reg_home;ch=%u;ok=%u;phase=%s;why=%s;ms=%lu;"
        "sw0=%u;sw1=%u;on=%u;off=%u;seen=%u;tries=%u;starts=%u;last=%u;en=%u;tmr=%u;edges=%lu",
        ch, unsigned(ok), phase, why, (unsigned long)ms, unsigned(initial), unsigned(level),
        unsigned(assertions), unsigned(releases), unsigned(seen), unsigned(tries), unsigned(starts),
        unsigned(last), unsigned(enabled), unsigned(timer), (unsigned long)edges);
    return n > 0 && static_cast<size_t>(n) < capacity;
  }
};
}
