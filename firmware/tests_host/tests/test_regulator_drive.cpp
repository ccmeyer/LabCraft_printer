#include "CppUTest/TestHarness.h"
#include "RegulatorDrive.h"
#include "DiagnosticResultEmitter.h"
#include <cstring>
#include <initializer_list>

namespace {
struct Motor {
  enum class DirectMoveStartStatus { Started, Immediate, Unavailable, Busy,
                                     InvalidRequest, PositionOutOfRange, LimitBlocked };
  DirectMoveStartStatus result = DirectMoveStartStatus::Started;
  bool busy = true;
  bool timer = true;
  unsigned enables = 0, starts = 0;
  void enableMotor() { ++enables; }
  DirectMoveStartStatus move(bool, uint32_t, uint32_t, uint32_t) {
    ++starts;
    return result;
  }
  bool isBusy() const { return busy; }
  bool regulatorTimerActive() const { return timer; }
};
using Start = Motor::DirectMoveStartStatus;
using Fault = RegulatorDrive::Fault;
}

TEST_GROUP(RegulatorDrive) {};

TEST(RegulatorDrive, RejectedStartNeverClaimsMotionOrRetries) {
  for (auto status : {Start::Immediate, Start::Unavailable, Start::Busy,
                      Start::InvalidRequest, Start::PositionOutOfRange, Start::LimitBlocked}) {
    Motor motor;
    motor.result = status;
    motor.busy = status == Start::Busy;
    RegulatorDrive::Drive drive;
    CHECK_FALSE(drive.start(motor, true, 10000000u, 2000u));
    CHECK(drive.fault == Fault::Rejected);
    motor.result = Start::Started;
    CHECK_FALSE(drive.start(motor, false, 10000000u, 3000u));
    UNSIGNED_LONGS_EQUAL(1, motor.enables);
    UNSIGNED_LONGS_EQUAL(1, motor.starts);
    UNSIGNED_LONGS_EQUAL(static_cast<unsigned>(status), drive.status);
    CHECK(drive.direction);
    UNSIGNED_LONGS_EQUAL(2000, drive.hz);
  }
}

TEST(RegulatorDrive, AcceptedMoveNeedsRunningTimerAndUnexpectedStopStaysLatched) {
  Motor motor;
  RegulatorDrive::Drive p, r;
  CHECK(p.start(motor, true, 10000000u, 2000u));
  CHECK(p.running(motor));
  CHECK(p.start(motor, false, 10000000u, 3100u)); // deliberate reversal
  CHECK_FALSE(p.direction);
  UNSIGNED_LONGS_EQUAL(2, p.attempts);
  motor.busy = false;
  CHECK_FALSE(r.start(motor, true, 10000000u, 2000u));
  CHECK(r.fault == Fault::Stopped);
  CHECK_FALSE(p.failed());
  CHECK_FALSE(p.running(motor));
  CHECK(p.fault == Fault::Stopped);
  motor.busy = true;
  CHECK_FALSE(p.running(motor));
  CHECK_FALSE(p.start(motor, false, 10000000u, 3100u));
  UNSIGNED_LONGS_EQUAL(3, motor.starts);
}

TEST(RegulatorDrive, RemainingStepsCannotMaskAStoppedTimer) {
  Motor motor;
  RegulatorDrive::Drive drive;
  CHECK(drive.start(motor, true, 10000000u, 2000u));
  motor.timer = false;
  CHECK(motor.isBusy());
  CHECK_FALSE(drive.running(motor));
  CHECK(drive.fault == Fault::Stopped);
  CHECK_FALSE(drive.start(motor, false, 10000000u, 3100u));
  UNSIGNED_LONGS_EQUAL(1, motor.starts);
}

TEST(RegulatorDrive, FullSetupSampleFitsExistingProgressFrameWithoutTruncation) {
  const RegulatorDrive::Observation row{30100, 16383, 6007, 6007, 40000, 30000, 0xffffffffu,
                                       1, 1, 1, 255, 1, 0, 1, 1, 1, 1, 2};
  char metrics[199];
  CHECK_FALSE(row.format(metrics, 20));
  CHECK(row.format(metrics, sizeof(metrics)));
  STRCMP_CONTAINS("ch=1;ms=30100;raw=16383;fresh=1;target=6007;ctl=6007", metrics);
  STRCMP_CONTAINS("hz=40000;dir=1;start=255;tries=30000;edges=4294967295", metrics);
  STRCMP_CONTAINS("busy=1;tmr=0;en=1;home=1;inner=1;homing=1;fault=2", metrics);
  uint8_t payload[256]{};
  const auto count = DiagnosticResultEmitter::buildResultPayload(
      payload, sizeof(payload), 2, 37, 0, "selftest_progress", true, metrics, 30100);
  UNSIGNED_LONGS_EQUAL(25 + std::strlen("selftest_progress") + std::strlen(metrics), count);
}
