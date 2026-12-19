#pragma once

#include <cstdint>

// Only the printer task advances these counters. One in-progress record,
// one terminal snapshot. Dual-port DISPENSE only. No work in a timer ISR.
struct DispenseReceipt {
  enum Phase : uint8_t { Boundary = 0x10, Printing, Between, Refueling };
  enum Reason : uint8_t { Running, Complete, Cancelled, Regulator, Timer, Gate, Rejected };

  uint32_t session = 0;
  uint32_t sequence = 0;
  uint16_t requested = 0;
  uint16_t printStarts = 0;
  uint16_t printDone = 0;
  uint16_t refuelStarts = 0;
  uint16_t refuelDone = 0;
  Phase phase = Boundary;
  Reason reason = Running;

  static DispenseReceipt begin(uint32_t owner, uint32_t seq, uint16_t count) {
    DispenseReceipt result{};
    result.session = owner;
    result.sequence = seq;
    result.requested = count;
    return result;
  }

  void started(bool print) {
    if (print) { ++printStarts; phase = Printing; }
    else { ++refuelStarts; phase = Refueling; }
  }

  void verified(bool print) {
    if (print) { ++printDone; phase = Between; }
    else { ++refuelDone; phase = Boundary; }
  }

  bool full() const {
    return requested && phase == Boundary && printStarts == requested &&
        printDone == requested && refuelStarts == requested && refuelDone == requested;
  }

  void finish(Reason why) {
    reason = why == Complete && !full() ? Cancelled : why;
  }

  bool canRetire(uint32_t owner, uint32_t seq, uint16_t count) const {
    return matches(owner, seq) && requested == count && reason == Complete && full();
  }

  bool matches(uint32_t owner, uint32_t seq) const {
    return owner && session == owner && sequence == seq && reason != Running;
  }
};

// STM32 and the Windows host are little endian. No padding is transmitted.
static_assert(sizeof(DispenseReceipt) == 20, "Dispense v1 wire size");
