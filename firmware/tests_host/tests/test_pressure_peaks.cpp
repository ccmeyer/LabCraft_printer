#include "CppUTest/TestHarness.h"
#include "PressurePeaks.h"
#include "PressurePerformance.h"
#include <initializer_list>

using PressurePeaks::Recorder;
TEST_GROUP(PressurePeaks) {};

namespace {
PressureAdmission good(uint32_t ms) {
  return {ms, ms - 3u, true, true, true};
}

void fire(Recorder& r, uint32_t us) {
  const unsigned port = r.completed & 1u;
  const auto s = good(us / 1000u);
  r.poll(port, s, true);
  r.started(port, s, s.now, us);
  r.finish(port, true);
}
}

TEST(PressurePeaks, ProductionCountsWater96AndRepeatedLongTrainsWithoutSingleTrainWindows) {
  using namespace PressurePerformance;
  Recorder peaks{};
  Measurements data{};
  uint32_t ms = 0;
  auto train = [&](unsigned pairs) {
    data.newTrain();
    peaks.begin(PressurePeaks::requestedPairs(true, 20, pairs, false));
    for (unsigned i = 0; i < 2 * pairs; ++i) {
      data.pulse(i % 2, {ms * 1000u, ms});
      ms += 25;
    }
    ms += 750;  // Inter-well delay must stay out of within-train timing.
  };
  for (unsigned well = 0; well < 96; ++well) train(10);
  LONGS_EQUAL(960, data.starts[0]);
  LONGS_EQUAL(960, data.starts[1]);
  LONGS_EQUAL(96 * 19, data.times[PhaseGap].stats.count);
  LONGS_EQUAL(96 * 9, data.times[PulseP].stats.count);
  LONGS_EQUAL(96 * 9, data.times[PulseR].stats.count);
  train(200);
  train(200);
  data.finish();
  CHECK(peaks.complete(data.starts[0], data.starts[1]));
  LONGS_EQUAL(0, peaks.pairs);
  LONGS_EQUAL(25000, data.times[PhaseGap].stats.high);
  LONGS_EQUAL(50000, data.times[PulseR].stats.high);
  LONGS_EQUAL(0, data.errors);
}

TEST(PressurePeaks, MatchesAllIntervalsOfFullTrainAndRetainsFirstTie) {
  uint32_t stamps[400]{};
  stamps[0] = UINT32_MAX - 5000000u;
  Recorder r{};
  r.begin(200);
  uint32_t maxima[3]{}, counts[3]{}, ends[3]{};
  for (unsigned i = 0; i < 400; ++i) {
    if (i) {
      const unsigned k = i % 173;
      stamps[i] = stamps[i-1] + (k == 26 ? 26019u : k == 27 ? 94981u : k == 28 ? 30019u : 25000u);
    }
    fire(r, stamps[i]);
  }
  CHECK(r.complete(200, 200));
  CHECK_FALSE(r.complete(199, 200));
  for (unsigned j = 0; j < 3; ++j) {
    const unsigned step = j ? 2 : 1;
    for (unsigned i = j ? j + 1 : 1; i < 400; i += step) {
      const uint32_t gap = stamps[i] - stamps[i-step];
      if (gap > (j ? 110000u : 75000u)) ++counts[j];
      if (gap > maxima[j]) { maxima[j] = gap; ends[j] = i; }
    }
    LONGS_EQUAL(counts[j], r.over[j]);
    for (unsigned k = 0; k < step; ++k) {
      const auto& p = r.window[2*j-k];
      const unsigned i = ends[j]-k;
      LONGS_EQUAL(i+1, p.ordinal);
      UNSIGNED_LONGS_EQUAL(stamps[i], p.startUs);
      LONGS_EQUAL(stamps[i]-stamps[i-1], p.gapUs);
    }
  }
}

TEST(PressurePeaks, WaitClassesSurviveTickWrapAndAgreeWithCadence) {
  Recorder r{};
  r.begin(10);
  fire(r, UINT32_MAX - 50);
  PressureCadencePulse row{};
  auto poll = [&](uint32_t ms, bool fresh, bool independent, bool ready) {
    const PressureAdmission s{ms, ms-3u, true, fresh, independent};
    row.observe(s, ready);
    r.poll(1, s, ready);
  };
  poll(UINT32_MAX - 10u, true, false, false);
  poll(4, false, true, false);
  poll(8, false, false, false);
  poll(10, true, true, true);
  const auto last = good(12);
  row.observe(last, true);
  r.started(1, last, 13, 74949);
  r.finish(1, true);
  for (unsigned i = 2; i < 20; ++i) fire(r, 74949 + (i-1) * 35000);
  CHECK(r.complete(10, 10));
  const auto& p = r.window[0];
  LONGS_EQUAL(2, p.ordinal);
  LONGS_EQUAL(75000, p.gapUs);
  LONGS_EQUAL(4, p.ageMs);
  LONGS_EQUAL(15, p.reasons);
  LONGS_EQUAL(15, p.waitMs[1]);
  for (unsigned i = 0; i < 4; ++i) LONGS_EQUAL(row.waitMs[i], p.waitMs[i]);
  for (auto count : r.over) LONGS_EQUAL(0, count);
  LONGS_EQUAL(2, r.window[1].ordinal);
  LONGS_EQUAL(3, r.window[2].ordinal);
  LONGS_EQUAL(4, r.window[4].ordinal);
}

TEST(PressurePeaks, RefuseLostTimerOutOfOrderMissingExtraOrMixedTrains) {
  Recorder r{};
  CHECK(r.complete(0, 0));
  r.begin(10);
  for (unsigned i = 0; i < 19; ++i) fire(r, 25000*i);
  CHECK_FALSE(r.complete(10, 10));
  auto trial = r;
  trial.started(1, good(1), 1, 475000);
  CHECK_FALSE(trial.complete(10, 10));
  trial.finish(1, false);
  CHECK(trial.failed);
  LONGS_EQUAL(19, trial.completed);
  trial = r;
  trial.finish(1, true);
  CHECK(trial.failed);
  trial = r;
  trial.started(0, good(1), 1, 475000);
  CHECK(trial.failed);
  trial = r;
  trial.started(1, good(1), 1, 475000);
  trial.finish(0, true);
  CHECK(trial.failed);
  trial = r;
  trial.begin(10);
  CHECK(trial.failed);
  fire(r, 475000);
  CHECK(r.complete(10, 10));
  fire(r, 500000);
  CHECK_FALSE(r.complete(10, 10));
}

TEST(PressurePeaks, RejectUnrepresentableWaitAgeFreshnessAndSpacing) {
  Recorder r{};
  r.begin(10);
  r.poll(0, good(0), false);
  r.poll(0, good(65535), false);
  CHECK_FALSE(r.failed);
  r.poll(0, good(65536), true);
  CHECK(r.failed);
  r = {};
  r.begin(200);
  fire(r, 100);
  for (auto us : {25099u, 90000101u}) {
    auto trial = r;
    fire(trial, us);
    CHECK(trial.failed);
  }
  auto trial = r;
  trial.started(1, good(22), 40, 25100);
  CHECK(trial.failed);
  trial = r;
  auto stale = good(22);
  stale.fresh = false;
  trial.started(1, stale, 22, 25100);
  CHECK(trial.failed);
  r.started(1, good(22), 39, 25100);
  CHECK_FALSE(r.failed);
}
