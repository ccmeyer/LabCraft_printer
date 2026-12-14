#pragma once

#include "HomeInterruptionPolicy.h"
#include "MotionLimitDebouncePolicy.h"
#include <cstdio>
#include <cstdint>

// SixDriver 2019 only. Read existing counters in task context. Never sample
// switches in a new ISR, rearm a limit, or use trace data to start a move.
namespace GantryHomeTrace {
using HomeInterruptionPolicy::Outcome;
using MotionLimitDebouncePolicy::Snapshot;

struct Trace {
  uint32_t generation = 0, ms = 0;
  uint32_t candidates = 0, confirmed = 0, rejected = 0;
  uint32_t command = 0, legMs = 0, targetArr = 0;
  int32_t from = 0;
  bool toward = false, initial = false, finalRaw = false;
  bool coarseRaw = false, coarseSeen = false, fineSeen = false, saturated = false;
  uint8_t terminal = 0;
  const char* failure = nullptr;

  void begin(uint32_t id, uint32_t tick, bool raw, const Snapshot& s) {
    generation = id;
    ms = tick;
    initial = raw;
    candidates = s.candidateCount;
    confirmed = s.confirmationCount;
    rejected = s.rejectionCount;
  }
  void move(int32_t pos, uint32_t steps, bool approach, uint32_t tick) {
    from = pos;
    command = steps;
    toward = approach;
    legMs = tick;
  }
  void fine(bool completed, bool seen, bool raw) {
    fineSeen = seen;
    if (completed && !seen) failure = raw ? "fine_unconfirmed" : "switch_missing";
  }
  void finish(uint32_t tick, bool raw, const Snapshot& s) {
    ms = tick - ms;
    if (command) legMs = tick - legMs;
    finalRaw = raw;
    candidates = s.candidateCount - candidates;
    confirmed = s.confirmationCount - confirmed;
    rejected = s.rejectionCount - rejected;
    saturated = s.saturationFlags != 0;
  }
};

template<class Worker, class Stepper>
bool readCompleted(const Worker& worker, uint32_t expected, const Stepper& stepper,
                   typename Stepper::HomeDiagnosticSnapshot& out) {
  if (worker.active || worker.cancelToken.generation != expected) return false;
  const auto snapshot = stepper.getLastHomeDiagnosticSnapshot();
  if (snapshot.trace.generation != expected || snapshot.outcome != worker.outcome) return false;
  out = snapshot;
  return true;
}

template<class Home>
const char* phaseName(const Home& h) {
  using Phase = typename Home::Phase;
  switch (h.phase) {
    case Phase::InitialCheck: return "check";
    case Phase::InitialRelease: return "release";
    case Phase::CoarseSeek: return "coarse";
    case Phase::Probe: return "probe";
    case Phase::PreFineRelease: return "pre_fine";
    case Phase::FineSeek: return "fine";
    case Phase::FinalBackoff: return "backoff";
    default: return "none";
  }
}

// done is captured before cancellation. A missing or still-running worker
// must never inherit the successful snapshot from the previous home.
template<class Home>
const char* reason(const Home& h, bool done, bool expired) {
  if (!done) return expired ? "wait_timeout" : "interrupted";
  if (h.outcome == Outcome::Canceled) return "canceled";
  if (h.success) return "ok";
  if (h.phase == Home::Phase::NotStarted) return "busy";
  if (h.moveTimeoutCount) return "move_timeout";
  if (h.moveStartFailureCount) return "start_rejected";
  return h.trace.failure ? h.trace.failure : "terminal";
}

// A non-null snapshot is an inactive worker from this dispatch. Keep each
// row within the existing selftest_progress TLV budget, even at counter wrap.
template<class Home, class Send>
bool report(char axis, const Home* h, bool done, bool expired, Send send) {
  char row[211];
  if (!h) {
    const int n = std::snprintf(row, sizeof(row),
        "kind=progress;stage=gantry_home;axis=%c;ok=0;done=%u;phase=none;why=%s",
        axis, unsigned(done), done ? "no_worker" : expired ? "wait_timeout" : "interrupted");
    if (n <= 0 || size_t(n) >= sizeof(row)) return false;
    send(row);
    return true;
  }
  const auto& t = h->trace;
  int n = std::snprintf(row, sizeof(row),
      "kind=progress;stage=gantry_home;axis=%c;ok=%u;done=%u;phase=%s;why=%s;ms=%lu;"
      "sw0=%u;sw1=%u;cand=%lu;conf=%lu;rej=%lu;sat=%u;seen=%u;raw=%u;fs=%u;leg_ms=%lu",
      axis, unsigned(done && h->success), unsigned(done), phaseName(*h), reason(*h, done, expired),
      (unsigned long)t.ms, unsigned(t.initial), unsigned(t.finalRaw), (unsigned long)t.candidates,
      (unsigned long)t.confirmed, (unsigned long)t.rejected, unsigned(t.saturated),
      unsigned(h->limitSeen), unsigned(h->limitAsserted), unsigned(t.fineSeen), (unsigned long)t.legMs);
  if (n <= 0 || size_t(n) >= sizeof(row)) return false;
  send(row);
  n = std::snprintf(row, sizeof(row),
      "kind=progress;stage=gantry_move;axis=%c;pos0=%ld;pos1=%ld;coarse=%lu;cs=%u;cr=%u;"
      "from=%ld;cmd=%lu;toward=%u;start=%u;term=%u;fail=%lu;to=%lu;arr=%lu",
      axis, (long)h->startPositionSteps, (long)h->endPositionSteps,
      (unsigned long)h->coarseAccountedSteps, unsigned(t.coarseSeen), unsigned(t.coarseRaw),
      (long)t.from, (unsigned long)t.command, unsigned(t.toward),
      unsigned(h->lastMoveStartStatus), unsigned(t.terminal),
      (unsigned long)h->moveStartFailureCount, (unsigned long)h->moveTimeoutCount, (unsigned long)t.targetArr);
  if (n <= 0 || size_t(n) >= sizeof(row)) return false;
  send(row);
  return true;
}
}  // namespace GantryHomeTrace
