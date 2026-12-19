#pragma once

#include <cstdint>

// Limit size optimization to portable decisions and record packing. Leave
// the timer driver and interrupt handlers at the normal Debug settings.
#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize ("Os")
#endif

// Evidence is controller-generated STEP transitions, never shaft feedback.
namespace RegulatorMotion {

// Sample under the timer-start lock, after any blocking release checks.
inline bool mayArmTimer(bool stopped, bool canceled, bool blocked, bool recoveryHome) {
  return !stopped && !canceled && (!blocked || recoveryHome);
}

enum class Phase : uint8_t {
  None, InitialCheck, InitialRelease, CoarseSeek, Probe, PreFineRelease,
  FineSeek, FinalBackoff, SyringeReset, VacuumPrep, Regulation
};

enum class Reason : uint8_t {
  None, StartRejected, Timeout, EarlyStop, Endpoint, SwitchNotFound,
  SwitchNotReleased, TimerStopped, NoProgress, UnexpectedLimit, InvalidReference,
  // Append-only v1 reason byte. These values apply to Regulation on P/R.
  PressureInvalid = 11, PressureStale = 12, PressureFlat = 13, PressureWrongWay = 14,
  PressureTimeout = 15, PressureTravel = 16, PressureVent = 17, PressureSafety = 18,
  PressureRepeatedHome = 19, PressureUnavailable = 20
};

struct Progress {
  uint32_t lastChangeMs = 0;
  uint32_t edges = 0;

  void begin(uint32_t now) {
    lastChangeMs = now;
    edges = 0;
  }

  Reason check(uint32_t now, bool running, bool timerActive, uint32_t generated,
               uint32_t logicalHz) {
    if (!running) return Reason::EarlyStop;
    if (!timerActive) return Reason::TimerStopped;
    if (generated < edges) return Reason::EarlyStop;
    if (generated != edges) {
      edges = generated;
      lastChangeMs = now;
    }
    // Allow 100 ms (20 control periods) or four requested logical step
    // intervals for unusually slow moves. A tick rollover is harmless.
    const uint32_t period = 999u / (logicalHz ? logicalHz : 1u) + 1u;
    const uint32_t window = period > 25u ? period * 4u : 100u;
    return uint32_t(now - lastChangeMs) >= window ? Reason::NoProgress : Reason::None;
  }
};

inline Reason stationaryResult(bool busy, bool homeAsserted) {
  if (busy) return Reason::StartRejected;
  return homeAsserted ? Reason::UnexpectedLimit : Reason::None;
}

inline bool allEdgesGenerated(uint32_t requested, uint32_t generated) {
  return requested && requested == generated;
}

inline Reason finiteResult(bool completed, bool limitStopped, int32_t requestedTarget,
                           int32_t target, int32_t endpoint, int32_t position,
                           uint32_t requestedEdges, uint32_t emittedEdges) {
  if (limitStopped) return Reason::UnexpectedLimit;
  if (!completed || !allEdgesGenerated(requestedEdges, emittedEdges)) return Reason::EarlyStop;
  if (target != requestedTarget || endpoint != target || position != target) return Reason::Endpoint;
  return Reason::None;
}

struct Fault {
  uint32_t id = 0;
  uint32_t interrupted = 0;
  uint32_t lastCompleted = 0;
  uint8_t opcode = 0;
  uint8_t channel = 0;
  Phase phase = Phase::None;
  Reason reason = Reason::None;
};

// Uninitialized SRAM survives many resets but is not durable storage. Keep
// only the fault here, never a session, clear receipt or recovery permission.
struct Retained {
  uint32_t marker, id, interrupted, completed, detail, check;
  static constexpr uint32_t Magic = 0x52474631u;
  void save(const Fault& f) volatile {
    marker = 0;
    id = f.id;
    interrupted = f.interrupted;
    completed = f.lastCompleted;
    detail = f.channel | (uint32_t(f.phase) << 8) | (uint32_t(f.reason) << 16) |
             (uint32_t(f.opcode) << 24);
    check = ~(id ^ interrupted ^ completed ^ detail);
    marker = Magic;
  }
  bool load(Fault& f) const volatile {
    if (marker != Magic || !id || check != ~(id ^ interrupted ^ completed ^ detail)) return false;
    f = Fault{id, interrupted, completed, uint8_t(detail >> 24), uint8_t(detail),
              Phase(uint8_t(detail >> 8)), Reason(uint8_t(detail >> 16))};
    return true;
  }
};

constexpr uint32_t HelloV1 = 0x52454701u;
constexpr uint8_t WireBytes = 31;
constexpr uint8_t Recover = 0x45;

// The recovery command is a control frame, never a queued motion command.
// Accept the exact SEQ32, P1, P2, P3 layout only, including their order.
inline bool recoveryFrame(const uint8_t* p, uint8_t len) {
  return len == 26 && p[0] == Recover && p[1] == p[4] &&
      p[2] == 0x10 && p[3] == 4 && p[8] == 1 && p[9] == 4 &&
      p[14] == 2 && p[15] == 4 && p[20] == 3 && p[21] == 4;
}

// The interrupted command belongs to the session where the fault occurred.
// HELLO and CLEAR can change transport counters without changing this record.
struct Latch {
  enum class State : uint8_t { Idle, Blocked, Cleared, Recovering };
  volatile State state = State::Idle;
  Fault fault{};
  uint32_t session = 0;
  uint32_t clearSeq = 0;
  uint32_t attempt = 0;
  bool currentSession = false;

  bool blocked() const { return state != State::Idle; }
  void trip(uint8_t channel, Phase phase, Reason reason, uint32_t seq,
            uint8_t opcode, uint32_t completed) {
    if (!blocked()) {
      fault = Fault{fault.id == UINT32_MAX ? 1u : fault.id + 1u, seq,
                    completed, opcode, channel, phase, reason};
      currentSession = true;
      attempt = 0;
    }
    clearSeq = 0;
    state = State::Blocked;
  }
  void invalidate() {
    if (blocked()) {
      state = State::Blocked;
      clearSeq = 0;
    }
  }
  void hello(uint32_t nonce, uint32_t rememberedId) {
    invalidate();
    currentSession = false;
    session = nonce;
    clearSeq = attempt = 0;
    if (!blocked() && nonce && rememberedId) {
      fault = Fault{rememberedId, 0, 0, 0, 2, Phase::InitialCheck, Reason::InvalidReference};
      state = State::Blocked;
    }
  }
  void cleared(bool settled, uint32_t receipt) {
    if (!blocked()) return;
    clearSeq = settled && session ? receipt : 0u;
    state = clearSeq ? State::Cleared : State::Blocked;
  }
  bool beginRecovery(uint32_t id, uint32_t nonce, uint32_t receipt, uint32_t request) {
    if (state != State::Cleared || !id || id != fault.id || !session || nonce != session ||
        !clearSeq || receipt != clearSeq || !request || request == attempt || request == receipt) return false;
    attempt = request;
    state = State::Recovering;
    return true;
  }
  bool finishRecovery(bool referenced, bool idle) {
    if (state != State::Recovering) return false;
    if (referenced && idle) state = State::Idle;
    else invalidate();
    return !blocked();
  }
  bool pack(uint8_t (&out)[WireBytes]) const {
    if (!session) return false;
    const Fault f = blocked() || attempt ? fault : Fault{};
    out[0] = 1;
    out[1] = uint8_t(state);
    out[2] = f.channel;
    out[3] = uint8_t(f.phase);
    out[4] = uint8_t(f.reason);
    out[5] = f.opcode;
    out[6] = f.id && currentSession;
    unsigned offset = 7;
    const uint32_t fields[] = {f.id, f.interrupted, f.lastCompleted, session, clearSeq, attempt};
    for (auto field : fields) {
      for (unsigned i = 0; i < 4; ++i) out[offset++] = uint8_t(field >> (8u * i));
    }
    return true;
  }
};

} // namespace RegulatorMotion

#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC pop_options
#endif
