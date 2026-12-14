#include "CppUTest/TestHarness.h"
#include "DiagnosticResultEmitter.h"
#include "GantryHomeTrace.h"
#include "GantryTestHome.h"
#include "MotionUnitScale.h"
#include "StepperLimitPolicy.h"
#include "StepperProfileMath.h"
#include <cstring>

namespace {
using HomeInterruptionPolicy::Outcome;
struct Home {
  enum class Phase { NotStarted, InitialCheck, InitialRelease, CoarseSeek,
                     Probe, PreFineRelease, FineSeek, FinalBackoff };
  Phase phase = Phase::FineSeek;
  Outcome outcome = Outcome::Failed;
  bool success = false, limitSeen = false, limitAsserted = false;
  int32_t startPositionSteps = 250, endPositionSteps = 0;
  uint32_t coarseAccountedSteps = 0, moveTimeoutCount = 0, moveStartFailureCount = 0;
  uint8_t lastMoveStartStatus = 0;
  GantryHomeTrace::Trace trace{};
};
struct Worker {
  bool active = false;
  HomeInterruptionPolicy::CancellationToken cancelToken{};
  Outcome outcome = Outcome::Succeeded;
};
struct Motor {
  using HomeDiagnosticSnapshot = Home;
  Home saved{};
  Home getLastHomeDiagnosticSnapshot() const { return saved; }
};
struct Rows {
  unsigned count = 0;
  char row[2][211]{};
  void collect(const char* metrics) {
    CHECK(count < 2);
    uint8_t payload[256]{};
    const size_t bytes = DiagnosticResultEmitter::buildResultPayload(
        payload, sizeof(payload), 1, 3, 0, "selftest_progress", true, metrics, 20);
    UNSIGNED_LONGS_EQUAL(25 + std::strlen("selftest_progress") + std::strlen(metrics), bytes);
    std::memcpy(row[count++], metrics, std::strlen(metrics) + 1);
  }
};
}

TEST_GROUP(GantryHomeEvidence) {};

TEST(GantryHomeEvidence, RawAssertionWithoutFineConfirmationIsNotAHome) {
  using namespace MotionLimitDebouncePolicy;
  HardwareState s{};
  s.confirmationCount = 11;  // Earlier successful homes.
  Home h;
  auto& t = h.trace;
  t.begin(3, UINT32_MAX - 9, false, makeSnapshot(s));
  beginHardwareCandidate(s, 100, kHardwareDebounceUs, true);
  CHECK(evaluateHardwareExpiry(s, true, false, 100 + kHardwareDebounceUs,
                               kHardwareDebounceUs, true) == HardwareDecision::Confirmed);
  cancelHardware(s);
  h.limitSeen = t.coarseSeen = true;
  h.coarseAccountedSteps = 362;
  t.move(888, 8000, true, 2010);
  beginHardwareCandidate(s, 25000, kHardwareDebounceUs, true);
  CHECK(evaluateHardwareExpiry(s, false, false, 25000 + kHardwareDebounceUs,
                               kHardwareDebounceUs, true) == HardwareDecision::Rejected);
  h.limitAsserted = true;  // Later raw level alone cannot verify the fine seek.
  CHECK_TRUE(StepperLimitPolicy::homeLimitDetected(false, true));
  CHECK_FALSE(StepperLimitPolicy::fineHomeLimitDetected(true, false, true));
  t.fine(true, false, true);
  t.finish(8010, true, makeSnapshot(s));
  Rows rows;
  CHECK(GantryHomeTrace::report('y', &h, true, false, [&](const char* r){ rows.collect(r); }));
  UNSIGNED_LONGS_EQUAL(2, rows.count);
  STRCMP_CONTAINS("axis=y;ok=0;done=1;phase=fine;why=fine_unconfirmed;ms=8020", rows.row[0]);
  STRCMP_CONTAINS("sw0=0;sw1=1;cand=2;conf=1;rej=1", rows.row[0]);
  STRCMP_CONTAINS("seen=1;raw=1;fs=0;leg_ms=6000", rows.row[0]);
  STRCMP_CONTAINS("coarse=362;cs=1;cr=0;from=888;cmd=8000;toward=1", rows.row[1]);
  t.fine(true, false, false);
  STRCMP_EQUAL("switch_missing", GantryHomeTrace::reason(h, true, false));
}

TEST(GantryHomeEvidence, ReplaysCurrentYTimerFloorForFullFineSeek) {
  // LC-001 at PSC=0. This describes the existing timer mapping, not a
  // recommendation to retain the clamp. Excludes coarse seek and task delays.
  StepperProfileMath::MovePlanInput in{};
  in.timerClockHz = 90000000u;
  in.timerMaxArr = UINT16_MAX;  // TIM7, Y
  in.steps = MotionUnitScale::toNativeStepCycles(GantryTestHome::backoffSteps);
  in.maxSpeedHz = MotionUnitScale::toNativeRate(40000u);
  in.requestedHz = MotionUnitScale::toNativeRate(GantryTestHome::slowHz);
  in.accelStepsPerSec2 = MotionUnitScale::toNativeAcceleration(140000.f);
  const auto release = StepperProfileMath::planMove(in);
  in.steps *= 8;
  const auto fine = StepperProfileMath::planMove(in);
  UNSIGNED_LONGS_EQUAL(UINT16_MAX, release.startArr);
  UNSIGNED_LONGS_EQUAL(UINT16_MAX, release.targetArr);
  UNSIGNED_LONGS_EQUAL(UINT16_MAX, fine.startArr);
  UNSIGNED_LONGS_EQUAL(UINT16_MAX, fine.targetArr);
  const double interval = double(fine.targetArr + 1u) / in.timerClockHz;
  DOUBLES_EQUAL(5.82542, 2 * in.steps * interval, 0.00001);
  DOUBLES_EQUAL(6.5536, (2 * in.steps + 2 * in.steps / 8) * interval, 0.00001);
  in.timerMaxArr = UINT32_MAX;  // TIM2, X
  UNSIGNED_LONGS_EQUAL(89999, StepperProfileMath::planMove(in).targetArr);
}

TEST(GantryHomeEvidence, ReportsReleaseFailureSeparateFromStartAndTimeout) {
  Home h;
  h.phase = Home::Phase::PreFineRelease;
  h.trace.failure = "release_stuck";
  STRCMP_EQUAL("release_stuck", GantryHomeTrace::reason(h, true, false));
  h.moveStartFailureCount = 1;
  STRCMP_EQUAL("start_rejected", GantryHomeTrace::reason(h, true, false));
  h.moveTimeoutCount = 1;
  STRCMP_EQUAL("move_timeout", GantryHomeTrace::reason(h, true, false));
  h.outcome = Outcome::Canceled;
  STRCMP_EQUAL("canceled", GantryHomeTrace::reason(h, true, false));
  STRCMP_EQUAL("wait_timeout", GantryHomeTrace::reason(h, false, true));
  STRCMP_EQUAL("interrupted", GantryHomeTrace::reason(h, false, false));
}

TEST(GantryHomeEvidence, MissingWorkerCannotReuseSuccessfulSettlingHome) {
  Motor m;
  Worker w;
  Home out;
  m.saved.trace.generation = w.cancelToken.generation = 1;
  m.saved.outcome = Outcome::Succeeded;
  m.saved.success = true;
  CHECK_FALSE(GantryHomeTrace::readCompleted(w, 2, m, out));
  ++w.cancelToken.generation;
  CHECK_FALSE(GantryHomeTrace::readCompleted(w, 2, m, out));
  m.saved.trace.generation = 2;
  w.active = true;
  CHECK_FALSE(GantryHomeTrace::readCompleted(w, 2, m, out));
  w.active = false;
  w.outcome = Outcome::Failed;
  CHECK_FALSE(GantryHomeTrace::readCompleted(w, 2, m, out));
  CHECK_FALSE(out.success);
  Rows missing;
  CHECK(GantryHomeTrace::report<Home>('y', nullptr, true, false,
                                     [&](const char* r){ missing.collect(r); }));
  UNSIGNED_LONGS_EQUAL(1, missing.count);
  STRCMP_CONTAINS("axis=y;ok=0;done=1;phase=none;why=no_worker", missing.row[0]);
  w.outcome = Outcome::Succeeded;
  CHECK(GantryHomeTrace::readCompleted(w, 2, m, out));
  CHECK_TRUE(out.success);
  STRCMP_EQUAL("ok", GantryHomeTrace::reason(out, true, true));
  STRCMP_EQUAL("wait_timeout", GantryHomeTrace::reason(out, false, true));
}

TEST(GantryHomeEvidence, BothProgressRowsFitWithoutTruncation) {
  Home h;
  h.phase = Home::Phase::PreFineRelease;
  h.trace.ms = h.trace.candidates = h.trace.confirmed = h.trace.rejected = UINT32_MAX;
  h.trace.legMs = h.trace.targetArr = UINT32_MAX;
  h.coarseAccountedSteps = h.trace.command = h.moveStartFailureCount = UINT32_MAX;
  h.trace.from = h.startPositionSteps = h.endPositionSteps = INT32_MIN;
  h.lastMoveStartStatus = h.trace.terminal = UINT8_MAX;
  Rows rows;
  CHECK(GantryHomeTrace::report('z', &h, true, false, [&](const char* r){ rows.collect(r); }));
  STRCMP_CONTAINS("why=start_rejected;ms=4294967295", rows.row[0]);
  STRCMP_CONTAINS("pos1=-2147483648", rows.row[1]);
  STRCMP_CONTAINS("fail=4294967295;to=0", rows.row[1]);
}
