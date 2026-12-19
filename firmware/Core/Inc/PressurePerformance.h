#pragma once

#include <cstdint>

#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize ("Os")
#endif

// Offline-testable accumulator. No hardware, allocation, formatting or blocking.
namespace PressurePerformance {
enum Error : uint32_t {
  Saturated = 1, Clock = 2, StackInventory = 4, InFlight = 8, Interrupted = 16
};
enum Interval : uint8_t {
  LoopP, LoopR, FreshP, FreshR, Dispatch, AckWait, StatusTx, StatusGap,
  PulseP, PulseR, PhaseGap, IntervalCount
};
enum Section : uint8_t {
  Sample, Target, Response, Quiet, Recovery, Admission, Arm, SectionCount
};
enum Hold : uint8_t {
  Invalid, Stale, Safety, Inactive, Vent, Settling, Pressure, HoldCount
};

struct Stamp {
  uint32_t us, ms;
};

// The 1 MHz counter wraps in ~71 minutes. Use unsigned deltas on both clocks
// and discard ambiguous intervals (including a halted or reset timer).
inline bool elapsed(Stamp first, Stamp last, uint32_t& us) {
  const uint32_t ms = last.ms - first.ms;
  us = last.us - first.us;
  if (ms > 4000000u) return false;
  const uint32_t coarse = ms * 1000u;
  return (coarse > us ? coarse - us : us - coarse) <= 2000u;
}

struct Summary {
  uint32_t count, low, high;
  uint64_t sum;

  bool add(uint32_t us) {
    if (count == UINT32_MAX) return false;
    if (!count || us < low) low = us;
    if (us > high) high = us;
    ++count;
    sum += us; // At most UINT32_MAX samples of at most UINT32_MAX.
    return true;
  }
  uint32_t mean() const { return count ? uint32_t(sum / count) : 0; }
  uint32_t fraction() const { return count ? uint32_t((sum % count) * 1000u / count) : 0; }
};

struct Distribution {
  Summary stats;
  uint32_t bins[6]; // <=1, <=5, <=10, <=20, <=50, >50 ms
  bool add(uint32_t us) {
    if (!stats.add(us)) return false;
    ++bins[(us > 1000u) + (us > 5000u) + (us > 10000u) +
           (us > 20000u) + (us > 50000u)];
    return true;
  }
};

struct Previous {
  Stamp at;
  bool known;
};

struct Measurements {
  uint32_t errors;
  Distribution times[IntervalCount];
  Previous previous[IntervalCount];
  Summary critical[SectionCount], overhead;
  uint32_t attempts[2], sent[2], rejected[2], starts[2], denied[2][HoldCount];
  uint32_t pending;
  bool statusPaused;

  void increment(uint32_t& n) {
    if (n == UINT32_MAX) errors |= Saturated;
    else ++n;
  }
  void duration(unsigned metric, Stamp first, Stamp last) {
    uint32_t us;
    if (!elapsed(first, last, us)) errors |= Clock;
    else if (!times[metric].add(us)) errors |= Saturated;
  }
  void gap(unsigned metric, Stamp now) {
    auto& prev = previous[metric];
    if (prev.known) duration(metric, prev.at, now);
    prev = {now, true};
  }
  void newTrain() {
    previous[PulseP].known = previous[PulseR].known = previous[PhaseGap].known = false;
  }
  void pulse(unsigned port, Stamp at) {
    increment(starts[port]);
    gap(PulseP + port, at);
    gap(PhaseGap, at);
  }
  void sensor(unsigned port, bool accepted, Stamp at) {
    if (accepted) gap(FreshP + port, at);
    else increment(rejected[port]);
  }
  void attempt(unsigned chunk) {
    if (pending) errors |= InFlight; // Status is a single synchronous producer.
    increment(attempts[chunk]);
    pending |= 1u << chunk;
  }
  void setStatusPaused(bool paused) {
    statusPaused = paused;
    if (paused) previous[StatusGap].known = false;
  }
  void result(unsigned chunk, bool ok, Stamp start, Stamp end) {
    if (!(pending & (1u << chunk))) { errors |= InFlight; return; }
    pending &= ~(1u << chunk);
    duration(StatusTx, start, end);
    if (ok) {
      increment(sent[chunk]);
      if (!statusPaused) gap(StatusGap, end);
    }
  }
  void finish() {
    if (pending) errors |= InFlight;
  }
};

static_assert(sizeof(Measurements) <= 1152, "Review measurement RAM budget");

inline Hold reason(bool valid, bool fresh, bool safety, bool inactive, bool vent, bool settling) {
  return safety ? Safety : inactive ? Inactive : vent ? Vent : !valid ? Invalid :
         !fresh ? Stale : settling ? Settling : Pressure;
}

} // namespace PressurePerformance

#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC pop_options
#endif
