#pragma once

#include <cstdint>
#include <cstdio>

// Attended 2097 only. One sample per master STEP event, not per GPIO
// pin. A diagonal may change both pins on the same timer update.
namespace XyStepTiming {
struct Phase {
  uint32_t edges = 0, intervals = 0, ticks = 0, cycles = 0;
  uint32_t shortest = UINT32_MAX, longest = 0;
  uint32_t irqs = 0, irqTotal = 0, irqPeak = 0;
  uint32_t restarts = 0, first = 0, last = 0;
  uint32_t cntMin = UINT32_MAX, cntMax = 0;
};

// Match the existing TIM2 instrumentation's local optimization in Debug.
#if defined(__GNUC__) && !defined(UNIT_TEST)
#pragma GCC push_options
#pragma GCC optimize("O2")
#endif
struct Capture {
  Phase phases[3]{};
  uint32_t edges = 0, previous = 0;
  uint8_t current = 3;
  bool invalid = false;

  void add(uint32_t& sum, uint32_t value) {
    sum += value;
    if (sum < value) invalid = true;
  }

  // Called only after the existing scheduling decision. Attribute an
  // interval to the arriving edge and a restart to its deciding edge.
  void edge(uint8_t phase, uint32_t cycle, uint32_t arr, uint32_t cnt, bool restart, bool terminal) {
    if (phase >= 3 || current != 3 || arr == UINT32_MAX) {
      invalid = true;
      return;
    }
    Phase& p = phases[phase];
    ++p.edges;
    if (++edges > 1) {
      const uint32_t elapsed = cycle - previous;  // DWT wrap is intentional.
      if (!elapsed) invalid = true;
      ++p.intervals;
      add(p.ticks, arr + 1);
      add(p.cycles, elapsed);
      if (elapsed < p.shortest) p.shortest = elapsed;
      if (elapsed > p.longest) p.longest = elapsed;
    }
    previous = cycle;
    if (restart) {
      if (!p.restarts++) p.first = edges;
      p.last = edges;
    }
    // Terminal shutdown is reported separately, never averaged into running cost.
    if (!terminal) {
      if (cnt < p.cntMin) p.cntMin = cnt;
      if (cnt > p.cntMax) p.cntMax = cnt;
      current = phase;
    }
  }

  void irqExit(uint32_t cycles) {
    if (current == 3) return;
    Phase& p = phases[current];
    ++p.irqs;
    add(p.irqTotal, cycles);
    if (cycles > p.irqPeak) p.irqPeak = cycles;
    current = 3;
  }

  bool complete(uint32_t accel, uint32_t cruise, uint32_t decel, uint32_t restarts) const {
    if (invalid || current != 3 || edges != accel + cruise + decel) return false;
    const uint32_t counts[] = {accel, cruise, decel};
    for (unsigned i = 0; i < 3; ++i) {
      const Phase& p = phases[i];
      if (counts[i] < 2 || p.edges != counts[i] || p.intervals != counts[i] - (i == 0) ||
          p.irqs != counts[i] - (i == 2) || !p.irqTotal || !p.ticks) return false;
    }
    return restarts == phases[0].restarts + phases[1].restarts + phases[2].restarts;
  }
};
#if defined(__GNUC__) && !defined(UNIT_TEST)
#pragma GCC pop_options
#endif

// Task context only. Keep a full row within the existing result frame.
inline int format(char* out, size_t length, unsigned leg, unsigned phase, const Phase& p) {
  return std::snprintf(out, length,
      "leg=%u;p=%u;n=%u;ticks=%u;cy=%u;lo=%u;hi=%u;irq=%u;sum=%u;max=%u;r=%u;first=%u;last=%u;cmin=%u;cmax=%u",
      leg, phase, unsigned(p.intervals), unsigned(p.ticks), unsigned(p.cycles),
      unsigned(p.shortest), unsigned(p.longest), unsigned(p.irqs), unsigned(p.irqTotal),
      unsigned(p.irqPeak), unsigned(p.restarts), unsigned(p.first), unsigned(p.last),
      unsigned(p.cntMin), unsigned(p.cntMax));
}
}  // namespace XyStepTiming
