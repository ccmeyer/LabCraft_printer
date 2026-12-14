#include "CppUTest/TestHarness.h"
#include "RegulatorDrive.h"
#include "RegulatorHome.h"
#include "OpenAirPressure.h"
#include "PressureQualificationMath.h"
#include "StepperLimitPolicy.h"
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
struct Home {
  enum class Phase { NotStarted, InitialCheck, InitialRelease, CoarseSeek, Probe,
                     PreFineRelease, FineSeek, FinalBackoff };
  Phase phase = Phase::FinalBackoff;
  bool success = true, limitSeen = true;
  unsigned moveTimeoutCount = 0, moveStartFailureCount = 0;
};
using RegulatorHome::Trace;
using RegulatorHome::Outcome;

using PressureQualificationMath::pressureRawFromPsiMilli;
constexpr uint16_t ambient = pressureRawFromPsiMilli(0);
constexpr uint16_t printRaw = pressureRawFromPsiMilli(1000);
constexpr uint16_t refuelRaw = pressureRawFromPsiMilli(500);

struct Channel {
  uint16_t target = ambient, targetAtStart = 0;
  bool active = false, refuseStart = false, clamped = false;
  unsigned starts = 0;
  bool idleForSensorDiagnostic() const { return !active; }
  void setTargetSafe(uint16_t raw) {
    CHECK_FALSE(active);
    if (!clamped) target = raw;
  }
  uint16_t getTarget() const { return target; }
  void start(bool clearFault) {
    CHECK_FALSE(clearFault);
    ++starts;
    targetAtStart = target;
    active = !refuseStart;
  }
  bool isActive() const { return active; }
};
}

TEST_GROUP(RegulatorDrive) {};

TEST(RegulatorDrive, OpenAirHomeUsesAppSeeksAndFinalBackoff) {
  UNSIGNED_LONGS_EQUAL(10000, OpenAirPressure::fastHz);
  UNSIGNED_LONGS_EQUAL(1000, OpenAirPressure::slowHz);
  UNSIGNED_LONGS_EQUAL(1000, OpenAirPressure::backoffSteps);
  UNSIGNED_LONGS_EQUAL(250, StepperLimitPolicy::finalHomeBackoffSteps(OpenAirPressure::backoffSteps));
}

TEST(RegulatorDrive, RecordedAmbientCorrectionHitsLimitOnlyWithPrintEnabledEarly) {
  // LC-001 reported 1642 against 1638 while R was settling. Replay the
  // observed switch assertion, without inferring travel from the 57 edges.
  auto replay = [](Channel& print, RegulatorDrive::Drive& drive) {
    if (!print.isActive() || 1642 - print.getTarget() <= 3) return;
    Motor motor;
    const auto decision = StepperLimitPolicy::classifyDirectStart(true, false, false, false);
    CHECK(decision == StepperLimitPolicy::DirectStartDecision::RejectAssertedTowardLimit);
    motor.result = Start::LimitBlocked;
    CHECK_FALSE(drive.start(motor, false, 10000000u, 2000u));
  };
  Channel oldPrint;
  oldPrint.start(false);
  RegulatorDrive::Drive oldDrive;
  replay(oldPrint, oldDrive);
  CHECK(oldDrive.fault == Fault::Rejected);

  Channel p, r;
  RegulatorDrive::Drive drive;
  unsigned waits = 0;
  const auto wait = [&](Channel& channel) {
    ++waits;
    CHECK(channel.isActive());
    if (waits == 1) {
      CHECK(&channel == &r);
      UNSIGNED_LONGS_EQUAL(2075, r.targetAtStart);
      UNSIGNED_LONGS_EQUAL(0, p.starts);
      CHECK(p.idleForSensorDiagnostic());
      replay(p, drive);
      UNSIGNED_LONGS_EQUAL(0, drive.attempts);
    } else {
      CHECK(&channel == &p);
      UNSIGNED_LONGS_EQUAL(2512, p.targetAtStart);
      CHECK(r.isActive());
    }
    return true;
  };
  CHECK(OpenAirPressure::prepare(p, printRaw, r, refuelRaw, [&]() { return !drive.failed(); }, wait));
  UNSIGNED_LONGS_EQUAL(2, waits);
  UNSIGNED_LONGS_EQUAL(1, p.starts);
  UNSIGNED_LONGS_EQUAL(1, r.starts);
}

TEST(RegulatorDrive, NeitherTimeoutNorFaultCanAdvanceToNextChannelOrPulses) {
  for (bool failPrint : {false, true}) {
    for (bool fault : {false, true}) {
      Channel p, r;
      RegulatorDrive::Drive drive;
      auto wait = [&](Channel& channel) {
        if ((&channel == &p) != failPrint) return true;
        if (!fault) return false; // timeout
        Motor motor;
        motor.result = Start::LimitBlocked;
        CHECK_FALSE(drive.start(motor, false, 10000000u, 2000u));
        return true; // a simultaneous ready bit cannot override a drive fault
      };
      CHECK_FALSE(OpenAirPressure::prepare(p, printRaw, r, refuelRaw, [&]() { return !drive.failed(); }, wait));
      UNSIGNED_LONGS_EQUAL(failPrint ? 1 : 0, p.starts);
      UNSIGNED_LONGS_EQUAL(1, r.starts);
    }
  }
}

TEST(RegulatorDrive, NoProgressOnLostLeaseUnsafeStartOrClampedSetpoint) {
  for (bool failPrint : {false, true}) {
    for (int reason = 0; reason < 3; ++reason) {
      Channel p, r;
      Channel& blocked = failPrint ? p : r;
      blocked.clamped = reason == 0;
      blocked.refuseStart = reason == 1;
      // Expire between the target write and the motor enable.
      auto allowed = [&]() { return reason != 2 || blocked.target == ambient; };
      auto wait = [&](Channel& channel) { CHECK(&channel != &blocked); return true; };
      CHECK_FALSE(OpenAirPressure::prepare(p, printRaw, r, refuelRaw, allowed, wait));
      UNSIGNED_LONGS_EQUAL(blocked.refuseStart ? 1 : 0, blocked.starts);
      if (!failPrint) UNSIGNED_LONGS_EQUAL(0, p.starts);
    }
  }
}

TEST(RegulatorDrive, HomeTracksBothChannelsIndependentlyAndFreezesBeforeSetup) {
  Trace p, r;
  p.begin(10, 100, false);
  r.begin(10, 900, true);
  p.entered = r.entered = true;
  p.move(0, true, true);
  p.sample(true);
  p.sample(true);
  p.sample(false);
  p.move(0, true, true);
  p.sample(true);
  p.finish(110, 700, false);
  p.sample(true);
  p.finish(11019, 8000, true);
  p.resolve(Home{}, Outcome::Succeeded, true, false);
  r.move(6, false, false);
  r.finish(11019, 900, true);
  Home failed;
  failed.phase = Home::Phase::InitialRelease;
  failed.success = failed.limitSeen = false;
  failed.moveStartFailureCount = 1;
  r.resolve(failed, Outcome::Failed, true, false);
  char buf[199];
  CHECK(p.format(0, buf, sizeof(buf)));
  STRCMP_CONTAINS("ch=0;ok=1;phase=backoff;why=ok;ms=100;sw0=0;sw1=0;on=2;off=2;seen=1", buf);
  STRCMP_CONTAINS("tries=2;starts=2;last=0;en=1;tmr=1;edges=600", buf);
  CHECK(r.format(1, buf, sizeof(buf)));
  STRCMP_CONTAINS("ch=1;ok=0;phase=release;why=start_rejected;ms=11009;sw0=1;sw1=1;on=0;off=0;seen=0", buf);
  STRCMP_CONTAINS("tries=1;starts=0;last=6;en=0;tmr=0;edges=0", buf);
}

TEST(RegulatorDrive, MissingCanceledAndTimedOutWorkerCannotInheritEarlierSuccess) {
  Trace t;
  Home home;
  t.begin(1, 10, false);
  t.entered = true;
  t.move(0, true, true);
  t.finish(5, 60, true);
  t.resolve(home, Outcome::Succeeded, true, false);
  CHECK(t.ok);
  t.begin(6, 60, true);
  t.finish(7, 60, true);
  t.resolve(home, Outcome::Failed, true, false);
  CHECK_FALSE(t.ok);
  CHECK_FALSE(t.seen);
  CHECK_FALSE(t.enabled);
  STRCMP_EQUAL("none", t.phase);
  STRCMP_EQUAL("no_worker", t.why);
  UNSIGNED_LONGS_EQUAL(255, t.last);
  UNSIGNED_LONGS_EQUAL(0, t.edges);
  t.entered = true;
  t.resolve(home, Outcome::Canceled, true, false);
  STRCMP_EQUAL("canceled", t.why);
  t.resolve(home, Outcome::Canceled, false, true);
  STRCMP_EQUAL("pair_timeout", t.why);
  t.resolve(home, Outcome::Succeeded, false, false);
  CHECK_FALSE(t.ok);
  STRCMP_EQUAL("interrupted", t.why);
}

TEST(RegulatorDrive, AcceptedMoveWithNoEdgesIsDistinctFromMissingSwitch) {
  Home home;
  home.phase = Home::Phase::CoarseSeek;
  home.success = home.limitSeen = false;
  home.moveTimeoutCount = 1;
  Trace t;
  t.begin(0, 50, false);
  t.entered = true;
  t.move(0, true, false);
  t.finish(11009, 50, false);
  t.resolve(home, Outcome::Failed, true, false);
  STRCMP_EQUAL("move_timeout", t.why);
  CHECK_FALSE(t.timer);
  UNSIGNED_LONGS_EQUAL(1, t.starts);
  UNSIGNED_LONGS_EQUAL(0, t.edges);
  home.moveTimeoutCount = 0;
  home.phase = Home::Phase::Probe;
  t.begin(0xfffffff0u, 0xfffffffeu, false);
  t.entered = true;
  t.move(0, true, true);
  t.why = "switch_missing";
  t.finish(4, 100, false);
  t.resolve(home, Outcome::Failed, true, false);
  STRCMP_EQUAL("switch_missing", t.why);
  STRCMP_EQUAL("probe", t.phase);
  UNSIGNED_LONGS_EQUAL(20, t.ms);
  UNSIGNED_LONGS_EQUAL(102, t.edges);
}

TEST(RegulatorDrive, MaximumHomeRecordFitsProgressPayload) {
  Trace t;
  t.entered = true;
  t.ms = t.edges = UINT32_MAX;
  t.tries = t.starts = t.assertions = t.releases = UINT16_MAX;
  t.sample(true);
  Home home;
  home.phase = Home::Phase::PreFineRelease;
  home.success = false;
  t.why = "switch_missing";
  t.resolve(home, Outcome::Failed, true, false);
  char buf[199];
  CHECK_FALSE(t.format(1, buf, 40));
  CHECK(t.format(1, buf, sizeof(buf)));
  uint8_t payload[256]{};
  const auto count = DiagnosticResultEmitter::buildResultPayload(
      payload, sizeof(payload), 2, 37, 0, "selftest_progress", true, buf, 30100);
  UNSIGNED_LONGS_EQUAL(25 + std::strlen("selftest_progress") + std::strlen(buf), count);
}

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
