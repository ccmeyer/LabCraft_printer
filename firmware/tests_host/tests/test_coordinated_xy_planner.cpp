#include "CoordinatedXyPlanner.h"
#include "CoordinatedXyTimerSchedulePolicy.h"
#include "XyStepTiming.h"
#include "XyHomeTrace.h"
#include "GantryTestHome.h"
#include "MotionUnitScale.h"
#include "CppUTest/TestHarness.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <vector>

namespace {

using namespace CoordinatedXyPlanner;

PlanRequest normalRequest(int64_t dx, int64_t dy) {
  PlanRequest request{};
  request.deltaX = dx;
  request.deltaY = dy;
  request.xLimits = {40000u, 140000u};
  request.yLimits = {40000u, 140000u};
  request.timer = {
      90000000u,
      std::numeric_limits<uint32_t>::max(),
      2000u,
  };
  return request;
}

CoordinatedXyPlan readyPlan(const PlanRequest& request) {
  CoordinatedXyPlan plan{};
  CHECK_EQUAL(static_cast<int>(PlanStatus::Ready),
              static_cast<int>(prepare(request, plan)));
  return plan;
}

std::vector<EdgeEvent> runTrace(const CoordinatedXyPlan& plan,
                                Cursor* finished = nullptr) {
  std::vector<EdgeEvent> events;
  Cursor cursor{};
  const TraceStatus started = begin(plan, cursor);
  if (plan.status == PlanStatus::Immediate) {
    CHECK_EQUAL(static_cast<int>(TraceStatus::Complete),
                static_cast<int>(started));
    if (finished != nullptr) *finished = cursor;
    return events;
  }
  CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
              static_cast<int>(started));
  while (!isComplete(cursor)) {
    EdgeEvent event{};
    CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
                static_cast<int>(currentEvent(cursor, event)));
    events.push_back(event);
    const TraceStatus status = completeCurrentEdge(plan, cursor);
    CHECK_TRUE(status == TraceStatus::Ready ||
               status == TraceStatus::Complete);
  }
  UNSIGNED_LONGS_EQUAL(plan.masterEdges,
                       static_cast<uint32_t>(events.size()));
  UNSIGNED_LONGS_EQUAL(plan.xEdges, cursor.xEmittedEdges);
  UNSIGNED_LONGS_EQUAL(plan.yEdges, cursor.yEmittedEdges);
  if (finished != nullptr) *finished = cursor;
  return events;
}

uint64_t absoluteDifference(uint64_t lhs, uint64_t rhs) {
  return lhs >= rhs ? lhs - rhs : rhs - lhs;
}

void checkCenteredPath(const CoordinatedXyPlan& plan) {
  Cursor cursor{};
  CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
              static_cast<int>(begin(plan, cursor)));
  while (!isComplete(cursor)) {
    const TraceStatus status = completeCurrentEdge(plan, cursor);
    const uint64_t xError = absoluteDifference(
        static_cast<uint64_t>(cursor.xEmittedEdges) * plan.masterEdges,
        static_cast<uint64_t>(cursor.completedMasterEdges) * plan.xEdges);
    const uint64_t yError = absoluteDifference(
        static_cast<uint64_t>(cursor.yEmittedEdges) * plan.masterEdges,
        static_cast<uint64_t>(cursor.completedMasterEdges) * plan.yEdges);
    CHECK_TRUE(xError <= plan.masterEdges / 2u);
    CHECK_TRUE(yError <= plan.masterEdges / 2u);
    CHECK_TRUE(cursor.xAccumulator < plan.masterEdges);
    CHECK_TRUE(cursor.yAccumulator < plan.masterEdges);
    CHECK_TRUE(status == TraceStatus::Ready ||
               status == TraceStatus::Complete);
  }
}

void checkUniformAxisSpacing(const CoordinatedXyPlan& plan,
                             const std::vector<EdgeEvent>& events,
                             EdgeMask axis,
                             uint32_t axisEdges) {
  if (axisEdges < 2u) return;
  const uint32_t minimumGap = plan.masterEdges / axisEdges;
  const uint32_t maximumGap = minimumGap +
      ((plan.masterEdges % axisEdges) != 0u ? 1u : 0u);
  uint32_t previous = 0u;
  bool found = false;
  uint32_t count = 0u;
  for (const EdgeEvent& event : events) {
    if (!contains(event.mask, axis)) continue;
    if (found) {
      const uint32_t gap = event.masterEdgeIndex - previous;
      CHECK_TRUE(gap == minimumGap || gap == maximumGap);
    }
    previous = event.masterEdgeIndex;
    found = true;
    ++count;
  }
  UNSIGNED_LONGS_EQUAL(axisEdges, count);
}

void checkIncidentVector(int64_t dx,
                         int64_t dy,
                         uint32_t expectedMinimumMinorGap,
                         uint32_t expectedMaximumMinorGap) {
  const CoordinatedXyPlan plan = readyPlan(normalRequest(dx, dy));
  const std::vector<EdgeEvent> events = runTrace(plan);
  const bool xMinor = plan.xEdges < plan.yEdges;
  const uint32_t minorEdges = xMinor ? plan.xEdges : plan.yEdges;
  const EdgeMask minorAxis = xMinor ? EdgeMask::X : EdgeMask::Y;
  const uint32_t minimumGap = plan.masterEdges / minorEdges;
  const uint32_t maximumGap = minimumGap +
      ((plan.masterEdges % minorEdges) != 0u ? 1u : 0u);
  UNSIGNED_LONGS_EQUAL(expectedMinimumMinorGap, minimumGap);
  UNSIGNED_LONGS_EQUAL(expectedMaximumMinorGap, maximumGap);
  checkUniformAxisSpacing(plan, events, minorAxis, minorEdges);
  checkCenteredPath(plan);
}

double squaredRateForArr(const CoordinatedXyPlan& plan, uint32_t arr) {
  const double rate = static_cast<double>(plan.timer.inputClockHz) /
      (static_cast<double>(arr) + 1.0);
  return rate * rate;
}

void checkAccelerationBound(const CoordinatedXyPlan& plan) {
  const std::vector<EdgeEvent> events = runTrace(plan);
  auto checkRamp = [&](uint32_t first, uint32_t count, uint32_t endpointArr) {
    if (count == 0u) return;
    const uint32_t window = std::max(
        1u, (count + NormalizedCosineProfile::kLutIntervals - 1u) /
                NormalizedCosineProfile::kLutIntervals);
    for (uint32_t offset = 0u; offset + window <= count; ++offset) {
      const uint32_t end = offset + window;
      const uint32_t firstArr = events[first + offset].arr;
      const uint32_t lastArr =
          end == count ? endpointArr : events[first + end].arr;
      const double acceleration = std::abs(
          squaredRateForArr(plan, lastArr) -
          squaredRateForArr(plan, firstArr)) /
          (2.0 * static_cast<double>(window));
      CHECK_COMPARE(
          acceleration, <=,
          static_cast<double>(plan.masterAccelerationCapEdgesPerSec2));
    }
  };
  checkRamp(0u, plan.accelerationEdges, plan.targetArr);
  checkRamp(plan.accelerationEdges + plan.cruiseEdges,
            plan.decelerationEdges,
            plan.startArr);
}

}  // namespace

TEST_GROUP(CoordinatedXyPlanner) {
};

TEST(CoordinatedXyPlanner, RepeatHomeSeparatesSettlingAndScoresFullSpans) {
  unsigned calls = 0, scores = 0;
  const bool pass = XyHomeTrace::repeat([&](unsigned seq, XyHomeTrace::Reading& sample) {
    CHECK_EQUAL(calls, seq);
    ++calls;
    sample.x = seq ? int32_t(seq) - 2 : 99999;
    sample.y = seq ? (seq == 10 ? -13 : 12) : -99999;
    return true;
  }, [&](unsigned dx, unsigned dy, bool ok) {
    ++scores;
    CHECK_EQUAL(9, dx);
    CHECK_EQUAL(25, dy);
    return ok;
  });
  CHECK(pass);
  CHECK_EQUAL(11, calls);
  CHECK_EQUAL(1, scores);
}

TEST(CoordinatedXyPlanner, RepeatStopsAtFirstExcessSpanOrIncompleteHome) {
  for (unsigned mode = 0; mode < 4; ++mode) {
    unsigned calls = 0, scores = 0;
    const bool pass = XyHomeTrace::repeat([&](unsigned seq, XyHomeTrace::Reading& sample) {
      ++calls;
      if (mode == 0 || (mode == 1 && seq == 5)) return false;
      int32_t pos = seq == 2 ? -13 : seq == 3 ? 13 : 0;
      if (mode == 2) sample.x = pos;
      if (mode == 3) sample.y = pos;
      return true;
    }, [&](unsigned dx, unsigned dy, bool ok) {
      ++scores;
      CHECK_FALSE(ok);
      CHECK_EQUAL(26, dx + dy);
      return true;
    });
    CHECK_FALSE(pass);
    CHECK_EQUAL(mode == 0 ? 1 : mode == 1 ? 6 : 4, calls);
    CHECK_EQUAL(mode >= 2 ? 1 : 0, scores);
  }
}

TEST(CoordinatedXyPlanner, RepeatRequiresFreshFineStopAndReleasedSwitch) {
  struct Snapshot {
    bool success = true;
    struct { bool valid = true; unsigned generation = 1; } fine;
    struct { bool initial = false, finalRaw = false, saturated = false, fineSeen = true; } trace;
    unsigned moveTimeoutCount = 0, moveStartFailureCount = 0;
    int startPositionSteps = 0, finalBackoffPositionSteps = 250, endPositionSteps = 250;
  } s;
  XyHomeTrace::RepeatAxis axis{};
  CHECK(axis.accept(s, true, 250));
  ++s.fine.generation;
  CHECK_FALSE(axis.accept(s, false, 250));
  s.startPositionSteps = 250;
  CHECK(axis.accept(s, false, 250));
  CHECK_FALSE(axis.accept(s, false, 250));
  ++s.fine.generation;
  for (unsigned fault = 0; fault < 10; ++fault) {
    auto bad = s;
    switch (fault) {
      case 0: bad.trace.initial = true; break;
      case 1: bad.trace.finalRaw = true; break;
      case 2: bad.trace.fineSeen = false; break;
      case 3: bad.trace.saturated = true; break;
      case 4: bad.fine.valid = false; break;
      case 5: bad.finalBackoffPositionSteps--; break;
      case 6: bad.endPositionSteps--; break;
      case 7: bad.moveStartFailureCount++; break;
      case 8: bad.moveTimeoutCount++; break;
      case 9: bad.success = false; break;
    }
    CHECK_FALSE(axis.accept(bad, false, 250));
  }
  CHECK(axis.accept(s, false, 250));
}

TEST(CoordinatedXyPlanner, Guarded2097RequiresRawConfirmedAndHandledSameFineMove) {
  XyHomeTrace::FineSeek s{};
  s.assertion(11, 38);
  s.assertion(11, 32);  // bounce
  s.confirmation(10, -4);
  s.finish(11, true, -6);
  CHECK_FALSE(s.valid);
  s.confirmation(11, -4);
  s.finish(11, false, -6);
  CHECK_FALSE(s.valid);
  s.finish(11, true, -6);
  CHECK(s.valid);
  LONGS_EQUAL(38, s.raw);
  LONGS_EQUAL(-4, s.confirmed);
  s.finish(12, true, -6);
  CHECK_FALSE(s.valid);
  s.assertion(12, 25);
  s.confirmation(12, 27);
  s.finish(12, true, 0);
  CHECK_FALSE(s.valid);
  s.assertion(13, 28);
  s.confirmation(13, -18);
  s.finish(13, true, -16);
  CHECK_FALSE(s.valid);
}

TEST(CoordinatedXyPlanner, Guarded2097IsolatesPairsAndPreservesFailedCombinedResult) {
  // Positive entries are homes, zero is the short anchor move, negative
  // entries stand for X, Y and diagonal pairs in that order.
  const int order[] = {1,2,3,0,-1,4,0,-2,5,0,-3,6,0,-1,-2,-3,7,8};
  const unsigned count = sizeof(order) / sizeof(order[0]);
  for (unsigned fail = 0; fail <= count; ++fail) {
    unsigned index = 0;
    auto event = [&](int code) {
      CHECK(index < count);
      LONGS_EQUAL(order[index], code);
      return index++ != fail;
    };
    bool scored = false;
    const bool complete = XyHomeTrace::run(
        [&](unsigned seq, XyHomeTrace::Reading&) { return event(int(seq)); },
        [&]() { return event(0); }, [&](unsigned axis) { return event(-1-int(axis)); },
        [&](unsigned x, unsigned y, bool ok) { scored = true; return ok && x == 0 && y == 0; });
    CHECK_EQUAL(fail == count, complete);
    CHECK_EQUAL(complete, scored);
    LONGS_EQUAL(fail < count ? fail+1 : count, index);
  }
  for (unsigned stage = 2; stage <= 8; ++stage) {
    for (int delta : {-28, -26, -25, 25, 26, 28}) {
      unsigned last = 0;
      bool scored = false;
      const bool expect = delta >= -25 && delta <= 25;
      CHECK_EQUAL(expect, XyHomeTrace::run(
          [&](unsigned seq, XyHomeTrace::Reading& s) {
            last = seq;
            s.x = -4 + (stage == seq ? delta : 0);
            s.y = 2 - (stage == seq ? delta : 0);
            return true;
          }, [] { return true; }, [](unsigned) { return true; },
          [&](unsigned x, unsigned y, bool ok) {
            scored = true;
            CHECK_EQUAL(expect, ok);
            if (stage == 7) {
              LONGS_EQUAL(std::abs(delta), x);
              LONGS_EQUAL(std::abs(delta), y);
            }
            return ok;
          }));
      CHECK(scored);
      LONGS_EQUAL(expect || stage >= 7 ? 8 : stage, last);
    }
  }
  // Both baseline offsets can be within 25 of the reference while their span fails.
  CHECK_FALSE(XyHomeTrace::run([](unsigned seq, XyHomeTrace::Reading& s) {
    s.y = seq == 2 ? -14 : seq == 3 ? 14 : 0;
    return true;
  }, [] { FAIL("baseline failure must prevent travel"); return true; },
  [](unsigned) { return true; }, [](unsigned, unsigned, bool ok) { return ok; }));
}

TEST(CoordinatedXyPlanner, ProductionBackoffPreservesTheBoundedLimitCrossing) {
  using namespace GantryTestHome;
  CHECK_TRUE(readyForApproach(250, false));
  CHECK_FALSE(readyForApproach(250, true));
  CHECK_FALSE(readyForApproach(100, false));
  CHECK_FALSE(readyForCrossing(250, false));
  CHECK_FALSE(readyForCrossing(100, true));
  CHECK_FALSE(readyForCrossing(99, false));
  CHECK_TRUE(readyForCrossing(100, false));
  LONGS_EQUAL(200, crossingWindow);
  LONGS_EQUAL(-100, crossingStart - crossingWindow);
  UNSIGNED_LONGS_EQUAL(125, MotionUnitScale::toNativeStepCycles(position));
}

TEST(CoordinatedXyPlanner, Guarded2097UsesProductionHomeAndOnlyPositionsYBeforeTravel) {
  UNSIGNED_LONGS_EQUAL(10000, GantryTestHome::fastHz);
  UNSIGNED_LONGS_EQUAL(1000, GantryTestHome::slowHz);
  UNSIGNED_LONGS_EQUAL(1000, GantryTestHome::backoffSteps);
  LONGS_EQUAL(250, GantryTestHome::position);
  const auto anchor = readyPlan(normalRequest(0, 500 - GantryTestHome::position));
  UNSIGNED_LONGS_EQUAL(250, anchor.masterEdges);
}

TEST(CoordinatedXyPlanner, Guarded2097DistinguishesPlannedTimingFromRestartsAcrossDwtWrap) {
  constexpr int dx = 44000 - GantryTestHome::position;
  const int geometry[][2] = {{dx, 0}, {0, 33500}, {dx, 33500}};
  for (auto& pair : geometry) for (int dir : {-1, 1}) {
    const auto plan = readyPlan(normalRequest(dir * pair[0], dir * pair[1]));
    const auto events = runTrace(plan);
    UNSIGNED_LONGS_EQUAL(10000, plan.accelerationEdges);
    UNSIGNED_LONGS_EQUAL(10000, plan.decelerationEdges);
    UNSIGNED_LONGS_EQUAL(2249, plan.targetArr);
    for (uint32_t count : {1124u, 1125u}) {
      XyStepTiming::Capture capture{};
      uint32_t cycle = UINT32_MAX - 500000u, restarts = 0;
      for (size_t i = 0; i < events.size(); ++i) {
        const auto& e = events[i];
        const bool last = i + 1 == events.size();
        const auto decision = CoordinatedXyTimerSchedulePolicy::decide(
            true, last, true, count, last ? e.arr : events[i + 1].arr, false);
        cycle += 2u * (e.arr + 1u);
        capture.edge(static_cast<uint8_t>(e.phase), cycle, e.arr, count, decision.rearm, last);
        if (!last) capture.irqExit(3000);
        if (decision.rearm) { ++restarts; cycle += 2 * count; }
      }
      CHECK(capture.complete(plan.accelerationEdges, plan.cruiseEdges, plan.decelerationEdges, restarts));
      const auto& cruise = capture.phases[1];
      UNSIGNED_LONGS_EQUAL(plan.cruiseEdges * 2250u, cruise.ticks);
      UNSIGNED_LONGS_EQUAL(plan.cruiseEdges * 3000u, cruise.irqTotal);
      UNSIGNED_LONGS_EQUAL(count, cruise.cntMin);
      UNSIGNED_LONGS_EQUAL(count, cruise.cntMax);
      UNSIGNED_LONGS_EQUAL(count == 1124 ? 4500 : 6750, cruise.shortest);
      UNSIGNED_LONGS_EQUAL(cruise.shortest, cruise.longest);
      UNSIGNED_LONGS_EQUAL(cruise.shortest * cruise.intervals, cruise.cycles);
      CHECK(count == 1124 ? restarts == 0 : cruise.restarts >= plan.cruiseEdges - 1);
      char row[208]{};
      const int length = XyStepTiming::format(row, sizeof(row), 6, 1, cruise);
      CHECK(length > 0 && length < int(sizeof(row)));
    }
  }
}

TEST(CoordinatedXyPlanner, Guarded2097RejectsMissingIrqAndOverflow) {
  XyStepTiming::Capture c{};
  c.edge(0, 12, 10, 1, false, false);
  c.edge(0, 24, 10, 1, false, false);
  CHECK(c.invalid);
  c = {};
  c.edge(0, 10, 10, 1, false, false);
  c.irqExit(UINT32_MAX);
  c.edge(0, 25, 10, 1, false, false);
  c.irqExit(1);
  CHECK(c.invalid);
  CHECK_FALSE(c.complete(2, 2, 2, 0));
}

TEST(CoordinatedXyPlanner, ZeroMoveAndInvalidRequestsHaveExplicitResults) {
  CoordinatedXyPlan plan{};
  PlanRequest request{};
  CHECK_EQUAL(static_cast<int>(PlanStatus::Immediate),
              static_cast<int>(prepare(request, plan)));
  Cursor cursor{};
  CHECK_EQUAL(static_cast<int>(TraceStatus::Complete),
              static_cast<int>(begin(plan, cursor)));

  request = normalRequest(std::numeric_limits<int64_t>::min(), 1);
  CHECK_EQUAL(static_cast<int>(PlanStatus::ArithmeticOverflow),
              static_cast<int>(prepare(request, plan)));
  request = normalRequest(
      static_cast<int64_t>(std::numeric_limits<uint32_t>::max()) + 1, 1);
  CHECK_EQUAL(static_cast<int>(PlanStatus::OutOfRange),
              static_cast<int>(prepare(request, plan)));
  request = normalRequest(1000, 0);
  request.xLimits.maxRateHz = 0u;
  CHECK_EQUAL(static_cast<int>(PlanStatus::InvalidLimits),
              static_cast<int>(prepare(request, plan)));
  request = normalRequest(1000, 0);
  request.timer.minEdgeIntervalNs = 0u;
  CHECK_EQUAL(static_cast<int>(PlanStatus::InvalidLimits),
              static_cast<int>(prepare(request, plan)));
}

TEST(CoordinatedXyPlanner, CenteredDdaIsExactAndUniformExhaustively) {
  for (uint32_t x = 0u; x <= 64u; ++x) {
    for (uint32_t y = 0u; y <= 64u; ++y) {
      if (x == 0u && y == 0u) continue;
      const CoordinatedXyPlan plan = readyPlan(normalRequest(x, y));
      const std::vector<EdgeEvent> events = runTrace(plan);
      checkCenteredPath(plan);
      checkUniformAxisSpacing(plan, events, EdgeMask::X, plan.xEdges);
      checkUniformAxisSpacing(plan, events, EdgeMask::Y, plan.yEdges);
    }
  }
}

TEST(CoordinatedXyPlanner, ShallowIncidentVectorsHaveRequiredEdgeGaps) {
  for (int signX : {-1, 1}) {
    for (int signY : {-1, 1}) {
      checkIncidentVector(signX * 17100, signY * 4470, 3u, 4u);
      checkIncidentVector(signX * 4470, signY * 17100, 3u, 4u);
      checkIncidentVector(signX * 17100, signY * 2054, 8u, 9u);
      checkIncidentVector(signX * 2054, signY * 17100, 8u, 9u);
      checkIncidentVector(signX * 100, signY * 19574, 195u, 196u);
      checkIncidentVector(signX * 19574, signY * 100, 195u, 196u);
    }
  }
}

TEST(CoordinatedXyPlanner, DirectionChangesDoNotChangeEdgeTrace) {
  const CoordinatedXyPlan forward = readyPlan(normalRequest(4470, 17100));
  const CoordinatedXyPlan reverse = readyPlan(normalRequest(-4470, -17100));
  const std::vector<EdgeEvent> forwardEvents = runTrace(forward);
  const std::vector<EdgeEvent> reverseEvents = runTrace(reverse);
  UNSIGNED_LONGS_EQUAL(
      static_cast<uint32_t>(forwardEvents.size()),
      static_cast<uint32_t>(reverseEvents.size()));
  for (uint32_t index = 0u; index < forwardEvents.size(); ++index) {
    UNSIGNED_LONGS_EQUAL(
        forwardEvents[index].masterEdgeIndex,
        reverseEvents[index].masterEdgeIndex);
    CHECK_EQUAL(static_cast<int>(forwardEvents[index].mask),
                static_cast<int>(reverseEvents[index].mask));
    UNSIGNED_LONGS_EQUAL(forwardEvents[index].arr,
                         reverseEvents[index].arr);
  }
}

TEST(CoordinatedXyPlanner, ProductionGeometryHasFrozenActiveEdgeTotals) {
  struct Totals {
    uint32_t moves = 0u;
    uint32_t xEdges = 0u;
    uint32_t yEdges = 0u;
    uint32_t masterEdges = 0u;
  };
  const int32_t vectors[][2] = {
      {20000, 0},
      {0, 20000},
      {20000, 20000},
      {5000, 20000},
      {-8416, -30000},
  };
  for (uint32_t rate : {10000u, 40000u}) {
    Totals totals{};
    for (const auto& vector : vectors) {
      for (int direction : {1, -1}) {
        PlanRequest request =
            normalRequest(direction * vector[0], direction * vector[1]);
        request.requestedMasterRateHz = rate;
        const CoordinatedXyPlan plan = readyPlan(request);
        ++totals.moves;
        totals.xEdges += plan.xEdges;
        totals.yEdges += plan.yEdges;
        totals.masterEdges += plan.masterEdges;
      }
    }
    UNSIGNED_LONGS_EQUAL(10u, totals.moves);
    UNSIGNED_LONGS_EQUAL(106832u, totals.xEdges);
    UNSIGNED_LONGS_EQUAL(180000u, totals.yEdges);
    UNSIGNED_LONGS_EQUAL(220000u, totals.masterEdges);
  }
}

TEST(CoordinatedXyPlanner, ShallowSuiteTotalsAreFrozenAtBothRates) {
  const int32_t vectors[][2] = {
      {17100, 4470},
      {17100, 2054},
      {100, 19574},
      {4470, 17100},
      {2054, 17100},
      {19574, 100},
  };
  for (uint32_t rate : {10000u, 40000u}) {
    uint32_t xEdges = 0u;
    uint32_t yEdges = 0u;
    uint32_t masterEdges = 0u;
    for (const auto& vector : vectors) {
      for (int direction : {1, -1}) {
        PlanRequest request =
            normalRequest(direction * vector[0], direction * vector[1]);
        request.requestedMasterRateHz = rate;
        const CoordinatedXyPlan plan = readyPlan(request);
        xEdges += plan.xEdges;
        yEdges += plan.yEdges;
        masterEdges += plan.masterEdges;
      }
    }
    UNSIGNED_LONGS_EQUAL(120796u, xEdges);
    UNSIGNED_LONGS_EQUAL(120796u, yEdges);
    UNSIGNED_LONGS_EQUAL(215096u, masterEdges);
  }
}

TEST(CoordinatedXyPlanner, TimerUsesOneCallbackPerActiveEdge) {
  PlanRequest request = normalRequest(30000, 8416);
  request.requestedMasterRateHz = 40000u;
  const CoordinatedXyPlan plan = readyPlan(request);
  UNSIGNED_LONGS_EQUAL(40000u, plan.masterRateHz);
  UNSIGNED_LONGS_EQUAL(2249u, plan.targetArr);
  UNSIGNED_LONGS_EQUAL(11245u, plan.startArr);
  UNSIGNED_LONGS_EQUAL(10000u, plan.accelerationEdges);
  UNSIGNED_LONGS_EQUAL(10000u, plan.cruiseEdges);
  UNSIGNED_LONGS_EQUAL(10000u, plan.decelerationEdges);
  checkAccelerationBound(plan);

  request.requestedMasterRateHz = 10000u;
  const CoordinatedXyPlan slow = readyPlan(request);
  UNSIGNED_LONGS_EQUAL(8999u, slow.targetArr);
}

TEST(CoordinatedXyPlanner, UnequalAxisLimitsScaleEdgeRatesAndAcceleration) {
  PlanRequest request = normalRequest(20000, 5000);
  request.requestedMasterRateHz = 40000u;
  request.xLimits = {30000u, 120000u};
  request.yLimits = {40000u, 140000u};
  const CoordinatedXyPlan plan = readyPlan(request);
  UNSIGNED_LONGS_EQUAL(30000u, plan.masterRateHz);
  UNSIGNED_LONGS_EQUAL(30000u, plan.xRateHz);
  UNSIGNED_LONGS_EQUAL(7500u, plan.yRateHz);
  UNSIGNED_LONGS_EQUAL(120000u, plan.masterAccelerationEdgesPerSec2);
  UNSIGNED_LONGS_EQUAL(30000u, plan.yAccelerationEdgesPerSec2);
  checkAccelerationBound(plan);
}

TEST(CoordinatedXyPlanner, CursorCachingAndBusyStateAreDeterministic) {
  const CoordinatedXyPlan plan = readyPlan(normalRequest(100, 19574));
  Cursor first{};
  Cursor second{};
  CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
              static_cast<int>(begin(plan, first)));
  CHECK_EQUAL(static_cast<int>(TraceStatus::Busy),
              static_cast<int>(begin(plan, first)));
  CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
              static_cast<int>(begin(plan, second)));
  while (!isComplete(first)) {
    EdgeEvent lhs{};
    EdgeEvent rhs{};
    CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
                static_cast<int>(currentEvent(first, lhs)));
    CHECK_EQUAL(static_cast<int>(TraceStatus::Ready),
                static_cast<int>(currentEvent(second, rhs)));
    CHECK_EQUAL(static_cast<int>(lhs.mask), static_cast<int>(rhs.mask));
    UNSIGNED_LONGS_EQUAL(lhs.arr, rhs.arr);
    CHECK_EQUAL(static_cast<int>(completeCurrentEdge(plan, first)),
                static_cast<int>(completeCurrentEdge(plan, second)));
  }
}

TEST(CoordinatedXyPlanner, ExplicitResumeRateStartsAtThreeKilohertz) {
  PlanRequest request = normalRequest(20000, 20000);
  request.requestedMasterRateHz = 40000u;
  request.initialMasterRateHz = 3000u;
  CoordinatedXyPlan plan{};
  CHECK_EQUAL(static_cast<int>(PlanStatus::Ready),
              static_cast<int>(prepare(request, plan)));
  UNSIGNED_LONGS_EQUAL(3000u, plan.initialMasterRateHz);
  UNSIGNED_LONGS_EQUAL(29999u, plan.startArr);
  CHECK_TRUE(plan.startArr > plan.targetArr);
  CHECK_TRUE(plan.accelerationEdges < plan.masterEdges / 2u);
}

TEST(CoordinatedXyPlanner, ResumeRateClampsToShortMovePeak) {
  PlanRequest request = normalRequest(10, 10);
  request.requestedMasterRateHz = 2000u;
  request.initialMasterRateHz = 3000u;
  CoordinatedXyPlan plan{};
  CHECK_EQUAL(static_cast<int>(PlanStatus::Ready),
              static_cast<int>(prepare(request, plan)));
  UNSIGNED_LONGS_EQUAL(plan.masterRateHz, plan.initialMasterRateHz);
  UNSIGNED_LONGS_EQUAL(0u, plan.accelerationEdges);
  UNSIGNED_LONGS_EQUAL(plan.targetArr, plan.startArr);
}
