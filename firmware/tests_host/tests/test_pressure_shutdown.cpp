#include "CppUTest/TestHarness.h"
#include "PressureShutdown.h"
#include "PressureRejection.h"

namespace {
using namespace PressurePerformance;
using namespace PressureShutdown;

struct Capture {
  Recorder r{};
  uint32_t origin = 0;
  Measurements m{};
  PressureChannel channels[2]{};
  FirstRejection first{};

  void visit(unsigned port, uint32_t us, uint16_t word, Pin pin = Unobserved, bool failed = false) {
    const Stamp at{us, (us - origin) / 1000};
    auto& c = channels[port];
    if (failed) c.reject(PressureChannel::Reason::Acquisition);
    else c.observe(true, word, at.ms, {}, pin == High);
    r.sample(m, uint8_t(port), at, c.sample, pin);
    m.sensor(port, c.sample.valid, at);
    first.observe(m, 0, at, uint8_t(port), c.sample, failed, failed ? 1 : 0, 0, false);
  }

  void pair(uint32_t us, Pin pin = Unobserved) {
    visit(0, us, 1640, pin);
    visit(1, us + 5000u, 1641, pin);
  }

  void open(uint32_t us) {
    r.arm();
    r.command(0, true, us);
    r.command(1, true, us + 1u);
  }

  void close(uint32_t us) {
    r.command(0, false, us);
    r.command(1, false, us + 1u);
  }
};
}

TEST_GROUP(PressureShutdownWindow) {};

TEST(PressureShutdownWindow, C02SpikeAndRecoveryKeepExactGapAndFirstFailure) {
  Capture c;
  c.m.starts[0] = c.m.starts[1] = 10;
  c.pair(50000);
  c.pair(60000);
  c.visit(0, 70000, 1800);
  c.visit(1, 75000, 1640);
  c.open(76000);
  c.visit(0, 80000, 2022, High);
  c.visit(1, 85000, 1640, Low);
  c.visit(0, 90000, 2287, High);
  c.visit(1, 95000, 1640, High);
  c.visit(0, 99992, 1900, High);
  c.visit(1, 105000, 1640, High);
  c.visit(0, 110000, 1710, High);
  c.visit(1, 115000, 1640, High);
  for (unsigned i = 0; i < 45; ++i) c.pair(120000 + i * 10000);
  c.close(576000);
  CHECK(c.r.complete(c.m));
  const auto& p = c.r.ports[0];
  UNSIGNED_LONGS_EQUAL(60000, p.at(0).us);
  UNSIGNED_LONGS_EQUAL(70000, p.at(1).us);
  UNSIGNED_LONGS_EQUAL(1710, p.at(5).committed);
  UNSIGNED_LONGS_EQUAL(2287, p.at(3).incoming);
  UNSIGNED_LONGS_EQUAL(2022, p.at(3).previous);
  UNSIGNED_LONGS_EQUAL(2022, p.at(3).committed);
  UNSIGNED_LONGS_EQUAL(3, p.at(3).reason);
  UNSIGNED_LONGS_EQUAL(1, c.m.rejected[0]);
  UNSIGNED_LONGS_EQUAL(0, c.m.rejected[1]);
  CHECK(c.r.ports[1].at(2).pin == Low);
  CHECK(p.at(1).pin == Unobserved && p.at(3).pin == High);
  UNSIGNED_LONGS_EQUAL(80000, c.r.gapStart);
  UNSIGNED_LONGS_EQUAL(99992, c.r.gapEnd);
  UNSIGNED_LONGS_EQUAL(19992, c.m.times[FreshP].stats.high);
  UNSIGNED_LONGS_EQUAL(c.first.timerUs, p.at(3).us);
  UNSIGNED_LONGS_EQUAL(c.first.incoming, p.at(3).incoming);
  UNSIGNED_LONGS_EQUAL(10, c.first.starts[1]);
}

TEST(PressureShutdownWindow, RetainsFirstTieAcrossTimerWrapAndClearsForNextGeneration) {
  Capture c;
  c.origin = 0u - 25000u;  // TIM5 rolls over independently of the HAL clock.
  c.r.command(0, true, 100);
  c.pair(0u - 25000u);
  c.pair(0u - 15000u);
  c.open(0u - 9000u);
  for (unsigned i = 0; i < 4; ++i) c.pair(i * 10000u, High);
  c.pair(45000, High);  // Equal 15 ms peak. Keep the first.
  c.close(491000);
  CHECK(c.r.complete(c.m));
  UNSIGNED_LONGS_EQUAL(0u - 15000u, c.r.gapStart);
  UNSIGNED_LONGS_EQUAL(0, c.r.gapEnd);
  UNSIGNED_LONGS_EQUAL(0, c.r.ports[0].at(2).us);
  c.r = {};
  CHECK_FALSE(c.r.complete(c.m));
  CHECK_FALSE(c.r.armed || c.r.haveGap || c.r.ports[0].before);
}

TEST(PressureShutdownWindow, IndependentEdgesAndAcquisitionFailures) {
  Capture c;
  c.pair(0); c.pair(10000);
  c.r.arm();
  c.r.command(0, true, 18000);
  c.visit(0, 20000, 0, Unobserved, true);
  c.visit(1, 25000, 1640);
  c.r.command(1, true, 27000);
  for (unsigned i = 0; i < 4; ++i) c.pair(30000 + 10000*i, High);
  c.close(528000);
  CHECK(c.r.complete(c.m));
  CHECK(c.first.selectFailed);
  UNSIGNED_LONGS_EQUAL(4, c.r.ports[0].at(2).reason);
  UNSIGNED_LONGS_EQUAL(0, c.r.ports[0].at(2).incoming);
  UNSIGNED_LONGS_EQUAL(25000, c.r.ports[1].at(1).us);
  UNSIGNED_LONGS_EQUAL(35000, c.r.ports[1].at(2).us);
}

TEST(PressureShutdownWindow, MissingRepeatedOrReorderedCommandsAndIncompleteVisitsFail) {
  for (int mode=0; mode<7; ++mode) {
    Capture c;
    c.pair(0);
    if (mode != 0) c.pair(10000);
    if (mode == 1) c.r.arm();
    c.open(19000);
    if (mode == 2) c.r.command(0, true, 19500);
    for (unsigned i=0; i < (mode == 3 ? 3u : 4u); ++i) c.pair(20000+i*10000, High);
    if (mode == 4) c.r.command(1, false, 518000);
    if (mode != 5) c.close(519000);
    if (mode == 6) ++c.r.gapEnd;
    CHECK_FALSE(c.r.complete(c.m));
  }
}
