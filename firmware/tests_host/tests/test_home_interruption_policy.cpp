#include "CppUTest/TestHarness.h"
#include "HomeInterruptionPolicy.h"
#include "RegulatorMotionPolicy.h"

using namespace HomeInterruptionPolicy;

TEST_GROUP(HomeInterruptionPolicyTests) {};

TEST(HomeInterruptionPolicyTests, RegulatorZeroTravelRequiresIdleAndReleasedSwitch) {
  using namespace RegulatorMotion;
  CHECK(stationaryResult(false, false) == Reason::None);
  CHECK(stationaryResult(true, false) == Reason::StartRejected);
  CHECK(stationaryResult(false, true) == Reason::UnexpectedLimit);
}

TEST(HomeInterruptionPolicyTests, RegulatorFiniteMoveRequiresCompleteMatchingTerminalEvidence) {
  using namespace RegulatorMotion;
  CHECK(finiteResult(true, false, 500, 500, 500, 500, 800, 800) == Reason::None);
  CHECK(finiteResult(false, true, 500, 500, 499, 499, 800, 798) == Reason::UnexpectedLimit);
  CHECK(finiteResult(false, false, 500, 500, 500, 500, 800, 800) == Reason::EarlyStop);
  CHECK(finiteResult(true, false, 500, 500, 500, 500, 800, 798) == Reason::EarlyStop);
  CHECK(finiteResult(true, false, 500, 500, 500, 500, 0, 0) == Reason::EarlyStop);
  CHECK(finiteResult(true, false, 500, 499, 499, 499, 800, 800) == Reason::Endpoint);
  CHECK(finiteResult(true, false, 500, 500, 499, 500, 800, 800) == Reason::Endpoint);
  CHECK(finiteResult(true, false, 500, 500, 500, 499, 800, 800) == Reason::Endpoint);
}

TEST(HomeInterruptionPolicyTests, RegulatorDetectsStalledTimerAndCounterAcrossTickRollover) {
  using namespace RegulatorMotion;
  Progress p;
  p.begin(UINT32_MAX - 10u);
  CHECK(p.check(88, true, true, 0, 3000) == Reason::None);
  CHECK(p.check(89, true, true, 0, 3000) == Reason::NoProgress);
  p.begin(100);
  CHECK(p.check(110, true, true, 16, 3000) == Reason::None);
  CHECK(p.check(115, true, false, 18, 3000) == Reason::TimerStopped);
  CHECK(p.check(116, false, false, 18, 3000) == Reason::EarlyStop);
  CHECK(p.check(118, true, true, 1, 3000) == Reason::EarlyStop);
  CHECK(p.check(210, true, true, 16, 3000) == Reason::NoProgress);
}

TEST(HomeInterruptionPolicyTests, IntentionalRegulatorStopStartsFreshWindowAndAllowsSlowRates) {
  using namespace RegulatorMotion;
  Progress p;
  p.begin(10);
  CHECK(p.check(15, true, true, 50, 5000) == Reason::None);
  p.begin(4000);
  CHECK(p.check(4101, true, true, 0, 5) == Reason::None);
  CHECK(p.check(4200, true, true, 2, 5) == Reason::None);
  CHECK(p.check(5010, true, true, 2, 5) == Reason::NoProgress);
}

TEST(HomeInterruptionPolicyTests, RegulatorFaultGoldenStatusAndRetainedReset) {
  using namespace RegulatorMotion;
  Latch l;
  uint8_t wire[WireBytes]{};
  CHECK(!l.pack(wire));
  l.hello(0x12345678, 0);
  l.trip(1, Phase::PreFineRelease, Reason::SwitchNotReleased, 413, 0x22, 412);
  l.trip(0, Phase::Regulation, Reason::EarlyStop, 0, 0, 0);
  CHECK(l.pack(wire));
  const uint8_t expected[] = {1,1,1,5,6,0x22,1, 1,0,0,0, 0x9d,1,0,0, 0x9c,1,0,0,
                              0x78,0x56,0x34,0x12, 0,0,0,0, 0,0,0,0};
  LONGS_EQUAL(sizeof(expected), WireBytes);
  MEMCMP_EQUAL(expected, wire, WireBytes);
  Retained retained{};
  retained.save(l.fault);
  Latch reboot;
  CHECK(retained.load(reboot.fault));
  reboot.state = Latch::State::Blocked;
  reboot.hello(8, 0);
  CHECK(reboot.blocked() && reboot.pack(wire));
  CHECK(wire[6] == 0 && reboot.fault.interrupted == 413 && reboot.fault.lastCompleted == 412);
  CHECK(!reboot.beginRecovery(1, 8, 2, 3));
  retained.interrupted++;
  CHECK(!retained.load(reboot.fault));
  Latch cold;
  cold.hello(1, 17);
  CHECK(cold.blocked() && cold.fault.id == 17 && cold.fault.reason == Reason::InvalidReference);
  CHECK(!cold.currentSession);
}

TEST(HomeInterruptionPolicyTests, RecoveryCommandMustHaveExactControlLayout) {
  using namespace RegulatorMotion;
  uint8_t frame[] = {0x45, 3, 16, 4, 3, 0, 0, 128, 1, 4, 1, 0, 0, 0, 2, 4,
                     0x78, 0x56, 0x34, 0x12, 3, 4, 2, 0, 0, 128};
  CHECK(recoveryFrame(frame, sizeof(frame)));
  CHECK(!recoveryFrame(frame, sizeof(frame) - 1));
  CHECK(!recoveryFrame(frame, sizeof(frame) + 1));
  frame[14] = 1;
  CHECK(!recoveryFrame(frame, sizeof(frame)));
  frame[14] = 2;
  frame[1] = 4;
  CHECK(!recoveryFrame(frame, sizeof(frame)));
}

TEST(HomeInterruptionPolicyTests, OnlyMatchingVerifiedRegulatorRecoveryCanReleaseLatch) {
  using namespace RegulatorMotion;
  Latch l;
  l.hello(11, 0);
  l.trip(0, Phase::SyringeReset, Reason::StartRejected, 15, 6, 14);
  const uint32_t id = l.fault.id;
  CHECK(!l.finishRecovery(true, true));
  l.cleared(false, 1);
  CHECK(!l.beginRecovery(id, 11, 1, 2));
  l.cleared(true, 3);
  CHECK(l.blocked() && !l.beginRecovery(0, 11, 3, 4));
  CHECK(!l.beginRecovery(id + 1, 11, 3, 4));
  CHECK(!l.beginRecovery(id, 11, 1, 4));
  CHECK(!l.beginRecovery(id, 10, 3, 4));
  CHECK(l.beginRecovery(id, 11, 3, 4) && l.blocked());
  l.hello(12, 0);
  CHECK(!l.finishRecovery(true, true));
  CHECK(!l.beginRecovery(id, 12, 3, 4));
  l.cleared(true, 5);
  CHECK(l.beginRecovery(id, 12, 5, 6));
  CHECK(!l.finishRecovery(false, true) && l.blocked());
  l.cleared(true, 7);
  CHECK(!l.beginRecovery(id, 12, 7, 6));
  CHECK(l.beginRecovery(id, 12, 7, 8));
  CHECK(!l.finishRecovery(true, false) && l.blocked());
  l.cleared(true, 9);
  CHECK(l.beginRecovery(id, 12, 9, 10));
  l.trip(1, Phase::FineSeek, Reason::SwitchNotFound, 0, 0, 0);
  CHECK(!l.finishRecovery(true, true));
  CHECK(l.fault.interrupted == 15 && l.fault.lastCompleted == 14);
  l.cleared(true, 11);
  CHECK(l.beginRecovery(id, 12, 11, 12) && l.finishRecovery(true, true) && !l.blocked());
  CHECK(!l.beginRecovery(id, 12, 11, 12));
  l.trip(1, Phase::Regulation, Reason::TimerStopped, 0, 0, 20);
  CHECK(l.fault.id != id && !l.attempt && l.blocked());
}

TEST(HomeInterruptionPolicyTests, CanceledAttemptCanRestartWithNewGeneration) {
  Lifecycle lifecycle{};
  const uint32_t first = begin(lifecycle);
  requestCancel(lifecycle);
  noteOutcome(lifecycle, Outcome::Canceled, first);

  CHECK_TRUE(canRestart(lifecycle));
  const uint32_t second = begin(lifecycle, true);
  CHECK_TRUE(second != first);
  LONGS_EQUAL((int)State::Restarting, (int)lifecycle.state);
}

TEST(HomeInterruptionPolicyTests, StaleOutcomeCannotCompleteRestart) {
  Lifecycle lifecycle{};
  const uint32_t first = begin(lifecycle);
  requestCancel(lifecycle);
  noteOutcome(lifecycle, Outcome::Canceled, first);
  const uint32_t second = begin(lifecycle, true);

  noteOutcome(lifecycle, Outcome::Succeeded, first);
  LONGS_EQUAL((int)State::Restarting, (int)lifecycle.state);
  noteOutcome(lifecycle, Outcome::Succeeded, second);
  LONGS_EQUAL((int)State::Idle, (int)lifecycle.state);
}

TEST(HomeInterruptionPolicyTests, FailureLatchesAndCannotRestart) {
  Lifecycle lifecycle{};
  const uint32_t generation = begin(lifecycle);
  noteOutcome(lifecycle, Outcome::Failed, generation);

  CHECK_TRUE(isFailureLatched(lifecycle));
  CHECK_FALSE(canRestart(lifecycle));
  clear(lifecycle);
  LONGS_EQUAL((int)State::Idle, (int)lifecycle.state);
}

TEST(HomeInterruptionPolicyTests, CompositeRequiresEveryParticipantToSucceed) {
  const Outcome partial[] = {Outcome::Succeeded, Outcome::Canceled};
  const Outcome success[] = {Outcome::Succeeded, Outcome::Succeeded};

  CHECK_FALSE(allSucceeded(partial, 2u));
  CHECK_TRUE(anyCanceled(partial, 2u));
  CHECK_TRUE(allSucceeded(success, 2u));
  CHECK_FALSE(anyFailed(success, 2u));
}

TEST(HomeInterruptionPolicyTests, CompositeFailureIsDetected) {
  const Outcome outcomes[] = {Outcome::Succeeded, Outcome::Failed};
  CHECK_TRUE(anyFailed(outcomes, 2u));
  CHECK_FALSE(allSucceeded(outcomes, 2u));
}
