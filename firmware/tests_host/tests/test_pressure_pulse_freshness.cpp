#include "CppUTest/TestHarness.h"
#include "PressureChannel.h"
#include "PressureFreshnessProbe.h"
#include "PressureCadence.h"
#include "PressureQualification.h"
#include "DiagnosticResultEmitter.h"
#include <initializer_list>

#include "PressureLimitTrial.h"

TEST_GROUP(SetupObservation) {};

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
