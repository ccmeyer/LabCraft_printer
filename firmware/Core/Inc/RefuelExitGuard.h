#pragma once

#include "PressureChannel.h"

// Single R sensor producer. All calls are made under the sensor publication
// lock. Keep acquisition ownership even outside EXIT so a transfer already
// in progress cannot count toward a new request or span the mode switch.
struct RefuelExitGuard {
  enum class Phase : uint8_t { Off, Ordinary, Approach, Reset, Settling };
  Phase phase = Phase::Off;
  uint32_t session = 0, sequence = 0;
  bool factory = false;
  bool busy = false;
  uint32_t serial = 0;

  void startRead() {
    busy = true;
    ++serial;
  }

  bool approaching() const { return phase == Phase::Approach; }
  bool monitored() const { return approaching() || phase == Phase::Reset || phase == Phase::Settling; }

  void begin(bool vacuum, bool diagnostic, uint32_t owner, uint32_t cmd,
             const PressureControlSample& sample, uint32_t now) {
    session = owner;
    sequence = cmd;
    factory = diagnostic;
    phase = vacuum ? Phase::Approach : Phase::Ordinary;
    boundary = serial;
    pair = {};
    started = now;
    validEntry = sample.freshAt(now);
    continuity = sample.continuity;
    rejects = sample.rejectCount;
    normalSeen = postClose = false;
  }

  bool firstNormal() const { return normalSeen; }
  bool healthy(const PressureControlSample& s, uint32_t now) const {
    return validEntry && s.freshAt(now) && s.continuity == continuity && s.rejectCount == rejects;
  }

  void finishRead(const PressureControlSample& s, bool inBand) {
    busy = false;
    if (approaching()) {
      // A valid excursion can occur entirely between two regulator polls.
      // Never let a repeated tick or an older in-flight read extend the run.
      const bool qualifies = serial != boundary && inBand &&
          (!pair.count || pair.tick != s.tickMs);
      pair.update(s, s.tickMs, qualifies, 2);
    } else if (phase == Phase::Reset || phase == Phase::Settling) {
      // Any rejected first read permanently fails healthy() for this EXIT.
      normalSeen = normalSeen || s.valid;
      if (phase == Phase::Settling && serial != boundary) postClose = s.valid;
    }
  }

  bool expired(uint32_t now) const { return now - started >= 12000u; }

  bool handoff(const PressureControlSample& s, uint32_t now) {
    if (!approaching() || busy || expired(now) || !healthy(s, now) ||
        pair.tick != s.tickMs || !pair.qualifiedFor(s, now, 2)) return false;
    phase = Phase::Reset;
    return true;
  }

  void closed() {
    phase = Phase::Settling;
    boundary = serial;
  }

  bool readyToPublish(const PressureControlSample& s, uint32_t now) const {
    // The approach shares the existing restore budget. Elapsed time never
    // authorizes interrupting a protected move or publishing a late target.
    return phase == Phase::Settling && !busy && normalSeen && postClose &&
           now - started < 36000u && healthy(s, now);
  }

private:
  uint32_t boundary = 0, started = 0, continuity = 0, rejects = 0;
  PressurePulseReadiness pair{};
  bool validEntry = false, normalSeen = false, postClose = false;
};
