#include "CppUTest/TestHarness.h"
#include "PressureChannel.h"
#include "PressureFreshnessProbe.h"
#include "PressureCadence.h"
#include "PressureQualification.h"
#include <initializer_list>

TEST_GROUP(SetupObservation) {};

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
  row->timerStarted(sample, 184);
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
  row->timerStarted(sample, 14);
  UNSIGNED_LONGS_EQUAL(10, row->waitMs[static_cast<unsigned>(PressureWait::Freshness)]);
  UNSIGNED_LONGS_EQUAL(10, row->waitMs[static_cast<unsigned>(PressureWait::Mixed)]);
  UNSIGNED_LONGS_EQUAL(21, row->firstAge);
  for (unsigned i = 1; i < PressureCadence::Capacity; ++i) CHECK(trace.next(i % 2, i));
  POINTERS_EQUAL(nullptr, trace.next(0, 21));
  CHECK(trace.overflow);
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
