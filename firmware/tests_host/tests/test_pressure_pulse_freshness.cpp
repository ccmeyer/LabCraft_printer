#include "CppUTest/TestHarness.h"
#include "PressureChannel.h"
#include "PressureResponsePolicy.h"
#include "FaultLine.h"
#include "PressureFreshnessProbe.h"
#include "PressureCadence.h"
#include "PressureQualification.h"
#include "PressurePerformance.h"
#include "DiagnosticSnapshot.h"
#include "PressureRejection.h"
#include "DiagnosticResultEmitter.h"
#include <initializer_list>

#include "PressureLimitTrial.h"

TEST_GROUP(PressureResponse) {};

TEST(PressureResponse, DiagnosticResetOnlyMovesTheWindow) {
  using namespace PressurePerformance;
  Measurements m{};
  SnapshotWindow window{};
  DiagnosticSnapshot s{};
  m.errors = Interrupted;
  m.pulse(0, {100, 1});
  m.pulse(0, {200, 1});
  m.rejected[1] = 2;
  m.sent[0] = 10;
  s.take(m, window, 18, 41, true);
  CHECK_EQUAL(0, s.delta.starts[0]);
  CHECK_EQUAL(0, s.delta.samples[PulseP]);
  CHECK_EQUAL(18, window.since);
  CHECK_EQUAL(41, window.sequence);
  m.pulse(0, {250, 1});
  m.rejected[1]++;
  m.sent[0]++;
  CHECK_EQUAL(2, s.total.starts[0]);
  s.take(m, window, 22, 42, false);
  CHECK_EQUAL(1, s.delta.starts[0]);
  CHECK_EQUAL(1, s.delta.rejected[1]);
  CHECK_EQUAL(1, s.delta.sent[0]);
  CHECK_EQUAL(1, s.delta.samples[PulseP]);
  CHECK_EQUAL(100, s.maximum[PulseP]);
  CHECK_EQUAL(3, m.starts[0]);
  CHECK_EQUAL(2, m.times[PulseP].stats.count);
  CHECK_EQUAL(Interrupted, m.errors);
  CHECK_EQUAL(Interrupted, s.flags);
  CHECK_EQUAL(41, window.sequence);
}

TEST(PressureResponse, DiagnosticReportNeverWaitsOrOutlivesItsBudget) {
  using namespace PressurePerformance;
  SnapshotDrain d{};
  CHECK_FALSE(d.active);
  d.start(UINT32_MAX - 9);
  CHECK_FALSE(d.ready(10, false, false));
  CHECK_TRUE(d.ready(12, true, false));
  CHECK_FALSE(d.ready(1490, true, false));
  CHECK_FALSE(d.active);
  d.start(30);
  CHECK_FALSE(d.ready(31, true, true));
  CHECK_FALSE(d.ready(32, true, false));
}

TEST(PressureResponse, FirstRejectedConversionSurvivesLaterFailuresAndTimerWrap) {
  using namespace PressurePerformance;
  Measurements m{};
  PressureChannel channel{};
  FirstRejection first{};
  const auto cfg = pressureValidation(0, false, true, false);
  CHECK(channel.observe(true, 1700, 2, cfg));
  first.observe(m, 0, {8, 2}, 0, channel.sample, false, 0, 0, true);
  CHECK_EQUAL(0, first.reason);
  m.starts[0] = 7;
  m.starts[1] = 6;
  CHECK(channel.observe(true, 2250, 12, cfg));
  CHECK(!channel.sample.valid);
  first.observe(m, UINT32_MAX - 3u, {11, 12}, 0, channel.sample, false, 0, 0, true);
  channel.reject(PressureChannel::Reason::Acquisition);
  m.starts[1] = 7;
  first.observe(m, 0, {99, 32}, 1, channel.sample, true, 3, 4, false);
  CHECK_EQUAL(3, first.reason);
  CHECK_EQUAL(2250, first.incoming);
  CHECK_EQUAL(1700, first.previous);
  CHECK_EQUAL(16u, first.elapsedMs);
  CHECK_EQUAL(11u, first.timerUs);
  CHECK_EQUAL(0, first.port);
  CHECK(first.active && !first.selectFailed);
  CHECK_EQUAL(7u, first.starts[0]);
  CHECK_EQUAL(6u, first.starts[1]);
  CHECK_EQUAL(0, first.halStatus);
  CHECK_EQUAL(0u, first.halError);
}

TEST(PressureResponse, PreserveSelectionReadAndSensorStatusEvidenceAcrossSessions) {
  using namespace PressurePerformance;
  Measurements m{};
  FirstRejection first{};
  PressureChannel channel{};
  const auto cfg = pressureValidation(1, false, false, false);
  CHECK(channel.observe(true, 1650, 0, cfg));
  for (bool select : {true, false}) {
    first = {};
    if (select) channel.reject(PressureChannel::Reason::Acquisition);
    else CHECK(!channel.observe(false, 0xffff, 5, cfg));
    first.observe(m, 0, {80, 5}, 1, channel.sample, select, 3, 32, false);
    CHECK_EQUAL(4, first.reason);
    CHECK_EQUAL(1, first.port);
    CHECK_EQUAL(0, first.incoming);
    CHECK_EQUAL(1650, first.previous);
    CHECK(first.selectFailed == select && !first.active);
    CHECK_EQUAL(3, first.halStatus);
    CHECK_EQUAL(32u, first.halError);
  }
  first = {};
  CHECK(!channel.observe(true, 0x8678, 10, cfg));
  first.observe(m, 0, {85, 10}, 1, channel.sample, false, 0, 0, false);
  CHECK_EQUAL(5, first.reason);
  CHECK_EQUAL(0x8678, first.incoming);
  CHECK_EQUAL(1650, first.previous);
}

TEST(PressureResponse, ProbeKeepsOneRecordingForCollectorHelloRetries) {
  using namespace PressurePerformance;
  using Action = HelloSequence::Action;
  HelloSequence rx{};
  // The initial SAFE on LC-001 sent the same HELLO twice before START.
  constexpr uint32_t run = 2405499688u;
  CHECK(HelloSequence::classify(false, rx.observe(true), 0, run, 0) == Action::Start);
  CHECK(HelloSequence::classify(true, rx.observe(true), run, run, 250) == Action::Retry);
  CHECK(HelloSequence::classify(true, rx.observe(true), run, run, 7999) == Action::Retry);
  CHECK(HelloSequence::classify(true, rx.observe(true), run, run, 8000) == Action::Interrupt);
  CHECK(HelloSequence::classify(true, rx.observe(true), run, run + 1u, 250) == Action::Interrupt);
  CHECK(HelloSequence::classify(true, rx.observe(true), 0, 0, 250) == Action::Interrupt);
  CHECK(HelloSequence::classify(false, rx.observe(true), run, run, 250) == Action::Start);
}

TEST(PressureResponse, ProbeUsesReceiveOrderEvenWithBufferedAcks) {
  using namespace PressurePerformance;
  using Action = HelloSequence::Action;
  HelloSequence rx{};
  CHECK_FALSE(rx.observe(true));
  const bool retry = rx.observe(true);
  CHECK_FALSE(rx.observe(false)); // START, another control or non-identity HELLO
  const bool restart = rx.observe(true);
  CHECK(HelloSequence::classify(true, retry, 42, 42, 250) == Action::Retry);
  CHECK(HelloSequence::classify(true, restart, 42, 42, 251) == Action::Interrupt);
  CHECK_FALSE(rx.observe(false)); // lost queue admission breaks the chain
  CHECK_FALSE(rx.observe(true));
}

TEST(PressureResponse, ProbeDistinguishesWrapFromStoppedClockAndMissingConversions) {
  using namespace PressurePerformance;
  Measurements b{};
  b.sensor(0, true, {UINT32_MAX - 4999u, UINT32_MAX - 4u});
  b.sensor(1, true, {200u, 0u});
  b.sensor(0, false, {0u, 0u});
  b.sensor(0, true, {10000u, 10u});
  LONGS_EQUAL(1, b.rejected[0]);
  LONGS_EQUAL(0, b.times[FreshR].stats.count);
  LONGS_EQUAL(15000, b.times[FreshP].stats.mean());
  LONGS_EQUAL(0, b.errors);
  b.sensor(0, true, {10000u, 20u});
  LONGS_EQUAL(Clock, b.errors);
  LONGS_EQUAL(1, b.times[FreshP].stats.count);
  b.duration(Dispatch, {42, 0}, {42, 4294967});
  LONGS_EQUAL(0, b.times[Dispatch].stats.count);
}

TEST(PressureResponse, ProbeUsesExactBinsAndCannotSilentlyWrap) {
  using namespace PressurePerformance;
  Measurements b{};
  auto& d = b.times[AckWait];
  for (uint32_t us : {0u,1000u,1001u,5000u,5001u,10000u,10001u,20000u,
                      20001u,50000u,50001u,UINT32_MAX}) CHECK(d.add(us));
  for (auto bin : d.bins) LONGS_EQUAL(2, bin);
  LONGS_EQUAL(0, d.stats.low);
  CHECK(d.stats.high == UINT32_MAX);
  CHECK(d.stats.sum > UINT32_MAX);
  d.stats.count = UINT32_MAX;
  const auto sum = d.stats.sum;
  b.duration(AckWait, {0,0}, {100,0});
  LONGS_EQUAL(Saturated, b.errors);
  CHECK(sum == d.stats.sum);
  LONGS_EQUAL(2, d.bins[0]);
  b.starts[1] = UINT32_MAX;
  b.pulse(1, {42,0});
  CHECK(b.starts[1] == UINT32_MAX);
}

TEST(PressureResponse, ProbeDoesNotCreditFailedOrUnfinishedStatusOrCountPausedGaps) {
  using namespace PressurePerformance;
  Measurements b{};
  b.attempt(0);
  b.result(0, true, {0,0}, {10000,10});
  b.attempt(1);
  b.result(1, false, {50000,50}, {75000,75});
  b.attempt(0);
  b.result(0, true, {120000,120}, {130000,130});
  LONGS_EQUAL(120000, b.times[StatusGap].stats.high);
  LONGS_EQUAL(15000, b.times[StatusTx].stats.mean());
  b.attempt(1);
  b.setStatusPaused(true);
  b.result(1, true, {160000,160}, {170000,170});
  b.setStatusPaused(false);
  b.attempt(0);
  b.result(0, true, {910000,910}, {920000,920});
  LONGS_EQUAL(1, b.times[StatusGap].stats.count);
  LONGS_EQUAL(2, b.attempts[1]);
  LONGS_EQUAL(1, b.sent[1]);
  LONGS_EQUAL(0, b.errors);
  b.attempt(1);
  b.finish();
  LONGS_EQUAL(InFlight, b.errors);
  LONGS_EQUAL(1, b.sent[1]);
}

TEST(PressureResponse, ProbeSeparatesPhaseAndPortSpacingAndStartsANewTrainAfterCancel) {
  using namespace PressurePerformance;
  Measurements b{};
  for (uint32_t i = 0; i < 20; ++i) b.pulse(i % 2, {i * 25000u, i * 25u});
  b.newTrain();
  b.pulse(1, {900000,900});
  LONGS_EQUAL(10, b.starts[0]);
  LONGS_EQUAL(11, b.starts[1]);
  LONGS_EQUAL(19, b.times[PhaseGap].stats.count);
  LONGS_EQUAL(25000, b.times[PhaseGap].stats.high);
  LONGS_EQUAL(9, b.times[PulseP].stats.count);
  LONGS_EQUAL(50000, b.times[PulseR].stats.low);
  LONGS_EQUAL(0, b.errors);
}

TEST(PressureResponse, ProbeAttributesOneObservedCausePerDeniedReadinessPoll) {
  using namespace PressurePerformance;
  CHECK(reason(false,false,true,true,true,true) == Safety);
  CHECK(reason(false,false,false,true,true,true) == Inactive);
  CHECK(reason(false,false,false,false,true,true) == Vent);
  CHECK(reason(false,false,false,false,false,true) == Invalid);
  CHECK(reason(true,false,false,false,false,true) == Stale);
  CHECK(reason(true,true,false,false,false,true) == Settling);
  CHECK(reason(true,true,false,false,false,false) == Pressure);
}

TEST(PressureResponse, ProbeRemainsBoundedThroughALongRun) {
  using namespace PressurePerformance;
  Measurements b{};
  // Two hours at the regulator's nominal 200 Hz. Cross several TIM5 wraps.
  for (uint32_t i = 0; i < 1440000; ++i)
    b.gap(LoopP, {i * 5000u, i * 5u});
  LONGS_EQUAL(1439999, b.times[LoopP].stats.count);
  LONGS_EQUAL(5000, b.times[LoopP].stats.mean());
  LONGS_EQUAL(5000, b.times[LoopP].stats.high);
  LONGS_EQUAL(0, b.errors);
}

TEST(PressureResponse, ProbePreservesSubMicrosecondMeanAndSeparatesCommandStages) {
  using namespace PressurePerformance;
  Measurements b{};
  LONGS_EQUAL(0, b.overhead.fraction());
  CHECK(b.overhead.add(0));
  CHECK(b.overhead.add(1));
  CHECK(b.overhead.add(1));
  LONGS_EQUAL(0, b.overhead.mean());
  LONGS_EQUAL(666, b.overhead.fraction());
  b.duration(AckWait, {100,0}, {5100,5});
  b.duration(Dispatch, {100,0}, {20100,20});
  LONGS_EQUAL(5000, b.times[AckWait].stats.high);
  LONGS_EQUAL(20000, b.times[Dispatch].stats.high);
  b.result(0, true, {100,0}, {1100,1});
  LONGS_EQUAL(InFlight, b.errors);
  LONGS_EQUAL(0, b.sent[0]);
}

TEST(PressureResponse, StopOrPeerTripDuringPreparationPreventsALateTimerStart) {
  using RegulatorMotion::mayArmTimer;
  CHECK(mayArmTimer(false,false,false,false));
  CHECK_FALSE(mayArmTimer(true,false,false,false));
  CHECK_FALSE(mayArmTimer(false,true,false,false));
  CHECK_FALSE(mayArmTimer(false,false,true,false));
  CHECK(mayArmTimer(false,false,true,true));
  CHECK_FALSE(mayArmTimer(true,false,true,true));
  CHECK_FALSE(mayArmTimer(false,true,true,true));
}

TEST(PressureResponse, FaultLinesKeepNumericEvidenceWithoutPrintfOrOverflow) {
  FaultLine line("[PS] Over-pressure trip on port ");
  line.number(0).append(": avg=").number(16383).append(", limit=").number(8000).append("\r\n");
  const char expected[] = "[PS] Over-pressure trip on port 0: avg=16383, limit=8000\r\n";
  LONGS_EQUAL(sizeof(expected)-1, line.size());
  MEMCMP_EQUAL(expected, line.data(), line.size());
  FaultLine other("");
  for (unsigned i = 0; i < 17; ++i) other.number(UINT16_MAX);
  other.append("ignored");
  LONGS_EQUAL(80, other.size());
  MEMCMP_EQUAL("65535", other.data()+75, 5);
  MEMCMP_EQUAL(expected, line.data(), line.size());
}

TEST(PressureResponse, VacuumFloorAppliesOnlyToActiveHealthyRefuelAndRestoresOnNextRead) {
  PressureChannel channel;
  const auto vacuum = pressureValidation(1, true, true, false);
  LONGS_EQUAL(240, vacuum.minRaw);
  LONGS_EQUAL(250, vacuum.maxStepPerSample);
  LONGS_EQUAL(7000, vacuum.maxRaw);
  unsigned tick = 0;
  for (uint16_t raw : {1638, 1400, 1201, 1114, 900, 764, 764, 764}) {
    CHECK(channel.observe(true, raw, tick += 10, vacuum));
    CHECK(channel.sample.freshAt(tick));
    LONGS_EQUAL(raw, channel.sample.raw);
  }
  for (auto cfg : {pressureValidation(0,true,true,false), pressureValidation(1,false,true,false),
                   pressureValidation(1,true,false,false), pressureValidation(1,true,true,true)}) {
    LONGS_EQUAL(1200, cfg.minRaw);
    channel.observe(true, 764, tick += 10, cfg);
    CHECK_FALSE(channel.sample.valid);
    CHECK(channel.sample.rejectReason == PressureChannel::Reason::RailLow);
  }
  for (auto raw : {239, 7001, 1638, 0x4000 | 764}) {
    PressureChannel guard;
    guard.observe(true, 764, 10, vacuum);
    guard.observe(true, uint16_t(raw), 20, vacuum);
    CHECK_FALSE(guard.sample.valid);
  }
  channel.observe(false, 764, tick += 10, vacuum);
  CHECK_FALSE(channel.sample.valid);
  for (int i = 0; i < 7; ++i)
    channel.observe(true, 1638, tick += 10, pressureValidation(1,false,true,false));
  CHECK(channel.sample.freshAt(tick));
  LONGS_EQUAL(1638, channel.sample.raw);
}

TEST(PressureResponse, QuietPreparationCannotExpireOnPreviousDeadlineOrRearmAfterCancel) {
  PressureResponse::QuietWindow quiet;
  quiet.begin();
  quiet.finish(20, 2);
  quiet.begin();
  quiet.poll(22);
  CHECK(quiet.active());
  quiet.finish(UINT32_MAX, 2);
  quiet.poll(0);
  CHECK(quiet.active());
  quiet.poll(1);
  CHECK_FALSE(quiet.active());
  quiet.begin();
  quiet = {};
  quiet.finish(40, 2);
  CHECK_FALSE(quiet.active());
}

TEST(PressureResponse, SecondChannelFailureDuringRecoveryCannotReleaseOrReplaceFirstFault) {
  using namespace RegulatorMotion;
  Latch latch;
  latch.hello(9,0);
  latch.trip(1, Phase::Regulation, Reason::PressureFlat, 40, 0x22, 39);
  const auto id = latch.fault.id;
  latch.cleared(true, 41);
  CHECK(latch.beginRecovery(id,9,41,42));
  latch.trip(0, Phase::Regulation, Reason::PressureStale, 0, 0, 0);
  CHECK_FALSE(latch.finishRecovery(true,true));
  CHECK(latch.blocked());
  LONGS_EQUAL(0,latch.clearSeq);
  LONGS_EQUAL(id,latch.fault.id);
  LONGS_EQUAL(1,latch.fault.channel);
  CHECK(latch.fault.reason == Reason::PressureFlat);
  CHECK_FALSE(latch.beginRecovery(id,9,41,43));
}

TEST(PressureResponse, V1ReasonsStayDistinctInTheLatchedRecordAcrossReconnect) {
  using namespace RegulatorMotion;
  using F = PressureResponse::Failure;
  const F reasons[] = {F::Invalid, F::Stale, F::Flat, F::WrongWay, F::Slow, F::Travel,
                       F::VentOpen, F::Safety, F::RepeatedHome, F::Unavailable};
  for (uint8_t port : {0,1}) for (unsigned i=0; i<10; ++i) {
    Latch l;
    l.hello(0x12345678,0);
    l.trip(port,Phase::Regulation,PressureResponse::wireReason(reasons[i]),413,0x22,412);
    l.trip(1-port,Phase::Regulation,Reason::PressureUnavailable,0,0,0);
    uint8_t wire[WireBytes]{};
    CHECK(l.pack(wire));
    const uint8_t expected[] = {1,1,port,10,uint8_t(11+i),0x22,1, 1,0,0,0, 0x9d,1,0,0, 0x9c,1,0,0,
                                0x78,0x56,0x34,0x12, 0,0,0,0, 0,0,0,0};
    LONGS_EQUAL(sizeof(expected),WireBytes);
    MEMCMP_EQUAL(expected, wire, WireBytes);
    Retained retained{};
    retained.save(l.fault);
    Latch reboot;
    CHECK(retained.load(reboot.fault));
    reboot.state = Latch::State::Blocked;
    reboot.hello(17,0);
    CHECK(reboot.pack(wire));
    CHECK(wire[2] == port && wire[3] == 10 && wire[4] == 11+i && wire[6] == 0);
  }
}

namespace {
using PressureFault = PressureResponse::Failure;
PressureControlSample measurement(uint32_t tick, uint16_t raw) {
  PressureControlSample s{};
  s.valid = true;
  s.validRun = 3;
  s.tickMs = tick;
  s.raw = s.incomingRaw = raw;
  return s;
}
}

// HIL-6A controls for the portable policies. The regulator task owns the
// decision to hold or reinitialize this state, see docs/hil_6_review.md.
TEST(PressureResponse, HoldKeepsTheUnfinishedReturnAndOnlyExcludesIdleTime) {
  for (uint8_t port : {0, 1}) {
    PressureResponse::Monitor monitor;
    const auto limits = PressureResponse::limits(port, 100);
    monitor.begin(10, true);
    auto read = [&](uint32_t now, int position) {
      return monitor.observe(port, measurement(now, 1900), {}, now, position, 2000, 2000, 0, false);
    };
    CHECK(read(20, 0) == PressureFault::None);
    CHECK(read(20 + limits.maxMs - 5, 1000) == PressureFault::None);
    monitor.hold();
    CHECK(read(6010, 1000) == PressureFault::None);
    CHECK(monitor.awaitingReturn);
    UNSIGNED_LONGS_EQUAL(1000, monitor.travel);
    UNSIGNED_LONGS_EQUAL(limits.maxMs - 5, monitor.elapsed);
    CHECK(read(6015, 1000) == PressureFault::Slow);
    CHECK(monitor.awaitingReturn);
  }
}

TEST(PressureResponse, RejectedConversionAtVentClosureCannotQualifyTheReturnAcrossTickWrap) {
  PressureChannel ch;
  PressurePulseReadiness ready;
  PressureResponse::Monitor monitor;
  const uint32_t closed = UINT32_MAX - 5u;
  monitor.begin(closed, true);
  CHECK(ch.observe(true, 1640, closed - 3, {}));
  CHECK_FALSE(monitor.afterBoundary(ch.sample, closed));
  CHECK_FALSE(ch.observe(false, 1640, closed, {}));
  CHECK(monitor.observe(0, ch.sample, {}, closed, 0, 1640, 1640, 0, false) == PressureFault::None);
  for (uint32_t n = 1; n <= 3; ++n) {
    const uint32_t now = closed + 10u * n;
    CHECK(ch.observe(true, 1640, now, {}));
    CHECK(monitor.afterBoundary(ch.sample, now));
    const bool qualified = ready.update(ch.sample, now, true, 2);
    CHECK_EQUAL(n > 1, qualified);
    CHECK(monitor.observe(0, ch.sample, {}, now, 0, 1640, 1640, 0, qualified) == PressureFault::None);
    CHECK_EQUAL(n < 3, monitor.sensorBlocked());
    CHECK_EQUAL(n < 3, monitor.awaitingReturn);
  }
}

TEST(PressureResponse, OneLongIntervalCanSetAllThreePeakFlagsWithoutCatchUp) {
  using namespace PressurePerformance;
  // Synthetic counterexample. HIL-4 summaries cannot identify the actual pulse.
  Measurements data{};
  PairedPulseClock clock{};
  const uint32_t spacing = PairedPulseClock::intervalUs(20);
  const uint32_t first = UINT32_MAX - 5000000u;
  uint32_t elapsedUs = 0;
  for (unsigned i = 0; i < 400; ++i) {
    if (i) {
      elapsedUs += i == 199 ? 26019u : i == 200 ? 94981u : i == 201 ? 30019u : spacing;
      UNSIGNED_LONGS_EQUAL(1, clock.remaining(clock.lastUs + spacing - 1, spacing, false));
    }
    const uint32_t now = first + elapsedUs;
    UNSIGNED_LONGS_EQUAL(0, clock.remaining(now, spacing, false));
    clock.started(now);
    data.pulse(i % 2, {now, elapsedUs / 1000u});
  }
  UNSIGNED_LONGS_EQUAL(0, data.errors);
  UNSIGNED_LONGS_EQUAL(399, data.times[PhaseGap].stats.count);
  UNSIGNED_LONGS_EQUAL(1, data.times[PhaseGap].bins[5]);
  UNSIGNED_LONGS_EQUAL(94981, data.times[PhaseGap].stats.high);
  UNSIGNED_LONGS_EQUAL(121000, data.times[PulseP].stats.high);
  UNSIGNED_LONGS_EQUAL(125000, data.times[PulseR].stats.high);
  for (auto metric : {PulseP, PulseR}) {
    UNSIGNED_LONGS_EQUAL(199, data.times[metric].stats.count);
    UNSIGNED_LONGS_EQUAL(50000, data.times[metric].stats.low);
  }
}

TEST(PressureResponse, IdleAmbientOffsetCannotEarnReadinessOrSpendResponseBudget) {
  PressureResponse::Monitor monitor;
  monitor.begin(0);
  // LC-001 passive readings were 6-8 counts above nominal on print.
  for (uint32_t tick = 10; tick <= 20000; tick += 10) {
    const auto sample = measurement(tick, 1644 + (tick / 10) % 3);
    CHECK(monitor.observe(0, sample, {}, tick, 100, 1638, 1638, 0, true, true) == PressureFault::None);
  }
  CHECK(monitor.settling);
  LONGS_EQUAL(0, monitor.elapsed);
  LONGS_EQUAL(0, monitor.travel);
  monitor.begin(20000);
  CHECK_FALSE(monitor.afterBoundary(measurement(20000, 1644), 20000));
  CHECK(monitor.observe(0, measurement(20010, 1644), {}, 20010, 100, 2512, 1661, 0, false) == PressureFault::None);
  CHECK(monitor.observe(0, measurement(25010, 1644), {}, 25010, 100, 2512, 2512, 0, false) == PressureFault::Slow);
}

TEST(PressureResponse, WaitingForFirstTargetStillSupervisesTheSensorAndValve) {
  PressureResponse::Monitor monitor;
  const auto stale = measurement(1, 1638);
  monitor.begin(1);
  CHECK(monitor.observe(1, stale, {}, 30, 100, 1638, 1638, 0, false, true) == PressureFault::None);
  CHECK(monitor.sensorBlocked());
  CHECK(monitor.observe(1, stale, {}, 180, 100, 1638, 1638, 0, false, true) == PressureFault::Stale);
  monitor.begin(180);
  PressureResponse::Vent vent;
  vent.command(true, 181);
  CHECK(monitor.observe(1, measurement(182, 1638), vent, 182, 100, 1638, 1638, 0, false, true)
        == PressureFault::VentOpen);
}

TEST(PressureResponse, OnlyPlausibleFreshVentingDropsAreAccepted) {
  PressureResponse::Vent vent;
  vent.command(true, UINT32_MAX - 80u);
  vent.command(true, 3u);
  CHECK(vent.opening(19u));
  CHECK(!vent.opening(20u));
  vent.command(false, 4u);
  CHECK(!vent.opening(4u));
  for (auto incoming : {1638, 1490, 2870, 0x4000 + 1640, 9000}) {
    for (bool opening : {false, true}) {
      PressureChannel c;
      c.observe(true, 2512, 100, {});
      c.observe(true, uint16_t(incoming), 110, {}, opening);
      CHECK_EQUAL(opening && incoming == 1638, c.sample.freshAt(110));
      UNSIGNED_LONGS_EQUAL(2512, c.sample.previousRaw);
      UNSIGNED_LONGS_EQUAL(incoming, c.sample.incomingRaw);
    }
  }
  PressureChannel c;
  c.observe(true, 2500, 20, {});
  c.observe(true, 1638, 41, {}, true);
  CHECK_FALSE(c.sample.valid);
  c.observe(false, 1638, 50, {}, true);
  CHECK(c.sample.rejectReason == PressureChannel::Reason::Acquisition);
  UNSIGNED_LONGS_EQUAL(0, c.sample.incomingRaw);
}

TEST(PressureResponse, StagedCheckPreservesFirstChannelAndRejectedReading) {
  PressureChannel c;
  c.observe(true, 2505, 100, {});
  c.observe(true, 1800, 110, {});
  PressureResponse::Vent vent;
  vent.command(true, 105);
  auto check = [](PressureControlSample s, uint32_t now, bool safety, bool selected, bool staging) {
    return PressureResponse::diagnose(s, now, safety, selected, staging, 2512);
  };
  CHECK(check(measurement(110, 1640),110,false,true,false) == PressureFault::None);
  CHECK(check(measurement(110, 1640),110,true,true,false) == PressureFault::Safety);
  CHECK(check(measurement(110, 1640),131,false,true,false) == PressureFault::Stale);
  CHECK(check(measurement(110, 2800),110,false,true,false) == PressureFault::TargetRange);
  CHECK(check(measurement(110, 1820),110,false,false,false) == PressureFault::PeerRange);
  CHECK(check(measurement(110, 1820),110,false,true,true) == PressureFault::Ambient);
  PressureResponse::Evidence first;
  first.capture(check(c.sample,110,false,true,false),0,c.sample,110,vent);
  first.capture(PressureFault::Safety,1,{},120,{});
  CHECK(first.failure == PressureFault::Invalid);
  CHECK(first.reject == PressureChannel::Reason::Spike && first.ventOpen);
  UNSIGNED_LONGS_EQUAL(0,first.port);
  UNSIGNED_LONGS_EQUAL(10,first.age);
  UNSIGNED_LONGS_EQUAL(5,first.sinceVent);
  UNSIGNED_LONGS_EQUAL(2505,first.previous);
  UNSIGNED_LONGS_EQUAL(1800,first.incoming);
}

TEST(PressureResponse, StaleAndInvalidInhibitImmediatelyAndNeedSustainedFreshData) {
  for (bool invalid : {false, true}) {
    PressureResponse::Monitor m;
    auto s = measurement(90, 1800);
    s.valid = !invalid;
    s.incomingRaw = 2201;
    for (uint32_t now : {111u, 260u, 261u}) {
      auto f = m.observe(1, s, {}, now, 50, 2200, 2200, 0, false);
      CHECK(m.sensorBlocked());
      CHECK(f == (now < 261 ? PressureFault::None : invalid ? PressureFault::Invalid : PressureFault::Stale));
      s.incomingRaw = 6000;
    }
    UNSIGNED_LONGS_EQUAL(2201, m.first.incoming);
    UNSIGNED_LONGS_EQUAL(21, m.first.age);
  }
  PressureResponse::Monitor m;
  m.observe(0, {}, {}, 0,0,2000,2000,0,false);
  for (uint8_t run = 1; run <= 3; ++run) {
    auto s = measurement(run*10, 2000);
    s.validRun = run;
    CHECK(m.observe(0,s,{},s.tickMs,0,2000,2000,0,true) == PressureFault::None);
    CHECK_EQUAL(run < 3, m.sensorBlocked());
  }
  CHECK(!m.settling);
}

TEST(PressureResponse, BothDirectionsRequireTravelLagAndThreeDistinctConversions) {
  for (uint8_t port : {0,1}) for (int8_t direction : {-1,1}) for (int delta : {0,-10,6}) {
    PressureResponse::Monitor m;
    const auto cfg = PressureResponse::limits(port,100);
    auto observe = [&](uint32_t t, uint32_t travel, int gain) {
      const auto s = measurement(t, uint16_t(2100 + gain * direction));
      const int target = 2100 + 100 * direction;
      return m.observe(port,s,{},t,direction * int(travel),target,target,direction,false);
    };
    CHECK(observe(0,0,0) == PressureFault::None);
    CHECK(observe(cfg.lagMs - 1,cfg.minTravel,delta) == PressureFault::None);
    CHECK(observe(cfg.lagMs,cfg.minTravel,delta) == PressureFault::None);
    CHECK(observe(cfg.lagMs,cfg.minTravel,delta) == PressureFault::None);
    CHECK(observe(cfg.lagMs + 10,cfg.minTravel + 20,delta) == PressureFault::None);
    const auto expected = delta < 0 ? PressureFault::WrongWay : delta == 0 ? PressureFault::Flat : PressureFault::None;
    CHECK(observe(cfg.lagMs + 20,cfg.minTravel + 40,delta) == expected);
  }
}

TEST(PressureResponse, AbsoluteBudgetsSurviveProgressReversalsAndQuietPeriods) {
  for (uint8_t port : {0,1}) {
    const auto cfg = PressureResponse::limits(port,300);
    PressureResponse::Monitor m;
    for (uint32_t t = 0; t <= cfg.maxMs; t += 10) {
      const auto now = UINT32_MAX - 1000u + t;
      const auto s = measurement(now, uint16_t(1800 + t/40));
      CHECK(m.observe(port,s,{},now,t*2,2100,2100,1,false) ==
            (t == cfg.maxMs ? PressureFault::Slow : PressureFault::None));
    }
    m.begin(0,true);
    CHECK(m.awaitingReturn);
    for (unsigned i=0; i <= cfg.maxTravel/1000; ++i) {
      const uint32_t t = 30*i;
      const int position = i%2 ? 1000 : 0;
      CHECK(m.observe(port,measurement(t,2094),{},t,position,2100,2100,i%2 ? 1 : -1,false)
            == (i*1000 >= cfg.maxTravel ? PressureFault::Travel : PressureFault::None));
      m.hold();
      if (i*1000 < cfg.maxTravel)
        CHECK(m.observe(port,measurement(t+20,2096),{},t+20,position,2100,2100,0,false) == PressureFault::None);
    }
    UNSIGNED_LONGS_EQUAL(cfg.maxTravel,m.travel);
    CHECK(m.elapsed < cfg.maxMs);
    CHECK(m.awaitingReturn);
    m.begin(20,true);
    CHECK(!m.afterBoundary(measurement(19,2100),30));
    CHECK(!m.afterBoundary(measurement(20,2100),30));
    CHECK(m.afterBoundary(measurement(21,2100),30));
    m.observe(port,measurement(30,2100),{},30,100,2100,2100,0,true);
    CHECK(!m.awaitingReturn);
  }
}

TEST(PressureResponse, PassiveChecksNeedNewStableAmbientAfterBothHomes) {
  PressureResponse::SensorCheck check;
  auto see = [&](uint32_t tick, uint16_t raw, bool safety = false) {
    return check.observe(measurement(tick,raw),tick,100,safety,true);
  };
  CHECK_FALSE(see(99,1640));
  CHECK_FALSE(see(100,1640));
  CHECK_FALSE(see(110,1640));
  CHECK_FALSE(see(110,1640));
  CHECK_FALSE(see(120,1640));
  CHECK_FALSE(see(130,1660));
  CHECK_FALSE(see(140,1660,true));
  CHECK_FALSE(see(150,1640));
  CHECK_FALSE(see(160,1644));
  CHECK_TRUE(see(170,1641));
  CHECK_FALSE(see(180,2000));
  CHECK_FALSE(check.observe(measurement(190,1640),220,100,false,false));
}

TEST(PressureResponse, LateReadinessCannotEraseAnExpiredBudget) {
  for (bool time : {false,true}) {
    PressureResponse::Monitor m;
    m.begin(0,true);
    const auto limits = PressureResponse::limits(0,500);
    m.observe(0,measurement(1,1600),{},1,0,2100,2100,1,false);
    const uint32_t now = time ? limits.maxMs+1 : 2000;
    const auto result = m.observe(0,measurement(now,2100),{},now,
        time ? 1000 : limits.maxTravel,2100,2100,1,true);
    CHECK(result == (time ? PressureFault::Slow : PressureFault::Travel));
    CHECK(m.awaitingReturn);
  }
}


TEST_GROUP(SetupObservation) {};

TEST(PressureResponse, ReadinessWaitCannotRemainBlockedOnAnInactiveDriveOrOpenValve) {
  PressureResponse::ReadyWait wait;
  CHECK(wait.check(0,false,false,false) == PressureFault::None);
  CHECK(wait.check(499,false,false,false) == PressureFault::None);
  CHECK(wait.check(500,false,false,false) == PressureFault::Unavailable);
  CHECK(wait.check(501,true,false,true) == PressureFault::None);
  CHECK(wait.check(30000,false,true,true) == PressureFault::None);
  CHECK(wait.check(30500,false,true,true) == PressureFault::VentOpen);
  CHECK(wait.check(49999,false,true,false) == PressureFault::None);
  CHECK(wait.check(50000,false,true,false) == PressureFault::Slow);
}

TEST(PressureResponse, RecordedHomeReturnsConvergeWithoutFalseFaults) {
  // LC-001 every 100 ms from first post-close sample, then the first
  // two consecutive in-band samples. Use simulated position increments
  // above the travel gate. Pressure samples do not measure shaft travel.
  auto replay = [](uint8_t port, uint32_t firstReady, std::initializer_list<uint16_t> pressure) {
    PressureResponse::Monitor m;
    PressurePulseReadiness ready{};
    m.begin(0,true);
    unsigned i=0;
    const int target = port ? 2075 : 2512;
    for (auto raw : pressure) {
      const unsigned remaining = unsigned(pressure.size()) - i;
      const uint32_t tick = 1 + (remaining > 2 ? i*100 : firstReady+(2-remaining)*10);
      const auto s = measurement(tick, raw);
      const bool band = PressureResponse::distance(raw,target) <= (port ? 8u : 4u);
      const bool qualified = ready.update(s,tick,band,2);
      CHECK(m.observe(port,s,{},tick,tick*5,target,target,1,qualified) == PressureFault::None);
      CHECK_EQUAL(remaining != 1,m.awaitingReturn);
      ++i;
    }
  };
  // 3578557650, 2124391413, 1687912734 and staged refuel 166968960.
  replay(1,1240,{1630,1672,1723,1796,1859,1909,1949,1977,2000,2007,2031,2048,2060,2068,2072});
  replay(1,1220,{1630,1671,1725,1810,1868,1919,1954,1980,2002,2017,2033,2046,2058,2068,2073});
  replay(0,1680,{1642,1703,1764,1859,2012,2132,2221,2288,2338,2377,2405,2429,2446,2458,2472,2487,2500,2511,2511});
  replay(1,1360,{1631,1655,1723,1801,1861,1909,1943,1970,1988,2005,2017,2029,2039,2056,2067,2068});
}

TEST(SetupObservation, StagedPrintCanContinuePastOneThousandButReservesThreeRecoveryStarts) {
  using T = PressureLimitTrial;
  UNSIGNED_LONGS_EQUAL(2512, T::Target);
  UNSIGNED_LONGS_EQUAL(2500, T::WidthUs);
  UNSIGNED_LONGS_EQUAL(1300, T::MaxPulses);
  UNSIGNED_LONGS_EQUAL(80000, T::TrainMs);
  T t{};
  t.phase = T::Train;
  for (unsigned i = 0; i < T::MaxPulses - T::Tail; ++i) {
    CHECK(t.admit(T::Port, 80000));
    t.pulse(80000, i * 50, i * 50000, 5);
    t.finish(true);
    CHECK_EQUAL(T::None, t.fault);
  }
  T late = t;
  late.pulse(99999, 64850, 64850000, 5);
  late.finish(true);
  CHECK(late.blockEdge(true, T::Limit, false, 64860));
  CHECK_FALSE(late.trip(false, T::Limit, 64861));
  CHECK_EQUAL(T::Sequence, late.fault);
  CHECK(t.blockEdge(true, T::Limit, false, 64850));
  CHECK(t.trip(false, T::Limit, 64851));
  t.paused = t.vented = t.released = t.staged = true;
  t.close(true, 69000);
  t.ready(70500, 5, T::Target);
  for (unsigned i = 0; i < T::Tail; ++i) {
    CHECK(t.admit(T::Port, 12000));
    t.pulse(12000, 70501+i*50, 70501000+i*50000, 5);
    t.finish(true);
  }
  CHECK(t.passed());
  UNSIGNED_LONGS_EQUAL(1300, t.completed);
  CHECK_FALSE(t.admit(T::Port, 12000));
}

TEST(SetupObservation, StagedPrintSetupAllowsJitterButDoesNotQualifyAPulse) {
  using T = PressureLimitTrial;
  T::SetupWindow window{};
  PressureControlSample sample{};
  sample.valid = true;
  auto observe = [&](uint32_t tick, uint16_t raw, bool eligible = true) {
    sample.tickMs = tick;
    sample.raw = raw;
    return window.observe(sample, tick, eligible);
  };
  const uint32_t start = UINT32_MAX - 50;
  for (unsigned i = 0; i < 100; i += 10)
    CHECK_FALSE(observe(start + i, i % 20 ? 2468 : 2556));
  CHECK(observe(start + 100, 2507));  // Actual failed setup sample
  CHECK_FALSE(PressureRegulatorMath::pressureReadyForRequestedTarget(
      2507, T::Target, PressureRegulatorMath::defaultReadyTolRaw(0), false));
  CHECK_FALSE(observe(60, 2467));
  CHECK_FALSE(observe(70, 2512));
  CHECK_FALSE(observe(170, 2557));  // Miss on the last poll restarts the dwell
  for (unsigned i = 180; i < 280; i += 10) CHECK_FALSE(observe(i, 2507));
  CHECK(observe(280, 2507));
  CHECK_FALSE(window.observe(sample, 301, true));  // Stale
  CHECK_FALSE(observe(310, 2512));
  ++sample.continuity;
  CHECK_FALSE(observe(410, 2512));
  CHECK_FALSE(observe(510, 2512, false));  // Target ramp still active
  CHECK_FALSE(observe(520, 2512));
  sample.lastReadRejected = true;
  CHECK_FALSE(observe(620, 2512));
}

TEST(SetupObservation, StagedStopsAtFirstContactOrCapEvenBeforeRegulation) {
  using T = PressureLimitTrial;
  T t{};
  CHECK_FALSE(t.blockEdge(true, 0, true, 1));
  t.phase = T::Advance;
  CHECK_FALSE(t.blockEdge(true, 69998, false, 1));
  CHECK(t.blockEdge(true, 69998, true, 2));
  CHECK_EQUAL(69998, t.edgePos);
  CHECK_EQUAL(T::Switch, t.fault);
  t = {}; t.phase = T::Advance;
  CHECK(t.blockEdge(true, 70000, false, 2));
  CHECK_EQUAL(T::Move, t.fault);
  t = {}; t.phase = T::Settle;
  CHECK(t.blockEdge(true, 95000, false, 3));
  CHECK_EQUAL(T::Setup, t.fault);
  t = {}; t.phase = T::Train;
  CHECK(t.blockEdge(true, 95000, false, 3));
  CHECK_EQUAL(T::Setup, t.fault);
  t = {}; t.phase = T::Train;
  CHECK_FALSE(t.admit(T::Port, 95000));
  CHECK_EQUAL(T::Setup, t.fault);
  t = {}; t.phase = T::Train; t.started = t.completed = 1;
  CHECK_FALSE(t.blockEdge(true, 95000, false, 3));
  CHECK(t.admit(T::Port, 95000));
  t = {}; t.phase = T::Train;
  t.edge(1-T::Port, 82000, 2);
  CHECK_EQUAL(T::Switch, t.fault);
  t = {}; t.phase = T::Train;
  CHECK(t.blockEdge(true, 100000, true, 3));
  CHECK_EQUAL(T::Ambiguous, t.fault);
  CHECK_FALSE(t.trip(false, 100000, 4));
  t = {}; t.phase = T::Recover;
  CHECK(t.blockEdge(true, 20000, false, 4));
  CHECK_EQUAL(T::Overrun, t.fault);
}

TEST(SetupObservation, StagedNaturalOriginsRequireDrainPauseVentingFreshRecoveryAndThreeTimers) {
  using T = PressureLimitTrial;
  for (bool inner : {false,true}) {
    T t{};
    t.staged = true; t.phase = T::Train;
    CHECK_FALSE(t.admit(1-T::Port, 79000));
    CHECK(t.admit(T::Port, 79000));
    t.pulse(79000, 90, UINT32_MAX-70000, 5);
    const int pos = inner ? 85400 : 100000;
    CHECK(t.blockEdge(true, pos, inner, 100));
    CHECK(t.draining());
    t.finish(true);
    CHECK_FALSE(t.admit(T::Port, pos));
    T bad = t;
    CHECK_FALSE(bad.trip(!inner, pos, 115));
    if (inner) {
      bad = t;
      CHECK_FALSE(bad.trip(true, pos, 115));
      t.confirmed = true;
    }
    CHECK(t.trip(inner, pos, 115));
    CHECK_FALSE(t.blockEdge(false, pos, inner, 120));
    bad = t;
    bad.close(true, 120);
    CHECK_EQUAL(T::Home, bad.fault);
    t.paused = t.vented = t.released = true;
    t.close(true, 3315);
    t.ready(3320, 5, 2512);
    t.ready(3400, 21, 2512);
    CHECK_FALSE(t.admit(T::Port, 12000));
    t.ready(3515, 4, 2512);
    for (unsigned i=0; i<3; ++i) {
      CHECK(t.admit(T::Port, 12000));
      t.pulse(12000, 3520+i*50, 3360000+i*50000, 4);
      CHECK_FALSE(t.passed());
      t.finish(true);
    }
    CHECK(t.passed());
    CHECK_FALSE(t.admit(T::Port, 12000));
    CHECK_FALSE(t.trip(inner, pos, 3800));
    CHECK_FALSE(t.passed());
  }
}

TEST(SetupObservation, StagedCannotPassWithoutElectricalCompletionOrWithinBadTiming) {
  using T = PressureLimitTrial;
  T t{};
  t.phase = T::Train;
  t.pulse(80000, 10, 100, 5);
  T bad = t;
  bad.finish(false);
  CHECK_EQUAL(T::Sequence, bad.fault);
  t.finish(true);
  bad = t;
  bad.pulse(81000, 60, 50099, 5);
  CHECK_EQUAL(T::Sequence, bad.fault);
  bad = t;
  bad.pulse(81000, 60, 50100, 21);
  CHECK_EQUAL(T::Pressure, bad.fault);
  t.started = t.completed = T::MaxPulses-1;
  t.pulse(90000, 60, 50100, 5);
  t.finish(true);
  CHECK_EQUAL(T::Timeout, t.fault);
}

TEST(SetupObservation, DistinguishesSoftwareTravelAndFreshPressureAcrossTickWrap) {
  PressureSetupObservation window;
  PressureControlSample sample{};
  sample.valid = true;
  sample.raw = 200;
  sample.tickMs = UINT32_MAX - 7u;
  window.begin(UINT32_MAX - 5u, 100, sample);
  sample.raw = 208;
  window.observe(UINT32_MAX - 4u, 100, sample);
  LONGS_EQUAL(-1, window.rise1Ms);
  sample.tickMs = 0;
  sample.raw = 201;
  window.observe(1, 103, sample);
  LONGS_EQUAL(7, window.movementMs);
  LONGS_EQUAL(6, window.rise1Ms);
  LONGS_EQUAL(-1, window.rise5Ms);
  sample.tickMs = 10;
  sample.raw = 209;
  window.observe(12, 110, sample);
  LONGS_EQUAL(16, window.rise5Ms);
  LONGS_EQUAL(6, window.rise1Ms);
  ++sample.continuity;
  window.observe(13, 112, sample);
  CHECK_FALSE(window.usable);
  window.begin(32, 110, sample);
  CHECK_FALSE(window.usable);
  LONGS_EQUAL(-1, window.rise5Ms);
  window.active = false;
  window.observe(34, 40, sample);
  LONGS_EQUAL(-1, window.movementMs);
}

TEST_GROUP(PressurePulseFreshness) {
  PressureChannel channels[2]{};
  PressurePulseReadiness ready[2]{};
  PressureRegulatorMath::ValidationConfig config{};
  unsigned starts[2]{};

  void read(unsigned port, uint16_t word, uint32_t tick) {
    channels[port].observe(true, word, tick, config);
  }

  bool poll(unsigned port, uint32_t now, uint8_t required = 1) {
    const auto& s = channels[port].sample;
    const bool inBand = PressureRegulatorMath::pressureReadyForRequestedTarget(s.raw, 3000, 10, false);
    return ready[port].update(s, now, inBand, required);
  }

  bool pulse(bool print, bool refuel, uint32_t now, bool regulated = false, uint8_t required = 1) {
    return startEligiblePressurePulses(print, refuel, [&](uint8_t port) {
      const auto& s = channels[port].sample;
      if (!regulated) return s.freshAt(now);
      return ready[port].qualifiedFor(s, now, required) &&
          PressureRegulatorMath::pressureReadyForRequestedTarget(s.raw, 3000, 10, false);
    }, [&](uint8_t port) { ++starts[port]; return true; });
  }

  void verifyReceiveFailure(unsigned port) {
    const unsigned other = 1u - port;
    CHECK_FALSE(pulse(port == 0, port == 1, 99));
    read(port, 3000, 100);
    CHECK_TRUE(poll(port, 100));
    CHECK_TRUE(pulse(port == 0, port == 1, 100, true));
    const auto before = channels[port].sample;
    // The HAL may leave plausible bytes behind even when it reports failure.
    for (uint32_t now : {101u, 110u, 160u}) {
      CHECK_FALSE(channels[port].observe(false, 3000, now, config));
      read(other, 3000, now);
      CHECK_TRUE(poll(other, now));
      CHECK_FALSE(pulse(port == 0, port == 1, now));
      CHECK_FALSE(pulse(port == 0, port == 1, now, true));
      CHECK_FALSE(poll(port, now));
      CHECK_TRUE(pulse(other == 0, other == 1, now, true));
      UNSIGNED_LONGS_EQUAL(100, channels[port].sample.tickMs);
      UNSIGNED_LONGS_EQUAL(before.raw, channels[port].sample.raw);
      UNSIGNED_LONGS_EQUAL(before.avg, channels[port].sample.avg);
      UNSIGNED_LONGS_EQUAL(1, starts[port]);
    }
    read(port, 3000, 165);  // An unchanged number from a new conversion is valid.
    CHECK_FALSE(pulse(port == 0, port == 1, 165, true));
    CHECK_TRUE(poll(port, 165));
    CHECK_TRUE(pulse(port == 0, port == 1, 165, true));
    UNSIGNED_LONGS_EQUAL(2, starts[port]);
    UNSIGNED_LONGS_EQUAL(165, channels[port].sample.tickMs);
  }
};

TEST(PressurePulseFreshness, PrintRequiresItsOwnGoodReadAfterReceiveFailure) { verifyReceiveFailure(0); }

TEST(PressurePulseFreshness, OpenAirPressureRecoveryDoesNotCountAsStaleTime) {
  PressureCadence trace{};
  POINTERS_EQUAL(nullptr, trace.next(1, 99));
  trace.active = true;
  auto* row = trace.next(1, 99);
  PressureAdmission sample{};
  sample.valid = sample.fresh = true;
  sample.now = 102; sample.sampleTick = 100;
  row->observe(sample, false);  // Fresh, below target after discharge.
  sample.now = 182; sample.sampleTick = 180;
  row->observe(sample, true);
  sample.now = 184;
  row->observe(sample, true);   // Refuel quiet interval.
  row->timerStarted(sample, 184, 184000);
  UNSIGNED_LONGS_EQUAL(80, row->waitMs[static_cast<unsigned>(PressureWait::Pressure)]);
  UNSIGNED_LONGS_EQUAL(0, row->waitMs[static_cast<unsigned>(PressureWait::Freshness)]);
  UNSIGNED_LONGS_EQUAL(2, row->waitMs[static_cast<unsigned>(PressureWait::Ready)]);
  UNSIGNED_LONGS_EQUAL(85, row->start - row->due);
  UNSIGNED_LONGS_EQUAL(4, row->startAge);
}

TEST(PressurePulseFreshness, AttendedHomeAndPulseLeaseCannotReviveAfterLossOrClose) {
  PressureSessionLease lease;
  const uint32_t start = UINT32_MAX - 100;
  lease.begin(75, start);
  CHECK_FALSE(lease.live(start));
  CHECK_FALSE(lease.handles(74));
  CHECK_TRUE(lease.handles(75));
  lease.confirm(start + 250u);
  CHECK_TRUE(lease.live(start + 1749u));
  lease.confirm(start + 1750u);
  CHECK_FALSE(lease.live(start + 1750u));
  lease.begin(76, 2000);
  lease.confirm(5000);
  CHECK_FALSE(lease.live(5000));
  lease.begin(77, 5000);
  lease.confirm(5001);
  lease.confirm(6100);
  CHECK_TRUE(lease.live(7000));
  lease.end();
  lease.confirm(7001);
  CHECK_FALSE(lease.live(7001));
}

TEST(PressurePulseFreshness, CadenceSeparatesLateReadFromUnknownPressureAndBoundsTrain) {
  PressureCadence trace{};
  trace.active = true;
  auto* row = trace.next(0, UINT32_MAX - 9);
  PressureAdmission sample{};
  sample.now = UINT32_MAX - 5; sample.sampleTick = sample.now - 21;
  sample.valid = sample.independentlyReady = true;
  row->observe(sample, false);
  sample.now = 4; sample.valid = sample.independentlyReady = false;
  row->observe(sample, false);
  sample.now = sample.sampleTick = 14; sample.valid = sample.fresh = true;
  row->observe(sample, true);
  row->timerStarted(sample, 14, 14000);
  UNSIGNED_LONGS_EQUAL(10, row->waitMs[static_cast<unsigned>(PressureWait::Freshness)]);
  UNSIGNED_LONGS_EQUAL(10, row->waitMs[static_cast<unsigned>(PressureWait::Mixed)]);
  UNSIGNED_LONGS_EQUAL(21, row->firstAge);
  for (unsigned i = 1; i < PressureCadence::Capacity; ++i) CHECK(trace.next(i % 2, i));
  POINTERS_EQUAL(nullptr, trace.next(0, 21));
  CHECK(trace.overflow);
}

TEST(PressurePulseFreshness, LC001RecoveryNeverCompressesNextPhase) {
  // 32f4e34b, 2104. Actual starts 9-11 and 15-17. The capture was in ms.
  const uint32_t gap = PairedPulseClock::intervalUs(20);
  UNSIGNED_LONGS_EQUAL(25000u, gap);
  // A wait pushed print 17 to 8280 ms. The old scheduler issued refuel 18
  // and print 19 at 8283 ms. Neither overdue deadline earns credit.
  PairedPulseClock paired{};
  paired.started(8280000u);
  UNSIGNED_LONGS_EQUAL(20000u, paired.remaining(8283000u, gap, true));
  UNSIGNED_LONGS_EQUAL(22000u, paired.remaining(8283000u, gap, false));
  UNSIGNED_LONGS_EQUAL(0u, paired.remaining(8305000u, gap, false));
  paired.started(8305000u);
  UNSIGNED_LONGS_EQUAL(25000u, paired.remaining(8305000u, gap, false));
  UNSIGNED_LONGS_EQUAL(1u, paired.remaining(8329999u, gap, false));
  UNSIGNED_LONGS_EQUAL(0u, paired.remaining(8330000u, gap, false));
  for (const auto refuel : {26699u, 26844u}) {
    PairedPulseClock clock{};
    const uint32_t print = refuel == 26699u ? 26696u : 26836u;
    const uint32_t nextPrint = refuel == 26699u ? 26699u : 26846u;
    clock.started(print * 1000u);
    CHECK(clock.remaining(refuel * 1000u, gap, true) > 0);
    // Replay each late refuel independently as an accepted start.
    clock.started(refuel * 1000u);
    UNSIGNED_LONGS_EQUAL(refuel == 26699u ? 25000u : 23000u,
                        clock.remaining(nextPrint * 1000u, gap, false));
    UNSIGNED_LONGS_EQUAL(0, clock.remaining(refuel * 1000u + gap, gap, false));
  }
}

TEST(PressurePulseFreshness, RefuelQuietIsInsideHalfPeriodAndOnlyRealStartsReanchor) {
  PairedPulseClock clock{};
  const uint32_t t = UINT32_MAX - 137u;
  const uint32_t gap = PairedPulseClock::intervalUs(20);
  UNSIGNED_LONGS_EQUAL(0, clock.remaining(t, gap, false));
  for (unsigned i = 0; i < 20; ++i) {
    const uint32_t now = t + i * gap;
    UNSIGNED_LONGS_EQUAL(0, clock.remaining(now, gap, false));
    clock.started(now);
    UNSIGNED_LONGS_EQUAL(1, clock.remaining(now + 22999, gap, true));
    UNSIGNED_LONGS_EQUAL(0, clock.remaining(now + 23000, gap, true));
    UNSIGNED_LONGS_EQUAL(2000, clock.remaining(now + 23000, gap, false));
    UNSIGNED_LONGS_EQUAL(1, clock.remaining(now + 24999, gap, false));
  }
  UNSIGNED_LONGS_EQUAL(475000, clock.lastUs - t);
  UNSIGNED_LONGS_EQUAL(0, clock.remaining(t + 15000000, gap, false));
  UNSIGNED_LONGS_EQUAL(16667, PairedPulseClock::intervalUs(30));
}

static ReducedHomeTrial::Observation observed(uint8_t ch, int32_t pos) {
  return {ch, pos, 5000, 4, true, true};
}

TEST(PressurePulseFreshness, ReducedHomeReplaysAllTenRecordedPortTrajectoriesOnce) {
  // First through last positions from the five LAB-116 paired trains.
  const int32_t positions[][10] = {
    {12044,12092,12112,12172,12192,12232,12272,12292,12332,12372},
    {6636,6638,6764,6798,6866,6864,6912,6980,7012,7078},
    {12028,12056,12116,12136,12196,12196,12276,12276,12356,12376},
    {6670,6630,6650,6668,6766,6844,6884,6926,6982,7000},
    {11434,11488,11548,11568,11608,11628,11668,11688,11748,11768},
    {6232,6252,6306,6354,6416,6482,6516,6580,6630,6676},
    {11434,11468,11482,11536,11550,11618,11632,11686,11700,11734},
    {6248,6270,6274,6396,6376,6312,6384,6530,6550,6554},
    {11446,11446,11526,11546,11626,11626,11646,11726,11726,11806},
    {6048,6080,6198,6284,6382,6362,6400,6518,6538,6640}
  };
  for (unsigned t = 0; t < 10; ++t) {
    ReducedHomeTrial h;
    const uint8_t ch = t % 2;
    h.begin(ch);
    unsigned homes = 0;
    for (unsigned i = 0; i < 20; ++i) {
      const int32_t pos = positions[t/2*2 + i%2][i/2];
      CHECK_TRUE(h.admit(observed(i%2, pos)));
      h.started(i%2, pos);
      CHECK_FALSE(h.take(ch, 12500, 1));
      h.finished(true);
      CHECK_FALSE(h.take(1-ch, 12500, 1));
      if (h.take(ch, positions[t][i/2], UINT32_MAX - 500u)) {
        ++homes;
        CHECK(i%2 == 1 && i >= 3 && i <= 15);
        h.paused = h.vented = true;
        h.closed(true, 500);
        PressureControlSample s{};
        s.valid = true; s.tickMs = 499;
        h.observeReady(ch, true, 501, s);
        CHECK(h.phase == ReducedHomeTrial::Phase::Recovering);
        s.tickMs = 550;
        h.observeReady(ch, true, 571, s);
        h.observeReady(1-ch, true, 555, s);
        CHECK(h.phase == ReducedHomeTrial::Phase::Recovering);
        h.observeReady(ch, true, 560, s);
        CHECK(h.phase == ReducedHomeTrial::Phase::Ready);
      }
    }
    UNSIGNED_LONGS_EQUAL(1, homes);
    CHECK_TRUE(h.passed());
  }
}

TEST(PressurePulseFreshness, ReducedHomeRejectsStallRevocationUnexpectedOrMissingEvidence) {
  ReducedHomeTrial h;
  CHECK_FALSE(h.take(0,12000,1));
  h.begin(1);
  CHECK_FALSE(h.guard(observed(1, 7401)));
  h.begin(0);
  auto expired = observed(0, 12000);
  expired.live = false;
  CHECK_FALSE(h.guard(expired));
  STRCMP_EQUAL("lease", h.first.reason);
  h.begin(1);
  CHECK_FALSE(h.admit(observed(1,6600))); // wrong first valve
  h.begin(1);
  h.starts = h.completed = 4;
  h.threshold = 6500;
  CHECK_FALSE(h.take(1,6499,100));
  CHECK_TRUE(h.take(1,6500,101));
  auto f = h;
  CHECK_FALSE(f.admit(observed(0,12000))); // pulse during the return
  f = h; f.closed(true,800); CHECK(f.failed()); // no pause / vent witness
  h.vented = h.paused = true;
  f = h; f.closed(false,800); CHECK(f.failed());
  f = h; f.fail(ReducedHomeTrial::Fault::UnexpectedHome); f.closed(true,800); CHECK(f.failed());
  h.closed(true,800);
  CHECK_TRUE(h.admit(observed(0,12000))); // healthy partner remains independently gated
  h.started(0,12000); h.finished(true);
  CHECK_FALSE(h.admit(observed(1,6400))); // selected pressure has not recovered
  h.begin(0);
  h.starts = h.completed = 16;
  CHECK_FALSE(h.admit(observed(0,12000)));
  CHECK(h.fault == ReducedHomeTrial::Fault::NoCrossing);
  h.begin(1);
  h.started(0,12000); h.finished(false);
  CHECK(h.failed());
  CHECK_FALSE(h.passed());
}

TEST(PressurePulseFreshness, InterruptedTrainReplaysLAB118AndLatchesFailureBeforeCommandAcknowledgement) {
  // Recorded starts from collector 2912918595. No post-start positions were
  // exported. The below-limit and over-limit tails are counterfactuals.
  const int32_t positions[] = {12068,6464,12082,6490,12170,6584,12450,5242,12634,5376,
                               12708,5442,12702,5486,12702,5468,12702,5602,12742,5718};
  ReducedHomeTrial h;
  h.begin(1);
  for (unsigned i = 0; i < 20; i++) {
    const auto ch = i % 2;
    CHECK_TRUE(h.admit(observed(ch, positions[i])));
    h.started(ch, positions[i]);
    h.finished(true);
    if (i == 5) {
      LONGS_EQUAL(6584, h.threshold);
      CHECK_TRUE(h.take(1, 6590, 8013));
      h.paused = h.vented = true;
      h.closed(true, 8929);
    }
    if (i == 6) {
      PressureControlSample sample{};
      sample.valid = true; sample.raw = 2067; sample.tickMs = 10157;
      h.observeReady(1, true, 10159, sample);
    }
  }
  CHECK_TRUE(h.guard(observed(0, 12751)));
  CHECK_TRUE(h.guard(observed(0, 13150)));
  CHECK_TRUE(h.passed());
  auto over = observed(0, 13151);
  over.tick = 10538;
  CHECK_FALSE(h.guard(over));
  CHECK_FALSE(h.passed());
  h.fail(ReducedHomeTrial::Fault::Timeout);
  CHECK_FALSE(h.guard(observed(1, 7401)));
  STRCMP_EQUAL("high", h.first.reason);
  LONGS_EQUAL(13151, h.first.sample.position);
  UNSIGNED_LONGS_EQUAL(10538, h.first.sample.tick);
  UNSIGNED_LONGS_EQUAL(0, h.first.sample.channel);
  UNSIGNED_LONGS_EQUAL(20, h.first.done);
  CHECK(h.first.phase == ReducedHomeTrial::Phase::Ready);
  CHECK_TRUE(h.canExportFailure(true, true, true, false));
  CHECK_FALSE(h.canExportFailure(false, true, true, false));
  CHECK_FALSE(h.canExportFailure(true, false, true, false));
  CHECK_FALSE(h.canExportFailure(true, true, false, false));
  CHECK_FALSE(h.canExportFailure(true, true, true, true));
}

TEST(PressurePulseFreshness, GuardSnapshotSurvivesTimerDrainAndFitsSummaryEvenAtTickWrap) {
  ReducedHomeTrial h;
  CHECK_FALSE(h.admit(observed(0,12000)));
  h.begin(1);
  CHECK_FALSE(h.guard(observed(0,12751))); // setup
  LONGS_EQUAL(12750, h.first.cap);
  h.begin(0);
  h.after = 6;
  CHECK_FALSE(h.guard(observed(0,12751))); // print home
  h.begin(1);
  h.after = 6;
  CHECK_FALSE(h.guard(observed(1,7401))); // refuel cap never changes
  h.begin(1);
  h.starts = 1; h.completed = 1;
  CHECK_FALSE(h.admit(observed(1,6801)));
  STRCMP_EQUAL("anchor", h.first.reason);
  h.begin(1);
  auto input = observed(0, 12000);
  input.age = 21;
  CHECK_FALSE(h.guard(input));
  STRCMP_EQUAL("stale", h.first.reason);
  h.begin(1);
  h.after = 16; h.starts = 20; h.completed = 19;
  input = {0, INT32_MIN, UINT32_MAX, UINT32_MAX, false, true};
  CHECK_FALSE(h.guard(input));
  h.finished(true);
  UNSIGNED_LONGS_EQUAL(19, h.first.done);
  UNSIGNED_LONGS_EQUAL(20, h.completed);
  STRCMP_EQUAL("invalid", h.first.reason);
  char buf[DiagnosticResultEmitter::kResultMetricsFrameBudget -
           DiagnosticResultEmitter::kMaxResultNameBytes + 1]{};
  const int n = h.guardMetrics(buf, sizeof(buf), true, 20, 512, 192);
  CHECK(n > 0 && size_t(n) < sizeof(buf));
  STRCMP_CONTAINS("at=4294967295;age=4294967295;valid=0;live=1;started=20;done=19;was=1;cap=13150", buf);
  h.begin(0);
  CHECK_FALSE(h.first.reason);
  CHECK_FALSE(h.first.started);
  CHECK(h.guardMetrics(buf, sizeof(buf), true, 0, 0, 0) < 0);
  CHECK_FALSE(h.guard(observed(0, -1)));
  STRCMP_EQUAL("low", h.first.reason);
  for (const auto* reason : {"safety", "switch", "inner", "vent", "missing", "sensor", "wiring"}) {
    h.begin(1);
    CHECK_FALSE(h.stopFor(reason, observed(1, 6464)));
    CHECK_FALSE(h.stopFor("lease", observed(0, 12200)));
    STRCMP_EQUAL(reason, h.first.reason);
    CHECK_FALSE(h.passed());
    CHECK_FALSE(h.admit(observed(0, 12000)));
  }
}

TEST(PressurePulseFreshness, QualificationNeedsEveryRolloverAndFullSpacing) {
  PressureCadence trace{};
  trace.active = true;
  auto* prior = trace.next(1, 0);
  auto* next = trace.next(0, 0);
  prior->started = next->started = true;
  prior->startUs = UINT32_MAX - 12000u;
  next->startUs = prior->startUs + 25000u;
  CHECK_FALSE(trace.separated(0));
  prior->completed = true;
  CHECK_TRUE(trace.separated(0));
  CHECK_FALSE(trace.separated(1)); // Final timer never rolled over.
  next->completed = true;
  CHECK_TRUE(trace.separated(1));
  for (const auto gap : {0u, 2000u, 24999u, 90000001u, UINT32_MAX}) {
    next->startUs = prior->startUs + gap;
    CHECK_FALSE(trace.separated(1));
  }
}

TEST(PressurePulseFreshness, BusyCounterAndBrokenClockDoNotAdmitAnotherShot) {
  using Clock = PairedPulseClock;
  using Window = Clock::Window;
  CHECK(Clock::check(false, true, 0, 0, 25000) == Window::Fault);
  CHECK(Clock::check(true, false, 0, 69, 0) == Window::Wait);
  CHECK(Clock::check(true, false, 0, 70, 0) == Window::Fault);
  CHECK(Clock::check(true, true, 1, 25, 25000) == Window::Wait);
  CHECK(Clock::check(true, true, 1, 95, 25000) == Window::Fault);
  CHECK(Clock::check(true, true, 0, 25, 25000) == Window::Ready);
}

TEST(PressurePulseFreshness, LostReadingDuringRefuelPreparationCannotFireOrAdvanceClock) {
  PairedPulseClock clock{};
  clock.started(100000);
  read(1, 3000, 123);
  CHECK(poll(1, 123));
  CHECK_FALSE(channels[1].observe(false, 3000, 124, config));
  CHECK_FALSE(pulse(false, true, 125, true));
  UNSIGNED_LONGS_EQUAL(100000, clock.lastUs);
  read(1, 3000, 158);
  CHECK(poll(1, 158));
  CHECK(pulse(false, true, 160, true));
  clock.started(160000);
  UNSIGNED_LONGS_EQUAL(25000, clock.remaining(160000, 25000, false));
  UNSIGNED_LONGS_EQUAL(1, starts[1]);
}
TEST(PressurePulseFreshness, RefuelRequiresItsOwnGoodReadAfterReceiveFailure) { verifyReceiveFailure(1); }

TEST(PressurePulseFreshness, DiagnosticOmissionIsBoundedToOneFreshReadOnTheRequestedPort) {
  read(0, 3000, UINT32_MAX - 2);
  PressureFreshnessProbe probe;
  probe.pending = 0;
  probe.armedAt = UINT32_MAX - 2;
  CHECK_FALSE(probe.omit(1, channels[0].sample, 1));
  CHECK_TRUE(probe.omit(0, channels[0].sample, 1));
  CHECK_TRUE(probe.consumed);
  UNSIGNED_LONGS_EQUAL(UINT32_MAX - 2, probe.lastGood);
  CHECK_FALSE(probe.omit(0, channels[0].sample, 2));
  probe = {};
  probe.pending = 0;
  read(0, 3000, 200);
  CHECK_FALSE(probe.omit(0, channels[0].sample, 200));  // request expired despite live sensor
  CHECK_FALSE(probe.consumed);
  probe.pending = 0;
  probe.armedAt = 221;
  CHECK_FALSE(probe.omit(0, channels[0].sample, 221));  // old sensor despite live request
}

TEST(PressurePulseFreshness, OnTargetCounterRequiresBothChannelsAndRecordsPerPortGaps) {
  read(0, 3000, 100);
  read(1, 3000, 110);
  UNSIGNED_LONGS_EQUAL(2, countEligiblePressureStarts(channels[0].sample, channels[1].sample, true, true, 120));
  UNSIGNED_LONGS_EQUAL(0, countEligiblePressureStarts(channels[0].sample, channels[1].sample, true, true, 121));
  UNSIGNED_LONGS_EQUAL(1, countEligiblePressureStarts(channels[0].sample, channels[1].sample, false, true, 121));
  PressureFreshnessProbe probe;
  probe.previous[0] = probe.previous[1] = UINT32_MAX - 10u;
  probe.measuring = true;
  probe.measurement(0, 9);
  probe.measurement(1, 10);
  UNSIGNED_LONGS_EQUAL(20, probe.maxGap[0]);
  UNSIGNED_LONGS_EQUAL(21, probe.maxGap[1]);
  UNSIGNED_LONGS_EQUAL(0, probe.late[0]);
  UNSIGNED_LONGS_EQUAL(1, probe.late[1]);
}

TEST(PressurePulseFreshness, FailedReceiveCannotNewlyQualifyTheLastGoodReading) {
  // Exact timeline from the failing baseline, with the first ready poll after failure.
  for (unsigned port = 0; port < 2; ++port) {
    read(port, 3000, 100);
    channels[port].observe(false, 3000, 160, config);
    UNSIGNED_LONGS_EQUAL(100, channels[port].sample.tickMs);
    UNSIGNED_LONGS_EQUAL(3000, channels[port].sample.raw);
    CHECK_FALSE(channels[port].sample.valid);
    CHECK_FALSE(poll(port, 160));
    CHECK_FALSE(pulse(port == 0, port == 1, 160, true));
    UNSIGNED_LONGS_EQUAL(0, starts[port]);
  }
}

TEST(PressurePulseFreshness, PairedPulseChecksBothBeforeStartingEitherTimer) {
  for (unsigned failed = 0; failed < 2; ++failed) {
    read(0, 3000, 100);
    read(1, 3000, 100);
    channels[failed].reject(PressureChannel::Reason::Acquisition);  // mux select failed
    read(1 - failed, 3000, 105);
    CHECK_FALSE(pulse(true, true, 105));
    UNSIGNED_LONGS_EQUAL(failed, starts[0]);
    UNSIGNED_LONGS_EQUAL(failed, starts[1]);
    read(failed, 3000, 106);
    CHECK_TRUE(pulse(true, true, 106));
  }
}

TEST(PressurePulseFreshness, NonCurrentSensorStatusCannotRecoverEitherChannel) {
  for (unsigned port = 0; port < 2; ++port) {
    read(port, 3000, 10);
    const auto before = channels[port].sample;
    for (uint16_t status = 1; status <= 3; ++status) {
      read(port, static_cast<uint16_t>((status << 14) | 3000), 10 + status);
      CHECK_FALSE(pulse(port == 0, port == 1, 14));
      UNSIGNED_LONGS_EQUAL(10, channels[port].sample.tickMs);
      UNSIGNED_LONGS_EQUAL(before.avg, channels[port].sample.avg);
    }
    read(port, 3000, 15);
    CHECK_TRUE(pulse(port == 0, port == 1, 15));
  }
}

TEST(PressurePulseFreshness, SilenceExpiresAtPointOfUseIncludingClockRollover) {
  const uint32_t good = UINT32_MAX - 10u;
  for (unsigned port = 0; port < 2; ++port) {
    read(port, 3000, good);
    CHECK_TRUE(poll(port, good));
    CHECK_TRUE(pulse(port == 0, port == 1, good + 20u, true));
    CHECK_FALSE(pulse(port == 0, port == 1, good + 21u, true));
    CHECK_FALSE(pulse(port == 0, port == 1, good + 21u));
    read(port, 3000, good + 22u);
    CHECK_FALSE(pulse(port == 0, port == 1, good + 22u, true));
    CHECK_TRUE(poll(port, good + 22u));
    CHECK_TRUE(pulse(port == 0, port == 1, good + 22u, true));
  }
}

TEST(PressurePulseFreshness, ReadinessCountsDistinctGoodSamplesAndResetsAcrossUnpolledFailure) {
  read(1, 3000, 100);
  CHECK_FALSE(poll(1, 100, 2));
  CHECK_FALSE(poll(1, 105, 2));
  read(1, 3000, 110);
  CHECK_TRUE(poll(1, 110, 2));
  CHECK_TRUE(pulse(false, true, 111, true, 2));
  channels[1].reject(PressureChannel::Reason::Acquisition);
  read(1, 3000, 114);  // Failure and recovery between regulator iterations.
  CHECK_FALSE(pulse(false, true, 114, true, 2));
  CHECK_FALSE(poll(1, 114, 2));
  read(1, 3000, 120);
  CHECK_TRUE(poll(1, 120, 2));
  CHECK_TRUE(pulse(false, true, 120, true, 2));
  read(1, 3100, 122);  // Fresh but outside the regulated target band.
  CHECK_FALSE(pulse(false, true, 122, true, 2));
}

TEST(PressurePulseFreshness, RailsAndForcedFilterRebaseDoNotCountAsFresh) {
  for (uint16_t rejected : {100u, 9000u, 3600u}) {
    PressureChannel sensor;
    sensor.observe(true, 3000, 10, config);
    for (uint32_t now = 11; now <= 14; ++now) {
      sensor.observe(true, rejected, now, config);
      CHECK_FALSE(sensor.sample.freshAt(now));
      UNSIGNED_LONGS_EQUAL(10, sensor.sample.tickMs);
    }
    UNSIGNED_LONGS_EQUAL(rejected, sensor.sample.raw);  // Existing control filter rebased.
    sensor.observe(true, rejected, 15, config);
    CHECK_EQUAL(rejected == 3600, sensor.sample.freshAt(15));
  }
}

TEST(PressurePulseFreshness, ZeroConfiguredStreakStillRequiresOneGoodInBandSample) {
  CHECK_FALSE(poll(0, 0, 0));
  read(0, 3000, 0);  // HAL tick zero is valid.
  CHECK_FALSE(pulse(true, false, 0, true, 0));
  CHECK_TRUE(poll(0, 0, 0));
  CHECK_TRUE(pulse(true, false, 0, true, 0));
}

TEST(PressurePulseFreshness, ServiceMotionClearanceIsOneUseRunBoundAndIndependentOfRenewal) {
  ServiceMotionLease lease;
  lease.beginService(23, 0);
  lease.confirm(100);
  lease.acknowledge(23, 101);
  lease.openGate(110);
  lease.acknowledge(24, 111);
  lease.confirm(120);
  CHECK_FALSE(lease.takeClearance(120));
  lease.acknowledge(23, 121);
  CHECK_TRUE(lease.takeClearance(122));
  lease.acknowledge(23, 123);
  CHECK_FALSE(lease.takeClearance(124));
  lease.end();
  CHECK_FALSE(lease.serviceActive());
}

TEST(PressurePulseFreshness, ServiceMotionExpiryRejectsLateRepliesIncludingAcrossTickWrap) {
  const uint32_t start = UINT32_MAX - 500u;
  ServiceMotionLease lease;
  lease.beginService(7, start);
  lease.confirm(start);
  lease.openGate(start);
  for (unsigned i = 1; i <= 60; ++i) lease.confirm(start + i * 1000u);
  lease.acknowledge(7, start + 60000u);
  CHECK_FALSE(lease.takeClearance(start + 60000u));
  lease.beginService(8, 0);
  lease.confirm(5);
  lease.openGate(10);
  lease.acknowledge(8, 15);
  lease.confirm(1505);
  CHECK_FALSE(lease.takeClearance(1505));
  CHECK_FALSE(lease.live(1506));
}
