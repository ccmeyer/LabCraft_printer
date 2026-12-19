#pragma once

#include "PressureLimitTrial.h"

#if LC_STAGED_LIMIT
#include "PressureRegulator.h"
#include "PressureSensor.h"
#include "PressureTraceRecorder.h"
#include "Printer.h"
#include "Stepper.h"
#include "WatchdogSupervisor.h"
#include <cstdio>
#include <cstring>

namespace PressureLimitDiagnostic {
using Trial = PressureLimitTrial;
constexpr uint8_t port = Trial::Port;
constexpr uint16_t target = Trial::Target;
constexpr uint16_t width = port ? 3000 : 1300;
constexpr uint32_t stepHz = 5000;

// Keep the unattended production inventory unchanged. During this additional
// inhibited 2210 observation, idle inner inputs cannot dispatch a home.
inline bool switches(const volatile bool& abort, char* metrics, size_t size) {
  LimitSwitchCheck check{};
  const uint32_t start = HAL_GetTick();
  const auto home = GPIOG->IDR & (GPIO_PIN_11 | GPIO_PIN_12);
  bool pass = false;
  while (!abort && !check.failed && HAL_GetTick() - start < 45000u) {
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    if (!Printer::instance()->idleForSensorDiagnostic() ||
        !PressureRegulator::regP().idleForSensorDiagnostic() ||
        !PressureRegulator::regR().idleForSensorDiagnostic() ||
        Stepper::stepperP()->isBusy() || Stepper::stepperR()->isBusy()) break;
    const auto pins = GPIOG->IDR;
    unsigned mask = (pins >> 13) & 3u;
    if ((pins & (GPIO_PIN_11 | GPIO_PIN_12)) != home) mask |= 4;
    if (check.update(mask, HAL_GetTick() - start)) { pass = true; break; }
    vTaskDelay(1);
  }
  const auto used = strlen(metrics);
  const int n = snprintf(metrics + used, size - used, "sw=%u;ph=%lu;rh=%lu;lp=%u",
      check.state, (unsigned long)check.held[0], (unsigned long)check.held[1], unsigned(port));
  return pass && n > 0 && size_t(n) < size - used;
}

// The owner of the existing attended 2149 lease calls this only after both
// ordinary homes. No other regulator, queue entry or trigger is permitted.
template<class Poll, class Settle, class Emit>
bool run(Poll poll, Settle settle, Emit emit) {
  auto& t = limitTrial();
  auto& reg = *PressureRegulator::tryGet(port);
  auto& other = *PressureRegulator::tryGet(1-port);
  auto& drive = *(port ? Stepper::stepperR() : Stepper::stepperP());
  auto& peer = *(port ? Stepper::stepperP() : Stepper::stepperR());
  auto& printer = *Printer::instance();
  auto& sensor = *PressureSensor::instance();
  auto& recorder = PressureTraceRecorder::instance();
  const auto oldTarget = reg.getTarget();
  const auto oldRate = printer.getDispenseHz();
  const auto oldWidth = port ? printer.getRefuelPulse() : printer.getPrintPulse();
  PressureTraceConfig cfg{};
  cfg.channel = port ? PressureTraceChannel::Refuel : PressureTraceChannel::Print;
  cfg.sampleStride = 2;
  recorder.reset();
  recorder.configure(cfg);
  t = {};
  t.phase = Trial::Vent;
  auto check = [&](PressureControlSample* observed = nullptr) {
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    if (t.fault || !poll() || printer.timerFaulted()) return t.fail(Trial::Scope);
    const auto a = sensor.getControlSample(port);
    const auto b = sensor.getControlSample(1-port);
    const auto now = HAL_GetTick();
    if (!a.freshAt(now) || !b.freshAt(now) || a.lastReadRejected || b.lastReadRejected ||
        a.raw > target + 220 || a.raw < 1500 || b.raw < 1550 || b.raw > 1725)
      return t.fail(Trial::Pressure);
    if (peer.isLimitAssertedForDiagnostics() ||
        (t.phase != Trial::Returning && drive.isLimitAssertedForDiagnostics()) ||
        !other.idleForSensorDiagnostic() || other.isValveOpen() || peer.isBusy() ||
        peer.getPosition() != 100 || (GPIOG->IDR & (port ? GPIO_PIN_13 : GPIO_PIN_14)))
      return t.fail(Trial::Switch);
    if (t.phase == Trial::Vent || t.phase == Trial::Advance) {
      if (!reg.isValveOpen() || a.raw < 1550 || a.raw > 1725) return t.fail(Trial::Ambient);
      t.ambient = a.raw;
    } else if (t.phase != Trial::Returning && reg.isValveOpen()) return t.fail(Trial::Scope);
    const bool asserted = (GPIOG->IDR & (port ? GPIO_PIN_14 : GPIO_PIN_13)) != 0;
    if (asserted && t.phase != Trial::Returning && t.phase != Trial::Train)
      return t.fail(Trial::Switch);
    if (t.phase == Trial::Train && t.raw && HAL_GetTick() - t.edgeTick > 150u) return t.fail(Trial::Switch);
    if (t.phase == Trial::Returning && HAL_GetTick() - t.tripMs > 12000u) return t.fail(Trial::Timeout);
    if (t.phase == Trial::Recover && HAL_GetTick() - t.closedMs > 10000u) return t.fail(Trial::Timeout);
    if (observed) *observed = a;
    return !t.fault;
  };
  auto work = [&]() {
    if (!poll() || !reg.idleForSensorDiagnostic() || drive.isBusy() || drive.getPosition() != 100 ||
        drive.isLimitAssertedForDiagnostics() || peer.isLimitAssertedForDiagnostics() ||
        (GPIOG->IDR & (GPIO_PIN_13 | GPIO_PIN_14))) return t.fail(Trial::Switch);
    reg.openValve();
    const uint32_t vent = HAL_GetTick();
    do {
      if (!check()) return false;
      vTaskDelay(1);
    } while (HAL_GetTick() - vent < 250);
    if (!check()) return false;
    t.phase = Trial::Advance;
    const auto moving = HAL_GetTick();
    drive.enableMotor();
    if (drive.moveTo(true, Trial::Stage, stepHz, 2000) != Stepper::DirectMoveStartStatus::Started)
      return t.fail(Trial::Move);
    int32_t last = 100;
    uint32_t changed = moving;
    while (drive.isBusy()) {
      if (!check()) return false;
      const auto pos = drive.getPosition();
      if (pos < last || pos > Trial::Stage || HAL_GetTick() - moving > 25000u) return t.fail(Trial::Move);
      if (pos > last) { last = pos; changed = HAL_GetTick(); }
      if (HAL_GetTick() - changed > 500u) return t.fail(Trial::Stalled);
      vTaskDelay(1);
    }
    // Busy can clear one timer callback before the terminal snapshot.
    vTaskDelay(pdMS_TO_TICKS(20));
    const auto move = drive.getLastDirectMoveSnapshot();
    t.motionMs = HAL_GetTick() - moving;
    t.stagePos = drive.getPosition();
    if (!check() || move.startPosition != 100 || move.targetPosition != Trial::Stage ||
        move.endPosition != Trial::Stage || move.state != Stepper::DirectMoveState::Completed ||
        move.emittedEdges != move.requestedEdges || move.limitSeen || drive.isBusy() ||
        t.stagePos != Trial::Stage || !drive.stepIsLow()) return t.fail(Trial::Move);
    t.staged = true;
    reg.closeValve();
    t.phase = Trial::Settle;
    if (!check()) return false;
    reg.setTargetSafe(target);
    if (reg.getTarget() != target) return t.fail(Trial::Setup);
    reg.start(false);
    const auto setup = HAL_GetTick();
    Trial::SetupWindow window{};
    for (;;) {
      PressureControlSample sample{};
      if (!check(&sample)) return false;
      const auto now = HAL_GetTick();
      t.setupMs = now - setup;
      t.settled = sample.raw;
      const auto position = drive.getPosition();
      if (t.setupMs > 15000u || position >= Trial::SetupLimit) return t.fail(Trial::Setup);
      const bool eligible = port ? reg.isPressureOk() : !reg.isTargetRamping();
      if (window.observe(sample, now, eligible)) {
        if (position <= Trial::Stage) return t.fail(Trial::Setup);
        break;
      }
      vTaskDelay(1);
    }
    if (port) printer.setRefuelPulse(width);
    else printer.setPrintPulse(width);
    printer.setDiagnosticReadyTimeout(true, 15000);
    const auto bits = Orchestrator::getDoneEvents();
    xEventGroupClearBits(bits, BIT_PRINTING_DONE);
    const auto start = HAL_GetTick();
    t.phase = Trial::Train;
    if (!printer.enqueueWithTimeout(Trial::MaxPulses, 20, port ? PulseMode::REFUEL_ONLY : PulseMode::PRINT_ONLY,
                                     pdMS_TO_TICKS(250), BIT_PRINTING_DONE)) return t.fail(Trial::Sequence);
    int32_t high = drive.getPosition();
    changed = start;
    for (;;) {
      if (!check()) return false;
      const auto now = HAL_GetTick();
      t.runMs = now - start;
      if (t.runMs > Trial::TrainMs) return t.fail(Trial::Timeout);
      if (t.phase == Trial::Train && !t.pending()) {
        const auto pos = drive.getPosition();
        if (pos > high + 10) { high = pos; changed = now; }
        if (now - changed > 5000u) return t.fail(Trial::Stalled);
      }
      if (xEventGroupGetBits(bits) & BIT_PRINTING_DONE) break;
      vTaskDelay(1);
    }
    return t.passed() && printer.getLastDispenseResult() == PrinterDispenseResult::Completed;
  };
  bool ok = work();
  if (!ok) {
    t.fail(Trial::Sequence);
    printer.cancelDispense();
    reg.cancelActiveHome();
    drive.stop();
  }
  const bool settled = settle();
  if (!settled) { reg.cancelActiveHome(); drive.stop(); }
  reg.pause();
  drive.stop();
  reg.closeValve();
  printer.waitUntilIdle(pdMS_TO_TICKS(1000));
  recorder.stop(HAL_GetTick());
  const bool idle = settled && printer.idleForSensorDiagnostic() && reg.idleForSensorDiagnostic() &&
      other.idleForSensorDiagnostic() && !reg.isValveOpen() && !other.isValveOpen() &&
      !drive.isBusy() && !peer.isBusy();
  if (!idle) t.fail(Trial::Idle);
  printer.setDiagnosticReadyTimeout(false, 0);
  printer.setDispenseHz(oldRate);
  if (port) printer.setRefuelPulse(oldWidth);
  else printer.setPrintPulse(oldWidth);
  reg.setTargetSafe(oldTarget);
  const auto snap = drive.getLastHomeDiagnosticSnapshot();
  const unsigned sc = recorder.sampleCount(), ec = recorder.eventCount();
  ok = ok && idle && poll() && t.passed() && snap.success && snap.startPositionSteps == t.stopPos &&
       snap.coarseAccountedSteps && snap.preFineSteps && snap.endPositionSteps == 100 &&
       sc && ec && sc < recorder.kMaxSamples && ec < recorder.kMaxEvents;
  const auto phase = t.phase;
  if (idle) t.phase = Trial::Off;
  char text[199];
  int n = snprintf(text, sizeof(text),
      "idle=%u;complete=%u;count=%lu;done=%lu;sc=%u;ec=%u;fault=%u;phase=%u;after=%lu;min_us=%lu;age=%lu;run=%lu;stage=%ld;origin=%u",
      unsigned(idle), unsigned(ok), (unsigned long)t.started, (unsigned long)t.completed, sc, ec,
      unsigned(t.fault), unsigned(phase), (unsigned long)t.before, (unsigned long)t.minUs,
      (unsigned long)t.maxAge, (unsigned long)t.runMs, (long)t.stagePos, !t.before ? 0u : t.inner ? 2u : 1u);
  const char* name = "pressure_recovery_trace_dual_interleaved";
  if (n <= 0 || size_t(n) >= sizeof(text)) return emit(2104, name, false, "gate=limit_size") && false;
  if (!emit(2104, name, ok, text)) return false;
  for (unsigned i = 0; i < 3; ++i) {
    const int used = snprintf(text, sizeof(text), "ch=%u;pos=%ld;start=%lu;start_us=%lu;age=%lu;",
        unsigned(port), (long)t.tailPos[i], (unsigned long)t.tailTick[i],
        (unsigned long)t.tailUs[i], (unsigned long)t.tailAge[i]);
    if (used <= 0 || size_t(used) >= sizeof(text)) return false;
    char* out = text + used;
    const size_t len = sizeof(text)-used;
    if (!i) n = snprintf(out,len,"ambient=%u;move=%lu;setup=%lu;settled=%u;first=%ld;stop=%ld;trip=%ld;at=%lu",
        unsigned(t.ambient),(unsigned long)t.motionMs,(unsigned long)t.setupMs,unsigned(t.settled),
        (long)t.firstPos,(long)t.stopPos,(long)t.tripPos,(unsigned long)t.tripMs);
    else if (i == 1) n = snprintf(out,len,"raw=%u;edge=%ld;edge_at=%lu;step=%u;limit=%ld;limit_at=%lu;confirm=%u;release=%u",
        unsigned(t.raw),(long)t.edgePos,(unsigned long)t.edgeTick,unsigned(t.threshold),
        (long)t.limitPos,(unsigned long)t.limitTick,unsigned(t.confirmed),unsigned(t.released));
    else n = snprintf(out,len,"pause=%u;vent=%u;seek=%lu;rel=%lu;end=%ld;close=%lu;ready=%lu;sample=%u;fresh=%lu",
        unsigned(t.paused),unsigned(t.vented),(unsigned long)snap.coarseAccountedSteps,
        (unsigned long)snap.preFineSteps,(long)snap.endPositionSteps,(unsigned long)t.closedMs,
        (unsigned long)t.readyMs,unsigned(t.readyRaw),(unsigned long)t.readyAge);
    if (n <= 0 || size_t(n) >= len || !emit(2150+i,"queued_pulse",ok,text)) return false;
  }
  return idle && recorder.isComplete() && !recorder.isCapturing() && sc && ec && poll();
}
}  // namespace PressureLimitDiagnostic
#endif
