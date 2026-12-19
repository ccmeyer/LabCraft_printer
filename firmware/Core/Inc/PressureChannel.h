#pragma once

#include "PressureRegulatorMath.h"
#include "PressureQualificationMath.h"

// Derive limits for this conversion only. Never leave a diagnostic override
// installed after interruption. Keep normal slew, high rail and status checks.
inline PressureRegulatorMath::ValidationConfig pressureValidation(
    uint8_t port, bool vacuumMode, bool active, bool blocked) {
  PressureRegulatorMath::ValidationConfig cfg{};
  if (port == 1 && vacuumMode && active && !blocked) {
    // Existing vacuum fixture envelope. Commanded targets still stop at -1 psi.
    cfg.minRaw = PressureQualificationMath::pressureRawFromSignedPsiMilli(-1600);
  }
  return cfg;
}

// Per physical sensor. All times use the same unsigned HAL millisecond clock.
struct PressureControlSample {
  // Two nominal 10 ms visits per port on the dual-channel board.
  static constexpr uint32_t MaxPulseAgeMs = 20u;
  uint16_t raw = 0, avg = 0, previousRaw = 0;
  uint16_t incomingRaw = 0;  // Unfiltered conversion, zero if no frame arrived.
  uint8_t validRun = 0;
  uint32_t tickMs = 0;  // Last current, plausible measurement.
  uint32_t continuity = 0;  // Separates ready decisions across failures or silence.
  bool valid = false, lastReadRejected = false;
  PressureRegulatorMath::PressureRejectReason rejectReason = PressureRegulatorMath::PressureRejectReason::None;
  uint32_t rejectCount = 0, railRejectCount = 0, spikeRejectCount = 0;

  bool freshAt(uint32_t now) const {
    return valid && now - tickMs <= MaxPulseAgeMs;
  }
};

class PressureChannel {
public:
  using Reason = PressureRegulatorMath::PressureRejectReason;
  PressureControlSample sample{};

  void reject(Reason reason, uint16_t incoming = 0) {
    if (sample.valid) ++sample.continuity;
    sample.incomingRaw = incoming;
    sample.previousRaw = sample.raw;
    sample.validRun = 0;
    sample.valid = false;
    sample.lastReadRejected = true;
    sample.rejectReason = reason;
    ++sample.rejectCount;
  }

  // ELVH D31:D30 == 00 identifies a new conversion. An unsuccessful
  // transaction has no frame, regardless of what is in the receive buffer.
  bool observe(bool received, uint16_t word, uint32_t now,
               const PressureRegulatorMath::ValidationConfig& cfg, bool ventOpening = false) {
    if (!received || (word >> 14) != 0u) {
      reject(received ? Reason::SensorStatus : Reason::Acquisition, received ? word : 0);
      return false;
    }
    sample.incomingRaw = word;
    // A commanded positive-pressure vent can fall by more than the normal
    // slew limit in one conversion. Never waive status, rails, upward spikes,
    // stale history or a drop below the qualified ambient envelope.
    const bool falling = ventOpening && sample.freshAt(now) && sample.raw > 1725u &&
                         word >= 1550u && word < sample.raw;
    const auto v = PressureRegulatorMath::validatePressureSample(falling ? 0u : sample.raw, word, streak, cfg);
    sample.previousRaw = sample.raw;
    streak = v.accept ? 0u : static_cast<uint8_t>(streak + 1u);
    if (v.reason == Reason::None && v.accept) {
      if (sample.valid && !sample.freshAt(now)) ++sample.continuity;
      if (!sample.freshAt(now)) sample.validRun = 0;
      if (sample.validRun != UINT8_MAX) ++sample.validRun;
      sample.tickMs = now;
      sample.valid = true;
      sample.lastReadRejected = false;
      sample.rejectReason = Reason::None;
    } else {
      // The existing filter can rebase after repeated spikes or rails.
      // Retain that behavior for regulation and overpressure monitoring.
      reject(v.reason, word);
      if (v.reason == Reason::Spike) ++sample.spikeRejectCount;
      else ++sample.railRejectCount;
    }
    sample.raw = v.committedRaw;
    total -= readings[index];
    readings[index] = sample.raw;
    total += sample.raw;
    index = (index + 1u) % Window;
    sample.avg = static_cast<uint16_t>(total / Window);
    return true;
  }

private:
  static constexpr unsigned Window = 5;
  uint16_t readings[Window]{};
  uint32_t total = 0;
  unsigned index = 0;
  uint8_t streak = 0;
};

struct PressurePulseReadiness {
  uint8_t count = 0;
  uint32_t tick = 0, continuity = 0;

  bool update(const PressureControlSample& sample, uint32_t now, bool inBand, uint8_t required) {
    if (continuity != sample.continuity) count = 0;
    continuity = sample.continuity;
    if (!sample.freshAt(now) || !inBand) {
      count = 0;
      return false;
    }
    if ((count == 0 || tick != sample.tickMs) && count < UINT8_MAX) ++count;
    tick = sample.tickMs;
    return qualifiedFor(sample, now, required);
  }

  bool qualifiedFor(const PressureControlSample& sample, uint32_t now, uint8_t required) const {
    return sample.freshAt(now) && sample.continuity == continuity && count != 0 && count >= required;
  }
};

// The caller holds the critical section through both admission and timer start.
template <typename Eligible, typename Start>
bool startEligiblePressurePulses(bool print, bool refuel, Eligible eligible, Start start) {
  if ((!print && !refuel) || (print && !eligible(0u)) || (refuel && !eligible(1u))) return false;
  return (!print || start(0u)) && (!refuel || start(1u));
}
