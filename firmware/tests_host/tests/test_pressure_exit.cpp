#include "CppUTest/TestHarness.h"
#include "PressureExit.h"
#include <cstdio>

namespace {
using PressureExit::Recorder;

struct Example {
  Recorder r{};
  PressureControlSample sample{};
  uint32_t origin = UINT32_MAX - 15;
  void begin() {
    sample.valid = true;
    sample.tickMs = origin;
    sample.incomingRaw = 1638;
    r.bind(75);
    r.begin(origin, 60500, 101, 9, UINT32_MAX - 1, 764, 2075, sample);
  }
  void read(uint32_t serial, uint32_t elapsed, bool vacuum) {
    r.start(serial, origin + elapsed);
    r.finish(serial, origin + elapsed + 1, vacuum, sample);
  }
  void switchMode() {
    read(UINT32_MAX, 5, true);
    read(0, 10, true);
    r.handoff(0, origin + 12);
  }
  void complete() {
    r.open(origin + 18, true);
    r.arm(origin + 20, 20000, 40000, 4488);
    r.observe(origin + 530, 500, 500, 19500, 19500);
    r.start(100, origin + 531);
    r.close(100, origin + 532, true, 0);
    r.finish(100, origin + 533, false, sample);
    UNSIGNED_LONGS_EQUAL(0, r.slots[3].serial);
    read(299, 1521, false);
    read(300, 1526, false);
    r.settle(50, 1000, true);
    r.publish(origin + 1533, 300, 2075, 9, 9);
  }
};

// Exercise the exact target format strings, including maximum-width fields.
unsigned lines(const Recorder& exits) {
  const unsigned long session = UINT32_MAX, generation = UINT32_MAX;
  char text[256]{};
  unsigned line = 100;
#define REPORT(format, ...) do { \
    int length = std::snprintf(text, sizeof(text), "[Perf] %u " format "\r\n", line++, __VA_ARGS__); \
    CHECK(length > 0 && size_t(length) < sizeof(text)); \
  } while (0)
#include "PressureExitReport.inc"
#undef REPORT
  return line - 100;
}
}

TEST_GROUP(PressureExitRecord) {};

TEST(PressureExitRecord, BootBoundEmptySessionAndConflictingHello) {
  Recorder r{};
  CHECK_FALSE(r.complete());
  r.bind(77);
  r.bind(77);
  CHECK(r.complete());
  CHECK_EQUAL(1, lines(r));
  r.bind(78);
  CHECK_FALSE(r.complete());
}

TEST(PressureExitRecord, FencesAtEntryAndClosureAndBothWraps) {
  Example e;
  e.begin();
  e.r.finish(UINT32_MAX - 1, e.origin + 1, true, e.sample);
  e.switchMode();
  e.read(1, 15, false);
  e.complete();
  CHECK(e.r.complete());
  UNSIGNED_LONGS_EQUAL(UINT32_MAX, e.r.slots[0].serial);
  UNSIGNED_LONGS_EQUAL(0, e.r.slots[1].serial);
  UNSIGNED_LONGS_EQUAL(1, e.r.slots[2].serial);
  UNSIGNED_LONGS_EQUAL(300, e.r.slots[3].serial);
  UNSIGNED_LONGS_EQUAL(1533, e.r.decision);
  CHECK_EQUAL(9, lines(e.r));
  e.begin();
  CHECK_FALSE(e.r.complete());
  CHECK_EQUAL(2, e.r.count);
  UNSIGNED_LONGS_EQUAL(1533, e.r.decision);
}

TEST(PressureExitRecord, FirstRejectionCannotBeHiddenByLaterRead) {
  Example e;
  e.begin();
  e.switchMode();
  e.sample.valid = false;
  e.sample.rejectReason = PressureRegulatorMath::PressureRejectReason::Acquisition;
  e.read(1, 15, false);
  e.sample.valid = true;
  e.sample.rejectReason = PressureRegulatorMath::PressureRejectReason::None;
  e.read(2, 17, false);
  e.complete();
  CHECK_FALSE(e.r.complete());
  CHECK(e.r.slots[2].reason);
  CHECK_EQUAL(1, e.r.slots[2].serial);
}

TEST(PressureExitRecord, StopFreezesPartialResultAndCannotPublish) {
  Example e;
  e.begin();
  CHECK_FALSE(e.r.complete());
  e.switchMode();
  e.r.fail(e.origin + 15, 4, 78, true);
  e.read(1, 16, false);
  e.r.publish(17, 1, 2075, 9, 9);
  CHECK_FALSE(e.r.complete());
  CHECK_EQUAL(Recorder::Switched, e.r.stage);
  CHECK_EQUAL(78, e.r.fault);
  CHECK_EQUAL(4, e.r.stop);
  CHECK(e.r.travel);
  CHECK_FALSE(e.r.retired);
  CHECK_EQUAL(0, e.r.slots[2].serial);
}

TEST(PressureExitRecord, BusyAndMismatchedRetirementRefused) {
  Example e;
  e.begin();
  e.r.start(1, 1);
  e.r.handoff(1, 2);
  CHECK(e.r.invalid);
  Example other;
  other.begin();
  other.switchMode();
  other.read(1, 15, false);
  other.r.sequence++;
  other.complete();
  CHECK_FALSE(other.r.complete());
  CHECK_FALSE(other.r.retired);
}
