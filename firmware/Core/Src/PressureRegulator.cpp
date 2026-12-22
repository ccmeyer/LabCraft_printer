/*
 * PressureRegulator.cpp
 *
 *  Created on: Jun 21, 2025
 *      Author: conar
 */

#include "PressureRegulator.h"
#include "MotionUnitScale.h"
#include "PressureQualification.h"
#include "PressureLimitTrial.h"
#include "ExtiDebounce.h"
#include "PressureRegulatorMath.h"
#include "Orchestrator.h"
#include "Logger.h"
#include "Printer.h"
#include "PressureRegulatorTelemetry.h"
#include "timers.h"
#include "FreeRTOS.h"
#include "event_groups.h"
#include "stm32f4xx_hal.h"
#include "WatchdogSupervisor.h"
#include <cmath>

#if LC_REDUCED_HOME
ReducedHomeTrial::Observation reducedObservation(uint8_t channel) {
  auto* sensor = PressureSensor::instance();
  const auto sample = sensor ? sensor->getControlSample(channel) : PressureControlSample{};
  const auto* drive = channel == 0 ? Stepper::stepperP() : Stepper::stepperR();
  const uint32_t now = HAL_GetTick();
  return {channel, drive ? drive->getPosition() : 0, now, now - sample.tickMs, sample.valid,
          Orchestrator::instance()->pressureSessionLive()};
}

bool reducedInterlocks(uint8_t channel, bool checkVents) {
  auto& trial = reducedHome();
  if (!trial.active()) return true;
  if (trial.failed()) return false;
  auto* sensor = PressureSensor::instance();
  if (!sensor || sensor->numPorts() != 2)
    return trial.stopFor("sensor", reducedObservation(channel));
  for (uint8_t port = 0; port < 2; ++port) {
    if (sensor->isSafetyFaultLatched(port))
      return trial.stopFor("safety", reducedObservation(port));
    if (checkVents) {
      const auto* regulator = PressureRegulator::tryGet(port);
      if (!regulator) return trial.stopFor("missing", reducedObservation(port));
      if (regulator->isValveOpen()) return trial.stopFor("vent", reducedObservation(port));
    }
  }
  return true;
}
#endif

static inline uint8_t pr_port_code(GPIO_TypeDef* p) {
  if (p==GPIOA) return 0;
  if (p==GPIOB) return 1;
  if (p==GPIOC) return 2;
  if (p==GPIOD) return 3;
  if (p==GPIOE) return 4;
  if (p==GPIOF) return 5;
  if (p==GPIOG) return 6;
  if (p==GPIOH) return 7;
  return 0;
}

static inline void enable_gpio_clock(GPIO_TypeDef* p){
  if (p==GPIOA) __HAL_RCC_GPIOA_CLK_ENABLE();
  else if (p==GPIOB) __HAL_RCC_GPIOB_CLK_ENABLE();
  else if (p==GPIOC) __HAL_RCC_GPIOC_CLK_ENABLE();
  else if (p==GPIOD) __HAL_RCC_GPIOD_CLK_ENABLE();
  else if (p==GPIOE) __HAL_RCC_GPIOE_CLK_ENABLE();
  else if (p==GPIOF) __HAL_RCC_GPIOF_CLK_ENABLE();
  else if (p==GPIOG) __HAL_RCC_GPIOG_CLK_ENABLE();
  else if (p==GPIOH) __HAL_RCC_GPIOH_CLK_ENABLE();
}

static inline int pr_pin_number_from_mask(uint16_t pinmask) {
  for (int i=0;i<16;++i) if ((pinmask & (1u<<i))!=0) return i;
  return 0;
}

static inline bool rtos_running() {
  return xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
}

static TickType_t pregMsToAtLeast1Tick(uint32_t ms)
{
  if (ms == 0u) {
    return 0u;
  }
  TickType_t ticks = pdMS_TO_TICKS(ms);
  return (ticks == 0u) ? 1u : ticks;
}

// ——— Registry init ———
PressureRegulator* PressureRegulator::_registry[PressureRegulator::MAX_REGS] = { nullptr };
int                PressureRegulator::_regCount = 0;

PressureRegulator* PressureRegulator::tryGet(uint8_t sensorPort) {
  for (int i = 0; i < _regCount && i < MAX_REGS; ++i) {
    PressureRegulator* candidate = _registry[i];
    if (candidate != nullptr && candidate->_sensorPort == sensorPort) {
      return candidate;
    }
  }
  return nullptr;
}

void PressureRegulator::begin(
  Stepper&           stepper,
  TIM_HandleTypeDef* htim,
  uint8_t			 sensorPort,
  int32_t              targetPressure,
  uint32_t           minRateHz,
  uint32_t           maxRateHz,
  int32_t              tolerance,
  GPIO_TypeDef*      valvePort,
  uint16_t           valvePin,
  uint32_t            doneBit
) {
  _stepper = &stepper;
  _htim    = htim;
  _sensorPort = sensorPort;
  _target  = targetPressure;
  _startup.waiting = (targetPressure == _minTarget);
  seedControlTarget(_target, HAL_GetTick());
  _minHz   = minRateHz;
  _maxHz   = maxRateHz;
  _tol     = tolerance;
  _valvePort = valvePort;
  _valvePin  = valvePin;
  _stepping  = false;
  _homing    = false;
  _resetting = false;
  _vacuumMode = false;
  _doneBit = doneBit;
  _printProfileEnabled = false;
  loadDefaultRuntimeConfig();

  _active = false;
  _watchdogHoldMask = PressureRegulatorWatchdogPolicy::holdBit(WatchdogHold::Inactive);
  _lastTelemetryEvent = REG_TEL_EVENT_NONE;
  _lastTelemetryEventTickMs = 0u;
  _quiet = {};
  _I_contrib     = 0;
  _integral      = 0;
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryTicksInitial = 0;
  _recoveryInitialBoostHz = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryTicksExtended = 0;
  _recoveryBypassRemaining = 0;
  _pulseReadiness = {};
  _traceLastPressureOk = false;

  enable_gpio_clock(_valvePort);
  // ensure valve closed at start
  HAL_GPIO_WritePin(_valvePort, _valvePin, GPIO_PIN_RESET);

  _minHz = (minRateHz == 0 ? 1u : minRateHz);
  _maxHz = (maxRateHz < _minHz ? _minHz : maxRateHz);

  // Register ourselves:
  if (_regCount < MAX_REGS) {
    _registry[_regCount++] = this;
  }

  // Create the periodic regulation task
  BaseType_t ok = xTaskCreate(taskEntry, "PReg", 1024, this,
                              tskIDLE_PRIORITY + 4, &_taskHandle);

//  Logger::instance()->log("[PReg] xTaskCreate ok=%ld handle=%p freeHeap=%lu\r\n",
//                          (long)ok, _taskHandle, (unsigned long)xPortGetFreeHeapSize());
  if (ok != pdPASS) {
//    Logger::instance()->log("[PReg] xTaskCreate failed (stack=%u words)\r\n", 2048u);
    return;
  }
  // Suspend so it cannot run until start()
  if (_taskHandle) {
    vTaskSuspend(_taskHandle);
  }
  _synchronizeWatchdogParticipation();
  _stepper->stop();
}

uint32_t PressureRegulator::getControlTarget() const {
  const int32_t raw = controlTargetRaw();
  return (raw < 0) ? 0u : static_cast<uint32_t>(raw);
}

bool PressureRegulator::isTargetRamping() const {
  if (!_targetRampInitialized) {
    return false;
  }
  return PressureRegulatorMath::isTargetRampActive(
      _controlTargetFixed,
      _target,
      TARGET_RAMP_FRACTIONAL_BITS);
}

CrashTaskId PressureRegulator::_watchdogTaskId() const {
  return (_sensorPort == 0u) ? CRASH_TASK_PREG_P : CRASH_TASK_PREG_R;
}

void PressureRegulator::_synchronizeWatchdogParticipation() {
  const CrashTaskId watchdogTaskId = _watchdogTaskId();
  const uint8_t mask = static_cast<uint8_t>(_watchdogHoldMask);
  if (PressureRegulatorWatchdogPolicy::shouldEnableWatchdog(mask)) {
    Watchdog_EnableTask(watchdogTaskId);
  } else {
    Watchdog_DisableTask(watchdogTaskId);
  }
}

void PressureRegulator::_checkInWatchdogIfEligible() {
  const uint8_t mask = static_cast<uint8_t>(_watchdogHoldMask);
  if (PressureRegulatorWatchdogPolicy::shouldEnableWatchdog(mask)) {
    Watchdog_CheckIn(_watchdogTaskId());
  }
}

void PressureRegulator::_holdWatchdog(WatchdogHold reason) {
  taskENTER_CRITICAL();
  _watchdogHoldMask = PressureRegulatorWatchdogPolicy::withHold(
      static_cast<uint8_t>(_watchdogHoldMask),
      reason);
  taskEXIT_CRITICAL();
  _synchronizeWatchdogParticipation();
}

void PressureRegulator::_releaseWatchdog(WatchdogHold reason, bool checkIn) {
  taskENTER_CRITICAL();
  _watchdogHoldMask = PressureRegulatorWatchdogPolicy::withoutHold(
      static_cast<uint8_t>(_watchdogHoldMask),
      reason);
  taskEXIT_CRITICAL();
  _synchronizeWatchdogParticipation();
  if (checkIn) {
    _checkInWatchdogIfEligible();
  }
}

bool PressureRegulator::_canEnterMotionHold() const {
  return PressureRegulatorWatchdogPolicy::canEnterMotionHold(
      _active,
      _taskHandle != nullptr,
      _homing,
      _resetting,
      static_cast<uint8_t>(_watchdogHoldMask));
}

uint16_t PressureRegulator::_buildTelemetryFlags() const {
  const uint8_t watchdogMask = static_cast<uint8_t>(_watchdogHoldMask);
  return RegulatorTelemetry_BuildFlags(
      _active ? 1u : 0u,
      _homing ? 1u : 0u,
      _resetting ? 1u : 0u,
      _motionHoldActive ? 1u : 0u,
      _quiet.active() ? 1u : 0u,
      _stepping ? 1u : 0u,
      PressureRegulatorWatchdogPolicy::hasHold(watchdogMask, WatchdogHold::Inactive) ? 1u : 0u,
      PressureRegulatorWatchdogPolicy::hasHold(watchdogMask, WatchdogHold::MotionHold) ? 1u : 0u,
      PressureRegulatorWatchdogPolicy::hasHold(watchdogMask, WatchdogHold::Recovery) ? 1u : 0u);
}

void PressureRegulator::_recordTelemetryEvent(RegulatorTelemetryEvent event) {
  const uint8_t currentEvent = static_cast<uint8_t>(_lastTelemetryEvent);
  const uint8_t nextEvent = static_cast<uint8_t>(event);
  const uint8_t selectedEvent = RegulatorTelemetry_SelectLastEvent(currentEvent, nextEvent);
  if ((selectedEvent != currentEvent) || (nextEvent == currentEvent)) {
    _lastTelemetryEvent = selectedEvent;
    _lastTelemetryEventTickMs = HAL_GetTick();
  }
}

RegulatorTelemetrySnapshot PressureRegulator::getTelemetrySnapshot() const {
  RegulatorTelemetrySnapshot snapshot{};
  snapshot.flags = _buildTelemetryFlags();
  snapshot.watchdogEnabled = static_cast<uint8_t>(
      Watchdog_GetTaskLastSeenAgeMs(_watchdogTaskId(), &snapshot.watchdogAgeMs));
  snapshot.lastEvent = static_cast<uint8_t>(_lastTelemetryEvent);
  snapshot.lastEventAgeMs = REG_TEL_AGE_UNKNOWN;
  const uint32_t eventTick = static_cast<uint32_t>(_lastTelemetryEventTickMs);
  if ((snapshot.lastEvent != REG_TEL_EVENT_NONE) && (eventTick != 0u)) {
    snapshot.lastEventAgeMs = HAL_GetTick() - eventTick;
  }
  return snapshot;
}

void PressureRegulator::loadDefaultRuntimeConfig() {
  _readyCfg.readyTolRaw = PressureRegulatorMath::defaultReadyTolRaw(_sensorPort);
  _readyCfg.consecutiveSamples = 1u;
  _printTol = _readyCfg.readyTolRaw;

  if (_sensorPort == 0u) {
    _recoveryCfg = RecoveryConfig{};
    _recoveryCfg.activeTicks = 2;
    _recoveryCfg.baseBoostHz = 300;
    _recoveryCfg.pulseCoeffHzPerUs = 1;
    _recoveryCfg.pressureCoeffHzPerRaw = 0;
    _recoveryCfg.maxBoostHz = 1500;
    _recoveryCfg.recoveryFloorHz = 0;
    _recoveryCfg.recoveryExitErrorRaw = 3;
    _recoveryCfg.maxExtendTicks = 0;
    _recoveryCfg.allowExtendWhileUndershoot = false;
    _recoveryCfg.boostOnlyWhenUndershoot = true;
    _recoveryCfg.linearDecay = true;
  } else {
    _recoveryCfg.activeTicks = 8;
    _recoveryCfg.baseBoostHz = 2000;
    _recoveryCfg.pulseCoeffHzPerUs = 2;
    _recoveryCfg.pressureCoeffHzPerRaw = 1;
    _recoveryCfg.maxBoostHz = 10000;
    _recoveryCfg.recoveryFloorHz = 1200;
    _recoveryCfg.recoveryExitErrorRaw = 4;
    _recoveryCfg.maxExtendTicks = 4;
    _recoveryCfg.allowExtendWhileUndershoot = true;
    _recoveryCfg.boostOnlyWhenUndershoot = true;
    _recoveryCfg.linearDecay = true;
  }

  _slewCfgTrack = SlewConfig{MAX_HZ_DELTA_PER_LOOP, MAX_HZ_DELTA_PER_LOOP, 0};
  if (_sensorPort == 0u) {
    _slewCfgPrint = SlewConfig{600, 1200, 0};
  } else {
    _slewCfgPrint = SlewConfig{1200, 450, 3};
  }
  _slewCfg = _printProfileEnabled ? _slewCfgPrint : _slewCfgTrack;
}

PressureRegulator::RuntimeConfigSnapshot PressureRegulator::getRuntimeConfigSnapshot() const {
  RuntimeConfigSnapshot snapshot{};
  snapshot.recovery = _recoveryCfg;
  snapshot.ready = _readyCfg;
  snapshot.activeSlew = _slewCfg;
  snapshot.trackSlew = _slewCfgTrack;
  snapshot.printSlew = _slewCfgPrint;
  snapshot.printProfileEnabled = _printProfileEnabled;
  return snapshot;
}

void PressureRegulator::restoreRuntimeConfigSnapshot(const RuntimeConfigSnapshot& snapshot) {
  taskENTER_CRITICAL();
  _recoveryCfg = snapshot.recovery;
  _readyCfg = snapshot.ready;
  _printTol = snapshot.ready.readyTolRaw;
  _slewCfgTrack = snapshot.trackSlew;
  _slewCfgPrint = snapshot.printSlew;
  _printProfileEnabled = snapshot.printProfileEnabled;
  _slewCfg = snapshot.activeSlew;
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryBypassRemaining = 0;
  _pulseReadiness = {};
  taskEXIT_CRITICAL();
}

void PressureRegulator::restoreDefaultRuntimeConfig() {
  taskENTER_CRITICAL();
  loadDefaultRuntimeConfig();
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryBypassRemaining = 0;
  _pulseReadiness = {};
  taskEXIT_CRITICAL();
}

void PressureRegulator::applyRuntimeRecoveryConfig(const RecoveryConfig& cfg) {
  taskENTER_CRITICAL();
  _recoveryCfg = cfg;
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryBypassRemaining = 0;
  taskEXIT_CRITICAL();
}

void PressureRegulator::applyRuntimeSlewConfig(const SlewConfig& cfg) {
  taskENTER_CRITICAL();
  if (_printProfileEnabled) {
    _slewCfgPrint = cfg;
  } else {
    _slewCfgTrack = cfg;
  }
  _slewCfg = cfg;
  taskEXIT_CRITICAL();
}

void PressureRegulator::applyRuntimeReadyConfig(const ReadyConfig& cfg) {
  taskENTER_CRITICAL();
  _readyCfg = cfg;
  _printTol = cfg.readyTolRaw;
  _pulseReadiness = {};
  taskEXIT_CRITICAL();
}

void PressureRegulator::seedControlTarget(int32_t targetRaw, uint32_t tickMs) {
  _controlTargetFixed = PressureRegulatorMath::targetRawToFixed(
      targetRaw,
      TARGET_RAMP_FRACTIONAL_BITS);
  _targetRampLastTickMs = tickMs;
  _targetRampInitialized = true;
}

int32_t PressureRegulator::controlTargetRaw() const {
  if (!_targetRampInitialized) {
    return _target;
  }
  return PressureRegulatorMath::targetFixedToRaw(
      _controlTargetFixed,
      TARGET_RAMP_FRACTIONAL_BITS);
}

int32_t PressureRegulator::advanceControlTarget(uint32_t tickMs) {
  if (!_targetRampInitialized) {
    seedControlTarget(_target, tickMs);
    return _target;
  }
  const uint32_t elapsedMs = tickMs - _targetRampLastTickMs;
  _controlTargetFixed = PressureRegulatorMath::advanceRampedTarget(
      _controlTargetFixed,
      _target,
      kSetpointSlewRawPerSec,
      elapsedMs,
      TARGET_RAMP_FRACTIONAL_BITS);
  _targetRampLastTickMs = tickMs;
  return controlTargetRaw();
}

int32_t PressureRegulator::seedFromMeasurement(uint32_t tickMs) {
  const auto* sensor = PressureSensor::instance();
  const int32_t measured = sensor ? sensor->getLatestRaw(_sensorPort) : _target;
  int32_t start = measured;
  if (start < activeMinTarget()) start = activeMinTarget();
  if (start > _maxTarget) start = _maxTarget;
  seedControlTarget(start, tickMs);
  return measured;
}

void PressureRegulator::updateRequestedTarget(int32_t requestedTarget) {
  // The higher-priority control task must see one consistent ramp, target,
  // readiness and response budget. No waits or logging while publishing.
  taskENTER_CRITICAL();
  LC_PROBE_START();
  const uint32_t nowMs = HAL_GetTick();
  if (_startup.waiting && _active) {
    // Treat the first command after enable like a target queued before start.
    // Do not slew from the nominal boot value after a long idle interval.
    const int32_t measured = seedFromMeasurement(nowMs);
    _lastError = measured - controlTargetRaw();
  } else {
    (void)advanceControlTarget(nowMs);
  }
  const bool changed = _startup.publish(_target, requestedTarget);
  if (changed) _response.begin(nowMs, _response.awaitingReturn);
  _target = requestedTarget;
  _pressureOk = false;
  _pulseReadiness = {};
  if (changed && _active && (_stepper != nullptr)) {
    _targetTransitionMonitorActive = true;
    _targetTransitionTravelLogged = false;
    _targetTransitionStartPosition = _stepper->getPosition();
  } else if (changed) {
    _targetTransitionMonitorActive = false;
    _targetTransitionTravelLogged = false;
  }
  LC_PROBE_END(Target);
  taskEXIT_CRITICAL();
}

void PressureRegulator::updateTargetTransitionMonitor(int32_t position,
                                                      bool rampActive,
                                                      bool pressureReady) {
  if (!_targetTransitionMonitorActive) {
    return;
  }

  const uint32_t absPosition = static_cast<uint32_t>(llabs(static_cast<long long>(position)));
  const int64_t delta = static_cast<int64_t>(position) -
                        static_cast<int64_t>(_targetTransitionStartPosition);
  const uint32_t absDelta = static_cast<uint32_t>((delta < 0) ? -delta : delta);
  if (!_targetTransitionTravelLogged &&
      ((absPosition >= kTransitionTravelWarnAbsSteps) ||
       (absDelta >= kTransitionTravelWarnDeltaSteps))) {
    Logger::instance()->log("[PReg] setpoint travel warn port=%u pos=%ld delta=%lu target=%ld control=%ld\r\n",
                            static_cast<unsigned>(_sensorPort),
                            static_cast<long>(position),
                            static_cast<unsigned long>(absDelta),
                            static_cast<long>(_target),
                            static_cast<long>(controlTargetRaw()));
    _targetTransitionTravelLogged = true;
  }

  if (!rampActive && pressureReady) {
    _targetTransitionMonitorActive = false;
  }
}


void PressureRegulator::start(bool clearSafetyFault, bool transportResume) {
  if (!canStart(clearSafetyFault)) return;
  _active = true;
  if (clearSafetyFault) PressureSensor::instance()->clearSafetyFault(_sensorPort);
  prepareStart(transportResume);
  wakeAfterStart();
}

bool PressureRegulator::canStart(bool clearSafetyFault) {
  if (_active || Orchestrator::regulatorBlocked()) return false;
  if (!_taskHandle || !_stepper) {
    motionFailed(RegulatorMotion::Phase::Regulation, RegulatorMotion::Reason::StartRejected);
    return false;
  }
  auto* sensor = PressureSensor::instance();
  if (!sensor) {
    PressureResponse::Evidence evidence;
    evidence.capture(PressureResponse::Failure::Unavailable, _sensorPort, {}, HAL_GetTick(), _vent);
    pressureFailed(evidence);
    return false;
  }
  return clearSafetyFault || !sensor->isSafetyFaultLatched(_sensorPort);
}

void PressureRegulator::prepareStart(bool transportResume) {
  _quiet = {};
  _I_contrib     = 0;
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryTicksExtended = 0;
  _recoveryBypassRemaining = 0;
  _pulseReadiness = {};

  if (_innerPort != nullptr && _innerPin != 0) {
    __HAL_GPIO_EXTI_CLEAR_FLAG(_innerPin);
  }
  if (_stepper) _stepper->enableMotor();  // <-- ensure enabled

  const int32_t measured = seedFromMeasurement(HAL_GetTick());
  _targetTransitionMonitorActive = !_startup.waiting && controlTargetRaw() != _target && _stepper;
  _targetTransitionTravelLogged = false;
  _targetTransitionStartPosition = (_stepper != nullptr) ? _stepper->getPosition() : 0;

  _lastError = measured - controlTargetRaw();
  _integral  = 0;

  // seed step speed from proportional term only
  int64_t uS = (int64_t)_KPc  * (int64_t)_lastError; // scaled
  uint32_t initHz = (uint32_t)( llabs(uS) / GAIN );
  if (initHz < _minHz) initHz = _minHz;
  if (initHz > _maxHz) initHz = _maxHz;
  bool dir = (_lastError < 0);

  _lastRateHz = initHz;
  _lastDir    = dir;
  _stepping   = false;
  _pressureOk = false;
  if (transportResume) _response.resume(HAL_GetTick());
  else _response.begin(HAL_GetTick());
}

void PressureRegulator::wakeAfterStart() {
#if LC_PRESSURE_QUALIFICATION == 1
  PressureProbe::loop(_sensorPort, true);
#endif
  if (_taskHandle) vTaskResume(_taskHandle);
  _releaseWatchdog(WatchdogHold::Inactive, true);
  _recordTelemetryEvent(REG_TEL_EVENT_START);
  Logger::instance()->log("[PReg] START port=%u handle=%p\r\n",
                          (unsigned)_sensorPort, _taskHandle);
  //  if (_taskHandle) xTaskNotifyGive(_taskHandle);
}

void PressureRegulator::resumeAfterPause() {
  start(true, true);
}

void PressureRegulator::pause() {
  taskENTER_CRITICAL();
  _active = false;
  _pressureOk = false;
  _pulseReadiness = {};
  _quiet = {};
  _response.hold();
  taskEXIT_CRITICAL();
  _holdWatchdog(WatchdogHold::Inactive);
  // An autonomous home runs on this task. Let cooperative cancellation unwind
  // it and close the valve before the task is suspended or left idle.
  if (_taskHandle && !_homing) vTaskSuspend(_taskHandle);
  if (_stepping) { _stepper->stop(); _stepping = false; }
  _integral = 0;
  _targetTransitionMonitorActive = false;
  _targetTransitionTravelLogged = false;
  _recordTelemetryEvent(REG_TEL_EVENT_PAUSE);
}

bool PressureRegulator::enterMotionHold() {
  if (!_canEnterMotionHold()) {
    return false;
  }
  if (_motionHoldActive) {
    return true;
  }

  taskENTER_CRITICAL();
  _motionHoldActive = true;
  _response.hold();
  _pressureOk = false;
  _pulseReadiness = {};
  _quiet = {};
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryTicksExtended = 0;
  _recoveryBypassRemaining = 0;
  _targetTransitionMonitorActive = false;
  _targetTransitionTravelLogged = false;
  _integral = 0;
  _I_contrib = 0;
  taskEXIT_CRITICAL();

  if (_stepping && _stepper != nullptr) {
    _stepper->stop();
    _stepping = false;
  }
  if (_doneBit != 0u) {
    xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
  }
  _holdWatchdog(WatchdogHold::MotionHold);
  vTaskSuspend(_taskHandle);
  _recordTelemetryEvent(REG_TEL_EVENT_MOTION_HOLD_ENTER);
  return true;
}

void PressureRegulator::exitMotionHold() {
  if (!_motionHoldActive || _taskHandle == nullptr) {
    return;
  }

  taskENTER_CRITICAL();
  const int32_t measured = seedFromMeasurement(HAL_GetTick());
  _targetTransitionMonitorActive = !_startup.waiting && controlTargetRaw() != _target && _stepper;
  _targetTransitionTravelLogged = false;
  _targetTransitionStartPosition = (_stepper != nullptr) ? _stepper->getPosition() : 0;
  _lastError = measured - controlTargetRaw();
  _integral = 0;
  _I_contrib = 0;
  _pressureOk = false;
  _pulseReadiness = {};
  _quiet = {};
  _recoveryActive = false;
  _recoveryTicksRemaining = 0;
  _recoveryCurrentBoostHz = 0;
  _recoveryTicksExtended = 0;
  _recoveryBypassRemaining = 0;
  _lastRateHz = 0;
  _stepping = false;
  _motionHoldActive = false;
  taskEXIT_CRITICAL();

  if (_innerPort != nullptr && _innerPin != 0) {
    __HAL_GPIO_EXTI_CLEAR_FLAG(_innerPin);
  }
  if (_stepper != nullptr) {
    _stepper->enableMotor();
  }
  _releaseWatchdog(WatchdogHold::MotionHold, true);
  _recordTelemetryEvent(REG_TEL_EVENT_MOTION_HOLD_EXIT);
  vTaskResume(_taskHandle);
}

//void PressureRegulator::setPrintProfile(bool enabled) {
//  _KPc = enabled ? _KP_print : _KP_track;
//  _KIc = enabled ? _KI_print : _KI_track;
//  _KDc = enabled ? _KD_print : _KD_track;
//  _maxHzDeltaPerLoop = enabled ? _maxHzDeltaPerLoop_print : 2000;
//}

void PressureRegulator::setPrintProfile(bool enabled) {
  taskENTER_CRITICAL();  // avoid races with controlLoop on _integral/_KIc

  PressureRegulatorMath::ProfileState state{};
  state.kpCurrent = _KPc;
  state.kiCurrent = _KIc;
  state.kdCurrent = _KDc;
  state.kpPrint = _KP_print;
  state.kiPrint = _KI_print;
  state.kdPrint = _KD_print;
  state.kpTrack = _KP_track;
  state.kiTrack = _KI_track;
  state.kdTrack = _KD_track;
  state.integral = _integral;
  state.iContrib = _I_contrib;
  state.iCap = I_CAP;
  state.maxHzDeltaPerLoop = _slewCfg.maxHzDeltaUpPerLoop;
  state.maxHzDeltaPrint = _slewCfgPrint.maxHzDeltaUpPerLoop;
  state.maxHzDeltaTrack = _slewCfgTrack.maxHzDeltaUpPerLoop;

  state = PressureRegulatorMath::applyPrintProfile(state, enabled);

  _KPc = state.kpCurrent;
  _KIc = state.kiCurrent;
  _KDc = state.kdCurrent;
  _integral = state.integral;
  _I_contrib = state.iContrib;
  _printProfileEnabled = enabled;
  _slewCfg = enabled ? _slewCfgPrint : _slewCfgTrack;

  taskEXIT_CRITICAL();
}

bool PressureRegulator::beginDispenseQuiet(uint32_t /*pre_ms*/) {
  taskENTER_CRITICAL();
  LC_PROBE_START();
  if (!_active || _homing || _resetting || _motionHoldActive || Orchestrator::regulatorBlocked()) {
    LC_PROBE_END(Quiet);
    taskEXIT_CRITICAL();
    return false;
  }
  _response.hold();
  _quiet.begin();
  // Stop any in-flight “infinite” move so we won’t resume with stale sign/speed.
  if (_stepping) {
    _stepper->stop();
    _stepping = false;
  }

  // Reset derivative baseline to avoid a D-kick when we resume
  int32_t p = _target;
  if (PressureSensor::instance()) {
    p = static_cast<int32_t>(PressureSensor::instance()->getLatestRaw(_sensorPort));
  }
  _lastError = p - controlTargetRaw();
  LC_PROBE_END(Quiet);
  taskEXIT_CRITICAL();
  _recordTelemetryEvent(REG_TEL_EVENT_QUIET_BEGIN);
  recordTraceEvent(PressureTraceEventType::QuietStart);
  return true;
}

void PressureRegulator::endDispenseQuiet(uint32_t post_ms) {
  taskENTER_CRITICAL();
  _quiet.finish(xTaskGetTickCount(), pdMS_TO_TICKS(post_ms));
  taskEXIT_CRITICAL();
  _recordTelemetryEvent(REG_TEL_EVENT_QUIET_END);
  recordTraceEvent(PressureTraceEventType::QuietEnd, static_cast<uint16_t>(post_ms));
}

void PressureRegulator::notifyPulseStart(const DisturbanceEvent& ev) {
  _recoveryPressureAtTrigger = ev.pressureAtTrigger;
  _recoveryPulseWidthUs = ev.pulseWidthUs;
  _recoveryTriggerTickMs = ev.tickMs;
  recordTraceEvent(PressureTraceEventType::PulseStart, ev.pulseWidthUs, ev.pressureAtTrigger);
}

void PressureRegulator::notifyPulseEnd(const DisturbanceEvent& ev) {
  // Preserve the original event order for standalone valve diagnostics.
  recordCompletedPulse(ev);
  beginPulseRecovery(ev);
}

void PressureRegulator::recordCompletedPulse(const DisturbanceEvent& ev) {
  recordTraceEvent(PressureTraceEventType::PulseEnd, ev.pulseWidthUs, ev.pressureAtTrigger);
}

// Preserve the existing recovery trigger. A queued pulse records its end
// separately, after the valve timer has stopped with an update event.
void PressureRegulator::beginPulseRecovery(const DisturbanceEvent& ev) {
  taskENTER_CRITICAL();
  LC_PROBE_START();
  if (!_active || _homing || _resetting || _motionHoldActive || Orchestrator::regulatorBlocked()) {
    LC_PROBE_END(Recovery);
    taskEXIT_CRITICAL();
    return;
  }
  _response.disturbed();
  _recoveryPressureAtTrigger = ev.pressureAtTrigger;
  _recoveryPulseWidthUs = ev.pulseWidthUs;
  _recoveryTriggerTickMs = ev.tickMs;
  _recoveryInitialBoostHz = PressureRegulatorMath::computeRecoveryBoostHz(
      ev.pressureAtTrigger,
      ev.pulseWidthUs,
      PressureRegulatorMath::RecoveryConfig{
          _recoveryCfg.activeTicks,
          _recoveryCfg.baseBoostHz,
          _recoveryCfg.pulseCoeffHzPerUs,
          _recoveryCfg.pressureCoeffHzPerRaw,
          _recoveryCfg.maxBoostHz,
          _recoveryCfg.recoveryFloorHz,
          _recoveryCfg.recoveryExitErrorRaw,
          _recoveryCfg.maxExtendTicks,
          _recoveryCfg.allowExtendWhileUndershoot,
          _recoveryCfg.boostOnlyWhenUndershoot,
          _recoveryCfg.linearDecay},
      static_cast<uint16_t>(_minTarget));
  _recoveryTicksInitial = _recoveryCfg.activeTicks;
  _recoveryTicksRemaining = _recoveryCfg.activeTicks;
  _recoveryTicksExtended = 0u;
  _recoveryBypassRemaining = _slewCfg.recoveryBypassSlewTicks;
  _recoveryCurrentBoostHz = _recoveryInitialBoostHz;
  _recoveryActive = (_recoveryCurrentBoostHz > 0u) && (_recoveryTicksRemaining > 0u);
  const bool recovering = _recoveryActive;
  LC_PROBE_END(Recovery);
  taskEXIT_CRITICAL();
  if (recovering) {
    recordTraceEvent(
        PressureTraceEventType::RecoveryStart,
        static_cast<uint16_t>((_recoveryCurrentBoostHz > 0xFFFFu) ? 0xFFFFu : _recoveryCurrentBoostHz),
        _recoveryTicksRemaining);
  }
}

void PressureRegulator::restoreTraceTarget(TraceTarget saved) {
  // A diagnostic must not convert the factory reference into a request
  // for a later restart. Only restore a captured value while stopped.
  if (_active || saved.raw < activeMinTarget() || saved.raw > _maxTarget) return;
  setTargetSafe(saved.raw);
  _startup.waiting = saved.waiting && saved.raw == _minTarget;
}

void PressureRegulator::setTarget(int32_t p) {
  updateRequestedTarget(p);
}

void PressureRegulator::setRelativeTarget(bool sign, int32_t p) {
	if (sign) updateRequestedTarget(_target + p);
	else updateRequestedTarget(_target - p);
}

static inline float clampf(float v, float lo, float hi) {
  return (v < lo) ? lo : (v > hi) ? hi : v;
}


// Use these from Orchestrator (see above)
void PressureRegulator::setTargetSafe(int32_t requested) {
		  PressureRegulatorMath::TargetLimits limits{};
		  limits.currentTarget = _target;
		  limits.minTarget = activeMinTarget();
		  limits.maxTarget = _maxTarget;
		  limits.maxCmdStep = _maxCmdStep;
		  limits.maxRelStep = _maxRelStep;
		  updateRequestedTarget(PressureRegulatorMath::clampTarget(limits, requested));
		}

void PressureRegulator::setRelativeTargetSafe(bool sign, int32_t delta) {
		  PressureRegulatorMath::TargetLimits limits{};
		  limits.currentTarget = _target;
		  limits.minTarget = activeMinTarget();
		  limits.maxTarget = _maxTarget;
		  limits.maxCmdStep = _maxCmdStep;
		  limits.maxRelStep = _maxRelStep;
		  updateRequestedTarget(PressureRegulatorMath::clampRelativeTarget(limits, sign, delta));
}

void PressureRegulator::openValve() {
    taskENTER_CRITICAL();
    _vent.command(true, HAL_GetTick());
    _pressureOk = false;
    _pulseReadiness = {};
    HAL_GPIO_WritePin(_valvePort, _valvePin, GPIO_PIN_SET);
#if LC_PRESSURE_QUALIFICATION == 1
    PressureProbe::ventCommand(_sensorPort, true);
#endif
    taskEXIT_CRITICAL();
}
void PressureRegulator::closeValve() {
    taskENTER_CRITICAL();
    HAL_GPIO_WritePin(_valvePort, _valvePin, GPIO_PIN_RESET);
#if LC_PRESSURE_QUALIFICATION == 1
    PressureProbe::ventCommand(_sensorPort, false);
#endif
    if (_vent.open) {
      const uint32_t now = HAL_GetTick();
      _vent.command(false, now);
      // Closing a vent during cancellation does not prove the home finished.
      _response.begin(now);
      _pulseReadiness = {};
      _pressureOk = false;
    }
    taskEXIT_CRITICAL();
}

bool PressureRegulator::verifiedRecoveryReference() const {
  if (!_stepper || !_taskHandle || !_stepper->regulatorDriveIdle() || isValveOpen() ||
      _stepper->isLimitAssertedForDiagnostics() || (_innerPort && _innerPin && _isInnerLimitAsserted()))
    return false;
  const auto home = _stepper->getLastHomeDiagnosticSnapshot();
  const int32_t expected = StepperLimitPolicy::finalHomeBackoffSteps(kHomeBackoffDefault);
  return home.success && home.phase == Stepper::HomeDiagnosticSnapshot::Phase::FinalBackoff &&
      home.finalBackoffPositionSteps == expected && _stepper->getPosition() == expected;
}

HomeInterruptionPolicy::Outcome PressureRegulator::homeWithValve(
    uint32_t fastHz,
    uint32_t slowHz,
    uint32_t backoffSteps,
    HomeInterruptionPolicy::Origin origin,
    HomeInterruptionPolicy::CancellationToken* cancelToken,
    bool restoreDispenseOnSuccess) {
    using HomeInterruptionPolicy::Outcome;
    const bool recovery = !restoreDispenseOnSuccess && cancelToken &&
        origin == HomeInterruptionPolicy::Origin::Commanded && Orchestrator::recoveringRegulators();
    if (Orchestrator::regulatorBlocked() && !recovery) return Outcome::Canceled;
    if (_response.awaitingReturn &&
        (origin == HomeInterruptionPolicy::Origin::StepLimit || origin == HomeInterruptionPolicy::Origin::InnerLimit)) {
      PressureResponse::Evidence evidence;
      auto* sensor = PressureSensor::instance();
      evidence.capture(PressureResponse::Failure::RepeatedHome, _sensorPort,
                       sensor ? sensor->getControlSample(_sensorPort) : PressureControlSample{},
                       HAL_GetTick(), _vent, _response.elapsed, _response.travel);
      pressureFailed(evidence);
      return Outcome::Failed;
    }
    if (!_stepper || _homing || _resetting) {
      motionFailed(RegulatorMotion::Phase::InitialCheck, RegulatorMotion::Reason::StartRejected);
      return Outcome::Failed;
    }
    // An unexpected limit during closed-vent correction cannot start a
    // competing automatic vent/home/restart. Preserve the safety home and
    // the repeated-limit evidence above.
    if (_sensorPort == 1u && (origin == HomeInterruptionPolicy::Origin::StepLimit ||
                              origin == HomeInterruptionPolicy::Origin::InnerLimit)) {
      taskENTER_CRITICAL();
      auto* sensor = PressureSensor::instance();
      const bool interruptedExit = sensor && sensor->refuelExit().approaching();
      taskEXIT_CRITICAL();
      if (interruptedExit) {
        motionFailed(RegulatorMotion::Phase::Regulation, RegulatorMotion::Reason::UnexpectedLimit);
        return Outcome::Failed;
      }
    }
#if LC_REDUCED_HOME
    taskENTER_CRITICAL();
    const bool measuredHome = reducedHome().phase == ReducedHomeTrial::Phase::Homing &&
        reducedHome().port == _sensorPort && origin == HomeInterruptionPolicy::Origin::StepLimit;
    if (reducedHome().active() && !measuredHome)
      reducedHome().fail(ReducedHomeTrial::Fault::UnexpectedHome);
    taskEXIT_CRITICAL();
#endif
#if LC_STAGED_LIMIT
    auto& trial = limitTrial();
    const bool measured = trial.active();
    if (measured) {
      taskENTER_CRITICAL();
      const bool inner = origin == HomeInterruptionPolicy::Origin::InnerLimit;
      const bool valid = _sensorPort == trial.Port &&
          (inner || origin == HomeInterruptionPolicy::Origin::StepLimit) &&
          Orchestrator::instance()->pressureSessionLive() && !isValveOpen() &&
          !_stepper->isLimitAssertedForDiagnostics() && inner == _isInnerLimitAsserted() &&
          trial.trip(inner, _stepper->getPosition(), HAL_GetTick());
      if (!valid) trial.fail(PressureLimitTrial::Home);
      _stepper->stop();
      _stepping = false;
      trial.stopPos = _stepper->getPosition();
      taskEXIT_CRITICAL();
      if (!valid) return Outcome::Failed;
      auto& recorder = PressureTraceRecorder::instance();
      recorder.arm();
      recorder.start(trial.tripMs);
    }
#endif
    // An autonomous home may have claimed the regulator since the first
    // checks. Publish the owner and cancellation token together.
    taskENTER_CRITICAL();
    if (_homing || _resetting || (Orchestrator::regulatorBlocked() && !recovery)) {
      taskEXIT_CRITICAL();
      return Outcome::Canceled;
    }
    _homing = true;
    _homeOrigin = origin;
    if (cancelToken == nullptr) {
      _localHomeCancelToken.requested = false;
      ++_localHomeCancelToken.generation;
      cancelToken = &_localHomeCancelToken;
    }
    _activeHomeCancelToken = cancelToken;
    taskEXIT_CRITICAL();
    Printer::instance()->pauseDispense();
    _holdWatchdog(WatchdogHold::Recovery);
    _recordTelemetryEvent(REG_TEL_EVENT_HOME_BEGIN);
    TaskHandle_t me = xTaskGetCurrentTaskHandle();
    const bool calledFromOwnTask = (_taskHandle && me == _taskHandle);
    const bool taskHandlePresent = (_taskHandle != nullptr);
    Outcome outcome = Outcome::Failed;

    // If called externally, keep the control task still while homing owns the stepper.
    if (!calledFromOwnTask && _taskHandle) {
      vTaskSuspend(_taskHandle);
    }

    auto finishHome = [&]() {
      closeValve();
#if LC_STAGED_LIMIT
      if (measured) {
        taskENTER_CRITICAL();
        trial.released = !_isInnerLimitAsserted() && !_stepper->isLimitAssertedForDiagnostics();
        trial.close(outcome == Outcome::Succeeded && !isValveOpen() &&
                    Orchestrator::instance()->pressureSessionLive(), HAL_GetTick());
        if (trial.fault && outcome == Outcome::Succeeded) outcome = Outcome::Failed;
        taskEXIT_CRITICAL();
      }
#endif
#if LC_REDUCED_HOME
      if (measuredHome) {
        taskENTER_CRITICAL();
        reducedHome().closed(outcome == Outcome::Succeeded && !isValveOpen() &&
            Orchestrator::instance()->pressureSessionLive(), HAL_GetTick());
        if (reducedHome().failed() && outcome == Outcome::Succeeded) outcome = Outcome::Failed;
        taskEXIT_CRITICAL();
      }
#endif
      taskENTER_CRITICAL();
      // Publish successful completion and relinquish cancellation ownership
      // together. A restarted autonomous home finishes while still paused.
      if (outcome == Outcome::Succeeded) {
        if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
          outcome = Outcome::Canceled;
        } else if (_active || origin == HomeInterruptionPolicy::Origin::StepLimit ||
                   origin == HomeInterruptionPolicy::Origin::InnerLimit) {
          _response.begin(HAL_GetTick(), true);
        }
      }
      _homing = false;
      _homeOrigin = HomeInterruptionPolicy::Origin::None;
      _activeHomeCancelToken = nullptr;
#if LC_PRESSURE_QUALIFICATION == 1
      PressureProbe::loop(_sensorPort, true);
#endif
      taskEXIT_CRITICAL();
      _releaseWatchdog(WatchdogHold::Recovery, true);
      _recordTelemetryEvent(outcome == Outcome::Succeeded
          ? REG_TEL_EVENT_HOME_END_OK
          : REG_TEL_EVENT_HOME_END_FAIL);

      if (!calledFromOwnTask && _active && taskHandlePresent && !Orchestrator::regulatorBlocked()) {
        vTaskResume(_taskHandle);
      }

      if (outcome == Outcome::Succeeded) {
        if (restoreDispenseOnSuccess && !Orchestrator::regulatorBlocked()) {
          Printer::instance()->resumeDispense();
        }
        Logger::instance()->log("homing-complete\r\n");
      } else if (outcome == Outcome::Canceled) {
        Printer::instance()->cancelDispense();
        Logger::instance()->log("[PReg] Homing canceled; dispense remains stopped\r\n");
      } else {
        Printer::instance()->cancelDispense();
        Logger::instance()->log("[PReg] Homing failed or timed out; dispense canceled\r\n");
      }
    };

    // Do not reopen a vent if pause won the race after publishing the token.
    taskENTER_CRITICAL();
    if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
      taskEXIT_CRITICAL();
      outcome = Outcome::Canceled;
      finishHome();
      return outcome;
    }

    openValve();
    taskEXIT_CRITICAL();
#if LC_STAGED_LIMIT
    if (measured) {
      trial.vented = isValveOpen();
      if (!trial.vented || trial.fault || !Orchestrator::instance()->pressureSessionLive()) {
        finishHome();
        return outcome;
      }
    }
#endif
#if LC_REDUCED_HOME
    if (measuredHome) {
      taskENTER_CRITICAL();
      reducedHome().vented = isValveOpen();
      const bool permitted = reducedHome().vented && !reducedHome().failed() &&
          Orchestrator::instance()->pressureSessionLive();
      taskEXIT_CRITICAL();
      if (!permitted) {
        _stepper->stop();
        _stepping = false;
        finishHome();
        return outcome;
      }
    }
#endif
	Logger::instance()->log("homing-valve open\r\n");

    if (_stepping) {
        _stepper->stop();
        _stepping = false;
        vTaskDelay(pregMsToAtLeast1Tick(10u));
    }

    if (recovery && !Orchestrator::recoveringRegulators()) {
      outcome = Outcome::Canceled;
      finishHome();
      return outcome;
    }
    outcome = _stepper->home(fastHz, slowHz, backoffSteps, cancelToken);
    if (recovery && outcome == Outcome::Succeeded) {
      _vacuumMode = false;
      _pressureOk = false;
      _pulseReadiness = {};
      if (_target < _minTarget) updateRequestedTarget(_minTarget);
    }
    if (outcome == Outcome::Failed) {
      const auto home = _stepper->getLastHomeDiagnosticSnapshot();
      static_assert(uint8_t(Stepper::HomeDiagnosticSnapshot::Phase::FinalBackoff) ==
                    uint8_t(RegulatorMotion::Phase::FinalBackoff), "Regulator phase mismatch");
      const auto phase = home.phase == Stepper::HomeDiagnosticSnapshot::Phase::NotStarted
          ? RegulatorMotion::Phase::InitialCheck : static_cast<RegulatorMotion::Phase>(home.phase);
      motionFailed(phase,
          home.failure == RegulatorMotion::Reason::None ? RegulatorMotion::Reason::InvalidReference : home.failure);
    } else if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
      outcome = Outcome::Canceled;
    }
    finishHome();
    return outcome;
}

bool PressureRegulator::cancelActiveHome() {
  taskENTER_CRITICAL();
  if (!_homing || _activeHomeCancelToken == nullptr) {
    taskEXIT_CRITICAL();
    return false;
  }
  if (_homeOrigin != HomeInterruptionPolicy::Origin::None &&
      _homeOrigin != HomeInterruptionPolicy::Origin::Commanded) {
    _interruptedHomeOrigin = _homeOrigin;
  }
  _activeHomeCancelToken->requested = true;
  if (_stepper != nullptr) {
    _stepper->stop();
  }
  closeValve();
  taskEXIT_CRITICAL();
  return true;
}

bool PressureRegulator::hasInterruptedAutonomousHome() const {
  return _interruptedHomeOrigin != HomeInterruptionPolicy::Origin::None;
}

HomeInterruptionPolicy::Outcome PressureRegulator::restartInterruptedAutonomousHome() {
  const auto origin = _interruptedHomeOrigin;
  if (origin == HomeInterruptionPolicy::Origin::None) {
    return HomeInterruptionPolicy::Outcome::NotStarted;
  }
  _interruptedHomeOrigin = HomeInterruptionPolicy::Origin::None;
  _localHomeCancelToken.requested = false;
  ++_localHomeCancelToken.generation;
  const auto outcome = homeWithValve(
      kHomeFastHzDefault,
      kHomeSlowHzDefault,
      kHomeBackoffDefault,
      origin,
      &_localHomeCancelToken,
      false);
  if (outcome == HomeInterruptionPolicy::Outcome::Canceled) {
    _interruptedHomeOrigin = origin;
  }
  return outcome;
}

void PressureRegulator::discardInterruptedHome() {
  _interruptedHomeOrigin = HomeInterruptionPolicy::Origin::None;
  _localHomeCancelToken.requested = false;
}

void PressureRegulator::logPressureFailure(const PressureResponse::Evidence& e, bool diagnostic) {
  Logger::instance()->log(
      "[Pressure] source=%s check=%s port=%u age_ms=%lu incoming=%u previous=%u reject=%u "
      "vent_open=%u since_vent_ms=%lu elapsed_ms=%lu travel=%lu\r\n",
      diagnostic ? "diagnostic" : "control", PressureResponse::name(e.failure), unsigned(e.port),
      (unsigned long)e.age, unsigned(e.incoming), unsigned(e.previous), unsigned(e.reject),
      unsigned(e.ventOpen), (unsigned long)e.sinceVent, (unsigned long)e.elapsed, (unsigned long)e.travel);
}

void PressureRegulator::pressureFailed(const PressureResponse::Evidence& evidence) {
  const auto reason = PressureResponse::wireReason(evidence.failure);
  Orchestrator::reportRegulatorFault(_sensorPort, RegulatorMotion::Phase::Regulation, reason, &evidence);
  _pressureOk = false;
  _pulseReadiness = {};
  if (_stepping) _stepper->stop();
  _stepping = false;
  Printer::instance()->cancelDispense();
}

void PressureRegulator::motionFailed(RegulatorMotion::Phase phase, RegulatorMotion::Reason reason) {
  Orchestrator::reportRegulatorFault(_sensorPort, phase, reason);
  _pressureOk = false;
  _pulseReadiness = {};
  if (_stepper) _stepper->stop();
  _stepping = false;
  Printer::instance()->cancelDispense();
}

RegulatorMotion::Reason PressureRegulator::moveAndVerify(
    int32_t target, uint32_t rate, CrashTaskId caller, VentedMove kind, bool& canceled) {
  using RegulatorMotion::Reason;
  const bool vacuumMove = kind != VentedMove::Reset;
  const bool exitReset = kind == VentedMove::VacuumExit;
  canceled = false;
  if (!_stepper || target < 0 || !rate || Orchestrator::regulatorBlocked())
    return Reason::StartRejected;
  const int32_t origin = _stepper->getPosition();
  const int64_t delta = int64_t(target) - origin;
  const uint32_t steps = static_cast<uint32_t>(delta < 0 ? -delta : delta);
  if (steps == 0u) {
    return RegulatorMotion::stationaryResult(!_stepper->regulatorDriveIdle(),
                                              _stepper->isLimitAssertedForDiagnostics());
  }
  if (!_stepper->regulatorDriveIdle()) return Reason::StartRejected;
  if (vacuumMove && Orchestrator::vacuumInhibited()) {
    canceled = true;
    return Reason::None;
  }
  const auto started = _stepper->moveTo(true, uint32_t(target), rate, 2000u, vacuumMove);
  if (started == Stepper::DirectMoveStartStatus::VacuumCanceled) {
    canceled = true;
    return Reason::None;
  }
  if (started != Stepper::DirectMoveStartStatus::Started) return Reason::StartRejected;
  // Pause may only finish a move that actually won admission. Keep the vent
  // open and the existing progress, endpoint, limit and watchdog checks live.
  if (vacuumMove) Orchestrator::noteVacuumTravel();
  const uint32_t timeout = Stepper::recommendedWaitTimeoutMs(steps, rate);
  const uint32_t start = HAL_GetTick();
  RegulatorMotion::Progress progress;
  progress.begin(start);
#if LC_PRESSURE_QUALIFICATION == 1
  if (exitReset) PressureProbe::exitArm(start, origin, rate, timeout);
#endif
  for (;;) {
    if (caller != CRASH_TASK_NONE) Watchdog_CheckIn(caller);
    const auto move = _stepper->getLastDirectMoveSnapshot();
    if (move.state != Stepper::DirectMoveState::Running) {
#if LC_PRESSURE_QUALIFICATION == 1
      if (exitReset) PressureProbe::exitObserve(move.targetPosition, move.endPosition,
                                               move.requestedEdges, move.emittedEdges);
#endif
      const bool complete = move.state == Stepper::DirectMoveState::Completed &&
          move.terminalReason == Stepper::DirectMoveTerminalReason::Completed;
      const auto reason = RegulatorMotion::finiteResult(complete,
          move.state == Stepper::DirectMoveState::LimitAborted, target, move.targetPosition,
          move.endPosition, _stepper->getPosition(), move.requestedEdges, move.emittedEdges);
      if (reason != Reason::None) return reason;
      if (!_stepper->regulatorDriveIdle()) return Reason::EarlyStop;
      if (_stepper->isLimitAssertedForDiagnostics()) return Reason::UnexpectedLimit;
      if (exitReset) {
        // The direct driver counts both edges of each native STEP cycle.
        // Matching counters alone could describe an entirely different move.
        const auto request = MotionUnitScale::quantizeDisplacement(origin, delta);
        if (!request.valid || request.target != target || move.startPosition != origin)
          return Reason::Endpoint;
        if (move.requestedEdges != 2u * request.nativeStepCycles) return Reason::EarlyStop;
        if (HAL_GetTick() - start >= timeout) return Reason::Timeout;
      }
      return Reason::None;
    }
    const auto reason = _stepper->checkRegulatorProgress(progress, rate, true);
    if (reason != Reason::None) return reason;
    if (HAL_GetTick() - start >= timeout) return Reason::Timeout;
    if (Orchestrator::regulatorBlocked() || (vacuumMove && Orchestrator::vacuumInterrupted()))
      return Reason::EarlyStop;
    if (exitReset) {
      auto& sensor = *PressureSensor::instance();
      taskENTER_CRITICAL();
      const auto& exit = sensor.refuelExit();
      const bool lost = exit.phase != RefuelExitGuard::Phase::Reset ||
          !exitPermittedLocked(sensor, true) || !_vent.open || !isValveOpen();
      taskEXIT_CRITICAL();
      if (lost) return Reason::EarlyStop;
    }
    vTaskDelay(pregMsToAtLeast1Tick(5u));
  }
}

bool PressureRegulator::exitEndpoint() const {
    return !_vent.open && !isValveOpen() && _stepper->regulatorDriveIdle() &&
        _stepper->getPosition() == static_cast<int32_t>(_resetPos) &&
        !_stepper->isLimitAssertedForDiagnostics() &&
        !(_innerPort && _innerPin && _isInnerLimitAsserted());
}

bool PressureRegulator::resetSyringe(CrashTaskId callerWatchdogTaskId, bool vacuumExit) {
    _resetting = true;
    _holdWatchdog(WatchdogHold::Recovery);
    _recordTelemetryEvent(REG_TEL_EVENT_RESET_BEGIN);
    Printer::instance()->pauseDispense();
    if (vacuumExit) {
      taskENTER_CRITICAL();
      auto& sensor = *PressureSensor::instance();
      const bool open = sensor.refuelExit().phase == RefuelExitGuard::Phase::Reset &&
                        sensor.refuelExit().firstNormal() && exitPermittedLocked(sensor) &&
                        !_vent.open && !isValveOpen() && _stepper->regulatorDriveIdle();
      if (open) openValve();
#if LC_PRESSURE_QUALIFICATION == 1
      if (open) PressureProbe::exitOpen(_vent.open && isValveOpen());
#endif
      taskEXIT_CRITICAL();
      if (!open) {
        _resetting = false;
        _releaseWatchdog(WatchdogHold::Recovery, true);
        _recordTelemetryEvent(REG_TEL_EVENT_RESET_END_FAIL);
        return false;
      }
    } else {
      openValve();
    }
    if (_stepping) {
      _stepper->stop();
      _stepping = false;
      vTaskDelay(pregMsToAtLeast1Tick(10u));
    }
    bool canceled;
    const auto reason = moveAndVerify(_resetPos, _maxHz ? _maxHz : 500u, callerWatchdogTaskId,
                                      vacuumExit ? VentedMove::VacuumExit : VentedMove::Reset, canceled);
    if (reason != RegulatorMotion::Reason::None) {
      motionFailed(RegulatorMotion::Phase::SyringeReset, reason);
    }
    taskENTER_CRITICAL();
    closeValve();
    if (vacuumExit) PressureSensor::instance()->refuelExit().closed();
#if LC_PRESSURE_QUALIFICATION == 1
    if (vacuumExit) PressureProbe::exitClose(PressureSensor::instance()->refuelExit().serial,
                                             !_vent.open && !isValveOpen(), uint8_t(reason));
#endif
    taskEXIT_CRITICAL();
    unsigned slices = 0;
    const TickType_t start = xTaskGetTickCount();
    const TickType_t slice = pregMsToAtLeast1Tick(20u);
    if (!canceled && reason == RegulatorMotion::Reason::None) {
      for (; slices < 50 && !Orchestrator::regulatorBlocked(); ++slices) {
        if (vacuumExit) {
          taskENTER_CRITICAL();
          const bool settle = exitPermittedLocked(*PressureSensor::instance()) &&
                              !_vent.open && !isValveOpen();
          taskEXIT_CRITICAL();
          if (!settle) break;
        }
        if (callerWatchdogTaskId != CRASH_TASK_NONE) Watchdog_CheckIn(callerWatchdogTaskId);
        vTaskDelay(slice);
      }
    }
    const bool resetOk = !canceled && reason == RegulatorMotion::Reason::None && !Orchestrator::regulatorBlocked() &&
                         (!vacuumExit || (!Orchestrator::vacuumInhibited() && slices == 50 &&
                          xTaskGetTickCount() - start >= 50u * slice && exitEndpoint()));
#if LC_PRESSURE_QUALIFICATION == 1
    if (vacuumExit) PressureProbe::exitSettle(uint8_t(slices), xTaskGetTickCount() - start, resetOk);
#endif
    if (resetOk && !vacuumExit) Printer::instance()->resumeDispense();
    _resetting = false;
    _releaseWatchdog(WatchdogHold::Recovery, true);
    _recordTelemetryEvent(resetOk ? REG_TEL_EVENT_RESET_END_OK : REG_TEL_EVENT_RESET_END_FAIL);
    return resetOk;
}

bool PressureRegulator::enterVacuumMode(int32_t targetRaw,
                                        uint32_t prepPositionSteps,
                                        uint32_t moveHz,
                                        CrashTaskId callerWatchdogTaskId) {
    if (_sensorPort != 1 || Orchestrator::vacuumInhibited()) return false;
    if (_stepper == nullptr) {
      Logger::instance()->log("[PReg] Vacuum enter failed: no stepper\r\n");
      return false;
    }

    if (prepPositionSteps == 0u) prepPositionSteps = 20000u;
    if (moveHz == 0u) moveHz = 5000u;

    if (targetRaw < _vacuumMinTarget) targetRaw = _vacuumMinTarget;
    if (targetRaw > _minTarget) targetRaw = _minTarget;

    Printer::instance()->pauseDispense();
    pause();
    if (homeWithValveFast(HomeInterruptionPolicy::Origin::Commanded, nullptr, false) !=
        HomeInterruptionPolicy::Outcome::Succeeded) return false;
    return enterVacuumModeAfterHome(
        targetRaw,
        prepPositionSteps,
        moveHz,
        callerWatchdogTaskId);
}

bool PressureRegulator::enterVacuumModeAfterHome(int32_t targetRaw,
                                                 uint32_t prepPositionSteps,
                                                 uint32_t moveHz,
                                                 CrashTaskId callerWatchdogTaskId) {
    if (_sensorPort != 1 || Orchestrator::vacuumInhibited()) return false;
    if (_stepper == nullptr) {
      Logger::instance()->log("[PReg] Vacuum enter failed: no stepper\r\n");
      return false;
    }

    if (prepPositionSteps == 0u) prepPositionSteps = 20000u;
    if (moveHz == 0u) moveHz = 5000u;

    if (targetRaw < _vacuumMinTarget) targetRaw = _vacuumMinTarget;
    if (targetRaw > _minTarget) targetRaw = _minTarget;

    const auto homeSnapshot = _stepper->getLastHomeDiagnosticSnapshot();
    if (!homeSnapshot.success) {
      _vacuumMode = false;
      _resetting = false;
      closeValve();
      motionFailed(RegulatorMotion::Phase::VacuumPrep, RegulatorMotion::Reason::InvalidReference);
      Logger::instance()->log("[PReg] Vacuum enter failed: refuel home failed\r\n");
      return false;
    }

    Printer::instance()->pauseDispense();
    pause();
    _resetting = true;
    openValve();

    if (_stepping) {
      _stepper->stop();
      _stepping = false;
      vTaskDelay(pregMsToAtLeast1Tick(10u));
    }

    _stepper->enableMotor();
    bool canceled;
    const auto reason = moveAndVerify(static_cast<int32_t>(prepPositionSteps), moveHz,
                                      callerWatchdogTaskId, VentedMove::VacuumPrep, canceled);
    if (reason != RegulatorMotion::Reason::None) {
      motionFailed(RegulatorMotion::Phase::VacuumPrep, reason);
    }
    closeValve();
    _resetting = false;
    if (canceled || reason != RegulatorMotion::Reason::None || Orchestrator::vacuumInhibited()) {
      _vacuumMode = false;
      return false;
    }

    if (!commitVacuumTarget(targetRaw, true, true)) return false;
    Logger::instance()->log("[PReg] Vacuum mode active target=%ld prep=%lu\r\n",
                            (long)targetRaw,
                            (unsigned long)prepPositionSteps);
    return true;
}

void PressureRegulator::cancelVacuumMode() {
    if (!_vacuumMode) return;
    if (_active) pause();
    _vacuumMode = false;
    updateRequestedTarget(_minTarget);
}

bool PressureRegulator::commitVacuumTarget(int32_t target, bool vacuum, bool restart) {
    // Fault reporting can cancel work and wake other tasks. Keep that and
    // task wakeups outside the bounded publication section.
    if (restart && !canStart(false)) return false;
    auto* sensor = PressureSensor::instance();
    auto* printer = Printer::instance();
    // Wait only for a conversion already being acquired. Recheck everything
    // under the same lock as the final publish. Never retry the command.
    const uint32_t start = HAL_GetTick();
    taskENTER_CRITICAL();
    while (!vacuum && sensor && sensor->refuelExit().monitored() &&
           sensor->refuelExit().busy && exitPermittedLocked(*sensor) &&
           HAL_GetTick() - start < PressureControlSample::MaxPulseAgeMs) {
      taskEXIT_CRITICAL();
      vTaskDelay(1);
      taskENTER_CRITICAL();
    }
    const bool allowed = !Orchestrator::vacuumInhibited() && printer && !printer->timerFaulted() && sensor &&
        !sensor->isSafetyFaultLatched(_sensorPort) &&
        (restart ? !_active : (_active && _vacuumMode)) &&
        (vacuum || (exitPermittedLocked(*sensor) &&
            (sensor->refuelExit().phase == RefuelExitGuard::Phase::Ordinary
                 ? !_vent.open && !isValveOpen()
                 : sensor->refuelExit().readyToPublish(sensor->getControlSample(1), HAL_GetTick()) &&
                   exitEndpoint())));
    if (allowed) {
      if (!vacuum) sensor->refuelExit().phase = RefuelExitGuard::Phase::Off;
      _vacuumMode = vacuum;
      updateRequestedTarget(target);
      if (restart) {
        _active = true;
        prepareStart(false);
        printer->permitDispenseLocked();
      }
      Orchestrator::retireVacuumCommandLocked();
#if LC_PRESSURE_QUALIFICATION == 1
      if (!vacuum) PressureProbe::exitPublish(sensor->refuelExit().serial, _target,
                                              Orchestrator::getLastCmdNum(), Orchestrator::getLastRetiredCmdNum());
#endif
    }
    taskEXIT_CRITICAL();
    if (allowed && restart) {
      wakeAfterStart();
      printer->notifyDispenseTask();
    }
    return allowed;
}

bool PressureRegulator::setVacuumTargetSafe(int32_t requested) {
    if (!_vacuumMode || Orchestrator::vacuumInterrupted()) {
      Logger::instance()->log("[PReg] Vacuum target ignored: mode inactive\r\n");
      return false;
    }
    if (requested < _vacuumMinTarget) requested = _vacuumMinTarget;
    if (requested > _minTarget) requested = _minTarget;
    return commitVacuumTarget(requested, true, false);
}

bool PressureRegulator::exitSampleEligible(uint16_t raw) const {
    return _active && _vacuumMode && _target == _minTarget && !_vent.open &&
        !_homing && !_resetting && !_motionHoldActive &&
        PressureRegulatorMath::pressureReadyForRequestedTarget(
            raw, _minTarget, _printTol < 8u ? _printTol : 8u, isTargetRamping());
}

bool PressureRegulator::exitPermittedLocked(PressureSensor& sensor, bool armed) const {
    const auto& exit = sensor.refuelExit();
    auto* printer = Printer::instance();
    return Orchestrator::ownsExitLocked(exit.session, exit.sequence, exit.factory, armed) &&
        printer && !printer->timerFaulted() && !sensor.isSafetyFaultLatched(1) &&
        !_homing && !_motionHoldActive &&
        (!exit.monitored() || exit.healthy(sensor.getControlSample(1), HAL_GetTick()));
}

// Both the enable pin and the timer need permission. Direction setup and
// profile calculations between those decisions must remain interruptible.
Stepper::DirectMoveStartStatus PressureRegulator::startControlMove(bool dir, uint32_t hz, bool approach) {
    if (approach) {
      taskENTER_CRITICAL();
      const bool permitted = !vacuumArmInhibitedLocked();
      if (permitted) _stepper->enableMotor();
      taskEXIT_CRITICAL();
      if (!permitted) return Stepper::DirectMoveStartStatus::VacuumCanceled;
    } else {
      _stepper->enableMotor();
    }
    return _stepper->move(dir, MAX_STEPS, hz, /*accel*/1, approach);
}

// Called at the timer arm, after direction setup. ENTER has no EXIT owner.
bool PressureRegulator::vacuumArmInhibitedLocked() {
    if (Orchestrator::vacuumInhibited()) return true;
    auto* sensor = PressureSensor::instance();
    if (!sensor) return true;
    const auto& exit = sensor->refuelExit();
    if (!exit.monitored()) return false;
    const auto& r = regR();
    if (!r.exitPermittedLocked(*sensor)) return true;
    if (exit.approaching())
      return !r._active || !r._vacuumMode || r._target != r._minTarget ||
             r._resetting || r._vent.open || r.isValveOpen() ||
             exit.expired(HAL_GetTick());
    return exit.phase != RefuelExitGuard::Phase::Reset || !exit.firstNormal() ||
           !r._resetting || r._active || r._vacuumMode || !r._vent.open || !r.isValveOpen();
}

bool PressureRegulator::waitForAmbient(PressureSensor& sensor, CrashTaskId caller) {
    auto& exit = sensor.refuelExit();
    for (;;) {
      taskENTER_CRITICAL();
      const auto sample = sensor.getControlSample(1);
      const uint32_t now = HAL_GetTick();
      // A bad conversion bars all further starts on this EXIT. While the
      // outage persists let the live regulator report its original M4 fault.
      const bool supervise = !sample.freshAt(now) && !exit.factory &&
          Orchestrator::ownsExitLocked(exit.session, exit.sequence, false) &&
          !sensor.isSafetyFaultLatched(1) && Printer::instance() && !Printer::instance()->timerFaulted();
      const bool keep = (supervise || (_target == _minTarget && exitPermittedLocked(sensor))) &&
          _active && _vacuumMode && !_homing && !_motionHoldActive && !_resetting && !_vent.open && !isValveOpen() &&
          !exit.expired(now);
      const bool ready = keep && !supervise && _pressureOk && !_response.settling && !_response.sensorBlocked() &&
          _pulseReadiness.tick == sample.tickMs && exitSampleEligible(sample.raw) &&
          exit.handoff(sample, now);
      if (ready) {
        // The R acquisition reservation shares this lock. No transfer can
        // straddle the validation change. Task suspension and driver stop follow.
#if LC_PRESSURE_QUALIFICATION == 1
        PressureProbe::exitSwitch(exit.serial, now);
#endif
        _active = false;
        _vacuumMode = false;
      }
      taskEXIT_CRITICAL();
      if (ready || !keep) return ready;
      if (caller != CRASH_TASK_NONE) Watchdog_CheckIn(caller);
      Orchestrator::serviceExitAcks();
      vTaskDelay(1);
    }
}

bool PressureRegulator::exitVacuumMode(int32_t restoreTargetRaw,
                                       CrashTaskId callerWatchdogTaskId,
                                       bool factoryCleanup) {
    auto* sensor = PressureSensor::instance();
    auto* owner = Orchestrator::instance();
    if (!sensor || !owner || _sensorPort != 1u) return false;
    auto& exit = sensor->refuelExit();
    taskENTER_CRITICAL();
    const bool wasVacuumMode = _vacuumMode;
    const auto sample = sensor->getControlSample(1);
    const uint32_t entered = HAL_GetTick();
    exit.begin(wasVacuumMode, factoryCleanup, owner->dispenseSession(),
               Orchestrator::getCurrentCmdNum(), sample, entered);
#if LC_PRESSURE_QUALIFICATION == 1
    if (wasVacuumMode && !factoryCleanup)
      PressureProbe::exitBegin(entered, exit.session, exit.sequence, exit.serial, _target, restoreTargetRaw, sample);
#endif
    const bool available = wasVacuumMode && _active && _taskHandle && _stepper &&
        !_resetting && !_vent.open && !isValveOpen();
    const bool eligible = available && exitPermittedLocked(*sensor) &&
        (_stepping || _stepper->regulatorDriveIdle()) && !_response.sensorBlocked() &&
        (!factoryCleanup || exitSampleEligible(sample.raw));
    // Capture the acquisition boundary and publish the internal target as one
    // decision. setVacuumTargetSafe would retire the enclosing EXIT here.
    if (eligible && !factoryCleanup && _target != _minTarget) updateRequestedTarget(_minTarget);
    taskEXIT_CRITICAL();
    const bool superviseOnly = available && !factoryCleanup && !sample.freshAt(entered);
    const bool ready = wasVacuumMode
        ? (eligible || superviseOnly) && waitForAmbient(*sensor, callerWatchdogTaskId)
        : !factoryCleanup;
    pause();
    _vacuumMode = false;
    updateRequestedTarget(_minTarget);

    if (restoreTargetRaw < _minTarget) restoreTargetRaw = _minTarget;
    if (restoreTargetRaw > _maxTarget) restoreTargetRaw = _maxTarget;

    bool ok = ready && !Orchestrator::vacuumInhibited();
    if (ok && wasVacuumMode) {
      // Before opening the vent, require the next conversion to pass the
      // ordinary rails and slew check. No sample history is discarded.
      taskENTER_CRITICAL();
      while (!exit.firstNormal() && exitPermittedLocked(*sensor)) {
        taskEXIT_CRITICAL();
        vTaskDelay(1);
        taskENTER_CRITICAL();
      }
      ok = exit.firstNormal() && exitPermittedLocked(*sensor);
      taskEXIT_CRITICAL();
      if (ok) ok = resetSyringe(callerWatchdogTaskId, true);
    } else if (ok) {
      closeValve();
    }
    if (ok) ok = commitVacuumTarget(restoreTargetRaw, false, true);
    taskENTER_CRITICAL();
    exit.phase = RefuelExitGuard::Phase::Off;
    taskEXIT_CRITICAL();
    if (!ok) return false;
    Logger::instance()->log("[PReg] Vacuum mode exited restore=%ld\r\n",
                            (long)restoreTargetRaw);
    return true;
}

HomeInterruptionPolicy::Outcome PressureRegulator::homeWithValveFast(
    HomeInterruptionPolicy::Origin origin,
    HomeInterruptionPolicy::CancellationToken* cancelToken,
    bool restoreDispenseOnSuccess){
	return homeWithValve(
	    kHomeFastHzDefault,
	    kHomeSlowHzDefault,
	    kHomeBackoffDefault,
	    origin,
	    cancelToken,
	    restoreDispenseOnSuccess);
}

void PressureRegulator::requestSafetyHome() {
  if (_taskHandle == nullptr) {
    Logger::instance()->fault("[PReg] Safety home requested with no task handle\r\n");
    return;
  }
  xTaskNotify(_taskHandle, NOTIF_SAFETY_HOME, eSetBits);
}


bool PressureRegulator::pressurePathAvailable() const {
  const auto* sensor = PressureSensor::instance();
  return sensor && !sensor->isSafetyFaultLatched(_sensorPort) && !_homing && !_resetting &&
         !_motionHoldActive && !_vent.open && !isValveOpen() && !_response.sensorBlocked() &&
         (_active ? !_response.settling :
             _response.afterBoundary(sensor->getControlSample(_sensorPort), HAL_GetTick()));
}

bool PressureRegulator::continuePressureWait(PressureResponse::ReadyWait& wait) {
  taskENTER_CRITICAL();
  const uint32_t now = HAL_GetTick();
  const auto failure = wait.check(now, _homing || _resetting || _motionHoldActive ||
      Orchestrator::isTransportPaused(), _active && !_startup.waiting, _vent.open);
  PressureResponse::Evidence evidence;
  if (failure != PressureResponse::Failure::None) {
    const auto* sensor = PressureSensor::instance();
    evidence.capture(failure, _sensorPort, sensor ? sensor->getControlSample(_sensorPort) :
        PressureControlSample{}, now, _vent, now - wait.since, _response.travel);
  }
  taskEXIT_CRITICAL();
  if (failure == PressureResponse::Failure::None) return true;
  pressureFailed(evidence);
  return false;
}

bool PressureRegulator::isPressureOk(PressureAdmission* observation) const {
  if (Orchestrator::regulatorBlocked()) {
#if LC_PRESSURE_QUALIFICATION == 1
    PressureProbe::denied(_sensorPort, PressurePerformance::Safety);
#endif
    return false;
  }
  const auto* sensor = PressureSensor::instance();
  if (sensor == nullptr) {
#if LC_PRESSURE_QUALIFICATION == 1
    PressureProbe::denied(_sensorPort, PressurePerformance::Invalid);
#endif
    if (observation) observation->now = HAL_GetTick();
    return false;
  }
  taskENTER_CRITICAL();
  const auto sample = sensor->getControlSample(_sensorPort);
  const uint32_t now = HAL_GetTick();
  const bool ready = _active && pressurePathAvailable() && _pressureOk &&
      _pulseReadiness.qualifiedFor(sample, now, _readyCfg.consecutiveSamples) &&
      PressureRegulatorMath::pressureReadyForRequestedTarget(sample.raw, _target, _printTol, isTargetRamping());
#if LC_PRESSURE_QUALIFICATION == 1
  if (!ready) PressureProbe::denied(_sensorPort, PressurePerformance::reason(
      sample.valid, sample.freshAt(now), sensor->isSafetyFaultLatched(_sensorPort),
      !_active || _homing || _resetting || _motionHoldActive, _vent.open || isValveOpen(),
      _response.sensorBlocked() || _response.settling));
#endif
  if (observation) {
    observation->now = now;
    observation->sampleTick = sample.tickMs;
    observation->valid = sample.valid;
    observation->fresh = sample.freshAt(now);
    observation->independentlyReady = _pressureOk && _pulseReadiness.continuity == sample.continuity &&
        _pulseReadiness.count != 0 && _pulseReadiness.count >= _readyCfg.consecutiveSamples &&
        PressureRegulatorMath::pressureReadyForRequestedTarget(sample.raw, _target, _printTol, isTargetRamping());
  }
  taskEXIT_CRITICAL();
  return ready;
}

void PressureRegulator::controlLoop() {
  const TickType_t period = pdMS_TO_TICKS(5);  // 200 Hz tick
  _synchronizeWatchdogParticipation();
  Logger::instance()->log("CONTROL LOOP\r\n");
  for (;;) {
#if LC_PRESSURE_QUALIFICATION == 1
    PressureProbe::loop(_sensorPort);
#endif
    _checkInWatchdogIfEligible();

    if (Orchestrator::regulatorBlocked()) {
      if (_stepping) { _stepper->stop(); _stepping = false; }
      vTaskDelay(period);
      continue;
    }

    if (_motionHoldActive) {
      if (_stepping && _stepper != nullptr) {
        _stepper->stop();
        _stepping = false;
      }
      vTaskDelay(period);
      continue;
    }

	  // ---- Quiet window handling ----
	  if (_quiet.active()) {
        if (PressureSensor::instance() != nullptr) {
          const auto quietSample = PressureSensor::instance()->getControlSample(_sensorPort);
          const int32_t quietTarget = controlTargetRaw();
          const int32_t quietError = static_cast<int32_t>(quietSample.raw) - quietTarget;
          recordTraceSample(quietSample, quietTarget, quietError, 0, 0, 0, _lastDir);
        }
        taskENTER_CRITICAL();
        _quiet.poll(xTaskGetTickCount());
        taskEXIT_CRITICAL();
	    vTaskDelay(period);
	    continue;
	  }

	// Handle asynchronous requests (inner limit → home)
	uint32_t notif = 0;
	(void)xTaskNotifyWait(0, 0xFFFFFFFFu, &notif, 0);
#if LC_STAGED_LIMIT
    auto& limit = limitTrial();
    if (limit.active() && _sensorPort == limit.Port) {
      if (notif & NOTIF_SAFETY_HOME) {
        taskENTER_CRITICAL();
        const auto sample = PressureSensor::instance()->getControlSample(_sensorPort);
        limit.pressureStop.capture(PressureResponse::Failure::Safety, _sensorPort,
                                   sample, HAL_GetTick(), _vent);
        limit.fail(PressureLimitTrial::Pressure);
        taskEXIT_CRITICAL();
      }
      // A timer already admitted must finish before venting. Keep the
      // debounced notification pending until the printer acknowledges it.
      if (limit.draining() && (notif & NOTIF_INNER_LIMIT))
        xTaskNotify(_taskHandle, NOTIF_INNER_LIMIT, eSetBits);
      if (limit.fault || limit.draining() || limit.phase == PressureLimitTrial::Finished ||
          (limit.phase == PressureLimitTrial::Train && limit.raw && !(notif & NOTIF_INNER_LIMIT))) {
        if (_stepping) { _stepper->stop(); _stepping = false; }
        vTaskDelay(period);
        continue;
      }
    }
#endif
	if (notif & NOTIF_INNER_LIMIT) {
	  _recordTelemetryEvent(REG_TEL_EVENT_INNER_LIMIT);
//	  Logger::instance()->log("[PReg] Inner limit tripped → homing now\r\n");
//	  homeWithValve(kHomeFastHzDefault, kHomeSlowHzDefault, kHomeBackoffDefault);
	  const auto outcome = homeWithValveFast(HomeInterruptionPolicy::Origin::InnerLimit);
	  if (outcome == HomeInterruptionPolicy::Outcome::Failed) {
	    Orchestrator::notifyAutonomousHomeFailure();
	    continue;
	  }
	  // After homing, continue loop; we will re-enter _active flow as usual.
#if LC_STAGED_LIMIT
      if (limit.active()) { vTaskDelay(period); continue; }
#endif
	}
	if (notif & NOTIF_SAFETY_HOME) {
	  Logger::instance()->log("[PReg] Safety home requested\r\n");
	  _recordTelemetryEvent(REG_TEL_EVENT_SAFETY_HOME);
      PressureResponse::Evidence evidence;
      evidence.capture(PressureResponse::Failure::Safety, _sensorPort,
                       PressureSensor::instance()->getControlSample(_sensorPort), HAL_GetTick(), _vent);
	  const auto outcome = homeWithValveFast(HomeInterruptionPolicy::Origin::Safety);
	  if (outcome == HomeInterruptionPolicy::Outcome::Failed) {
	    Orchestrator::notifyAutonomousHomeFailure();
	  }
      pressureFailed(evidence);
      continue;
	}

    if (!_active) {
      if (_stepping) { _stepper->stop(); _stepping = false; }
      vTaskDelay(period);
      continue;
    }
    if (_homing || _resetting) { vTaskDelay(period); continue; }
    if (Orchestrator::regulatorBlocked()) { vTaskDelay(period); continue; }
    if (_vent.open) {
      // An explicitly vented regulator must never drive against the open vent.
      if (_stepping) { _stepper->stop(); _stepping = false; }
      vTaskDelay(period);
      continue;
    }

#if LC_REDUCED_HOME
    taskENTER_CRITICAL();
#endif
    const int32_t pos = _stepper->getPosition();
    bool atLimit = (uint32_t)llabs((long long)pos) >= _stepLimit;
#if LC_STAGED_LIMIT
    if (atLimit && limit.active() && _sensorPort == limit.Port)
      limit.blockEdge(true, pos, _isInnerLimitAsserted(), HAL_GetTick());
#endif
#if LC_REDUCED_HOME
    auto& trial = reducedHome();
    if (trial.active() && reducedInterlocks(_sensorPort, false)) {
      const auto v = reducedObservation(_sensorPort);
      if (trial.guard(v) && !atLimit && trial.take(_sensorPort, v.position, v.tick)) {
        // A pre-existing switch assertion cannot qualify as an early step trip.
        if (!_innerPort || !_innerPin) trial.stopFor("wiring", v);
        else if (_isInnerLimitAsserted()) trial.stopFor("inner", v);
        else if (_stepper->isLimitAssertedForDiagnostics()) trial.stopFor("switch", v);
        else if (isValveOpen()) trial.stopFor("vent", v);
        else atLimit = true;
      }
    }
    const bool stopTrial = trial.failed();
    taskEXIT_CRITICAL();
    if (stopTrial && !atLimit) {
      if (_stepping) { _stepper->stop(); _stepping = false; }
      vTaskDelay(period);
      continue;
    }
#endif
    if (atLimit) {
//      Logger::instance()->log("[PReg] Position exceeded, auto-reset syringe\r\n");
      _recordTelemetryEvent(REG_TEL_EVENT_STEP_LIMIT);
      const auto outcome = homeWithValveFast(HomeInterruptionPolicy::Origin::StepLimit);
      if (outcome == HomeInterruptionPolicy::Outcome::Failed) {
        Orchestrator::notifyAutonomousHomeFailure();
      }
      vTaskDelay(period);
      continue;
    }

    // A dispense quiet period or pause can stop the drive between iterations.
    // Sample ownership and the timer together to avoid treating that as a stall.
    taskENTER_CRITICAL();
    const bool monitoring = _stepping && _active && !_quiet.active() && !_motionHoldActive &&
                            !_homing && !_resetting;
    const auto reason = monitoring
        ? _stepper->checkRegulatorProgress(_driveProgress, _lastRateHz, false)
        : RegulatorMotion::Reason::None;
    taskEXIT_CRITICAL();
    if (reason != RegulatorMotion::Reason::None) {
      motionFailed(RegulatorMotion::Phase::Regulation, reason);
      vTaskDelay(period);
      continue;
    }
    // 1) sample pressure from the latest validated control sample
    PressureSensor* sensor = PressureSensor::instance();
    if (sensor == nullptr) {
      PressureResponse::Evidence evidence;
      evidence.capture(PressureResponse::Failure::Unavailable, _sensorPort, {}, HAL_GetTick(), _vent);
      pressureFailed(evidence);
      vTaskDelay(period);
      continue;
    }
    // sanity bounds on target
    const int32_t minTarget = activeMinTarget();
    if (_target < minTarget || _target > _maxTarget) {
      Logger::instance()->log("[PReg] target out of range: %ld\r\n", (long)_target);
      // bring target back gently toward measured within rails
      int32_t clampedTarget = _target;
      if (clampedTarget < minTarget) clampedTarget = minTarget;
      if (clampedTarget > _maxTarget) clampedTarget = _maxTarget;
      updateRequestedTarget(clampedTarget);
      vTaskDelay(period);
      continue;
    }

    const int32_t controlTarget = advanceControlTarget(HAL_GetTick());
    taskENTER_CRITICAL();
    LC_PROBE_START();
    const auto controlSample = sensor->getControlSample(_sensorPort);
#if LC_PRESSURE_QUALIFICATION
    if (_sensorPort < 2 && pressureSetup(_sensorPort).active)
      pressureSetup(_sensorPort).observe(HAL_GetTick(), _stepper->getPosition(), controlSample);
#endif
    const int32_t pressure = controlSample.raw;
    const bool targetRamping = isTargetRamping();
    const bool inReadyBand = PressureRegulatorMath::pressureReadyForRequestedTarget(
        pressure,
        _target,
        _printTol,
        targetRamping);
    const uint32_t now = HAL_GetTick();
    const bool safety = sensor->isSafetyFaultLatched(_sensorPort);
    const uint8_t required = _response.settling && _readyCfg.consecutiveSamples < 2u
        ? 2u : _readyCfg.consecutiveSamples;
    const bool waiting = _startup.waiting;
    const bool qualified = _pulseReadiness.update(controlSample, now,
        !waiting && !safety && inReadyBand && _response.afterBoundary(controlSample, now), required);
    auto vent = _vent;
    vent.open = vent.open || isValveOpen();
    const auto failure = _response.observe(_sensorPort, controlSample, vent, now, pos,
        _target, controlTarget, _stepping ? (_lastDir ? 1 : -1) : 0, qualified, waiting);
    const bool approach = _sensorPort == 1u && sensor->refuelExit().approaching();
    const bool inhibit = waiting || safety || _response.sensorBlocked() || !_response.afterBoundary(controlSample, now) ||
                         (approach && vacuumArmInhibitedLocked());
    _pressureOk = qualified && !inhibit && failure == PressureResponse::Failure::None;
    if (inhibit || failure != PressureResponse::Failure::None) {
      const auto evidence = _response.first;
      LC_PROBE_END(Response);
      taskEXIT_CRITICAL();
      if (_stepping) { _stepper->stop(); _stepping = false; }
      // A pending overpressure notification owns the existing safety home.
      if (!safety && failure != PressureResponse::Failure::None) pressureFailed(evidence);
      vTaskDelay(period);
      continue;
    }
#if LC_STAGED_LIMIT
    if (_sensorPort == limit.Port && _pressureOk && controlSample.freshAt(HAL_GetTick())) {
      const auto tick = HAL_GetTick();
      limit.ready(tick, tick - controlSample.tickMs, controlSample.raw);
    }
#endif
#if LC_REDUCED_HOME
    reducedHome().observeReady(_sensorPort, _pressureOk, HAL_GetTick(), controlSample);
#endif
    LC_PROBE_END(Response);
    taskEXIT_CRITICAL();
    const int32_t error = pressure - controlTarget;
    if (_pressureOk != _traceLastPressureOk) {
      recordTraceEvent(_pressureOk ? PressureTraceEventType::ReadyEnter : PressureTraceEventType::ReadyExit,
                       static_cast<uint16_t>((pressure > 0xFFFFL) ? 0xFFFFu : pressure));
      _traceLastPressureOk = _pressureOk;
    }
    if (_pressureOk && _doneBit != 0) {
      xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    }
    updateTargetTransitionMonitor(pos, targetRamping, _pressureOk);

    // 2) Integer PID with runtime gains
    if (!_quiet.active() && _KIc != 0) {
      _integral += (int64_t)error;
      if (_integral >  I_CAP) _integral =  I_CAP;
      if (_integral < -I_CAP) _integral = -I_CAP;
    }
    int32_t dErr = error - _lastError;
    _lastError   = error;

    int64_t uS = (int64_t)_KPc * (int64_t)error
               + (int64_t)_KIc * (int64_t)_integral
               + (int64_t)_KDc * (int64_t)dErr;

//    // 2) Integer PID (scaled)
//    _integral += (int64_t)error;                 // Ki already contains dt
//    // anti-windup (keep integral within a sane band)
//    const int64_t I_CAP = 20000;                 // tune as needed
//    if (_integral >  I_CAP) _integral =  I_CAP;
//    if (_integral < -I_CAP) _integral = -I_CAP;
//
//    int32_t dErr = error - _lastError;
//    _lastError   = error;
//
//    int64_t uS =
//        (int64_t)KP_S * (int64_t)error
//      + (int64_t)KI_S * (int64_t)_integral
//      + (int64_t)KD_S * (int64_t)dErr;

    const uint32_t pidRequestedHz = (uint32_t)( llabs(uS) / GAIN );
    if (_recoveryActive) {
      _recoveryCurrentBoostHz = computeRecoveryBoostHz();
      bool extendRecovery = PressureRegulatorMath::shouldExtendRecovery(
          error,
          static_cast<int32_t>(_readyCfg.readyTolRaw),
          _recoveryTicksExtended,
          _recoveryCfg.maxExtendTicks,
          _recoveryCfg.allowExtendWhileUndershoot,
          _recoveryCfg.recoveryExitErrorRaw);
      if (_recoveryTicksRemaining > 0u) {
        _recoveryTicksRemaining--;
      }
      if ((_recoveryTicksRemaining == 0u) && extendRecovery) {
        _recoveryTicksRemaining = 1u;
        _recoveryTicksExtended++;
      } else if (_recoveryTicksRemaining == 0u) {
        _recoveryActive = false;
        _recoveryCurrentBoostHz = 0u;
        recordTraceEvent(PressureTraceEventType::RecoveryEnd);
      }
    } else {
      _recoveryCurrentBoostHz = 0u;
    }
    uint32_t requestedHz = PressureRegulatorMath::computeRecoveryRequestedHz(
        PressureRegulatorMath::RecoveryState{
            pidRequestedHz,
            _recoveryCurrentBoostHz,
            _recoveryActive,
            error,
            static_cast<int32_t>(_readyCfg.readyTolRaw),
            _recoveryCfg.boostOnlyWhenUndershoot,
            _maxHz,
            _minHz,
            _recoveryCfg.recoveryFloorHz});
    if (requestedHz == 0u) requestedHz = (_minHz ? _minHz : 1u);

    requestedHz = PressureRegulatorMath::capRequestedHzForTargetRamp(
        requestedHz,
        targetRamping,
        kSetpointSlewSpeedCapHz);

    // Asymmetric slew limiting: faster up, slower down to reduce overshoot risk.
    if (_stepping) {
      if (_recoveryBypassRemaining > 0u) {
        _recoveryBypassRemaining--;
      } else {
        requestedHz = PressureRegulatorMath::applyAsymmetricSlew(
            requestedHz,
            _lastRateHz,
            PressureRegulatorMath::SlewConfig{
                _slewCfg.maxHzDeltaUpPerLoop,
                _slewCfg.maxHzDeltaDownPerLoop});
      }
    }

    bool dir = (error < 0);
    // Decide what direction we SHOULD move now
    bool desiredDir = (error < 0);  // same logic you use later

    // If we are currently stepping in the wrong direction (i.e., making error worse),
    // stop immediately and let the next iteration start a fresh move with the right sign.
    if (_stepping) {
      bool movingWrongWay =
          ( desiredDir && (_lastDir == false) ) ||   // need to push up, but lastDir was "down"
          (!desiredDir && (_lastDir == true) );      // need to pull down, but lastDir was "up"

      if (movingWrongWay) {
        _stepper->stop();
        _stepping    = false;
        _integral    = 0;     // harmless with KI=0 during print; also helps if KI>0 in track
        _lastRateHz  = 0;     // so we don’t rate-limit from an old high speed
      }
    }

    // Do not start a timer solely to stop it inside the deadband.
    if (!_active || _homing || _resetting || _motionHoldActive || _quiet.active() ||
        _vent.open || Orchestrator::regulatorBlocked()) {
      vTaskDelay(period);
      continue;
    }
    if (llabs((long long)error) <= _tol) {
      if (_stepping) _stepper->stop();
      _stepping = false;
      _integral = 0;
    } else if (!_stepping) {
      const auto started = startControlMove(dir, requestedHz, approach);
      if (started == Stepper::DirectMoveStartStatus::VacuumCanceled) {
        vTaskDelay(period);
        continue;
      }
      if (started != Stepper::DirectMoveStartStatus::Started) {
        motionFailed(RegulatorMotion::Phase::Regulation,
            started == Stepper::DirectMoveStartStatus::LimitBlocked
                ? RegulatorMotion::Reason::UnexpectedLimit : RegulatorMotion::Reason::StartRejected);
        vTaskDelay(period);
        continue;
      }
      _driveProgress.begin(HAL_GetTick());
      _stepping  = true;
      _lastRateHz= requestedHz;
      _lastDir   = dir;
    } else {
      if (requestedHz != _lastRateHz) {
        _stepper->setSpeedHz(requestedHz);
        _lastRateHz = requestedHz;
      }
      if (dir != _lastDir) {
        HAL_GPIO_WritePin(_stepper->dirPort(), _stepper->dirPin(),
                          dir ? GPIO_PIN_SET : GPIO_PIN_RESET);
        _lastDir = dir;
      }
    }

    recordTraceSample(controlSample, controlTarget, error, dErr, requestedHz, _lastRateHz, dir);

    vTaskDelay(period);
  }
}

uint32_t PressureRegulator::computeRecoveryBoostHz() const {
  return PressureRegulatorMath::decayRecoveryBoostHz(
      _recoveryInitialBoostHz,
      _recoveryTicksRemaining,
      _recoveryTicksInitial,
      _recoveryCfg.linearDecay);
}

void PressureRegulator::recordTraceSample(const PressureSensor::ControlSample& sample,
                                          int32_t controlTargetRaw,
                                          int32_t error,
                                          int32_t dErr,
                                          uint32_t requestedHz,
                                          uint32_t appliedHz,
                                          bool dir) {
  auto& recorder = PressureTraceRecorder::instance();
  if (!recorder.isCapturing()) {
    return;
  }
  PressureTraceSample trace{};
  const uint32_t now = HAL_GetTick();
  const uint32_t dt = now - recorder.startTickMs();
  trace.dtMs = static_cast<uint16_t>((dt > 0xFFFFu) ? 0xFFFFu : dt);
  trace.rawPressure = sample.raw;
  trace.controlPressure = sample.raw;
  trace.avgPressure = sample.avg;
  trace.target = static_cast<uint16_t>((controlTargetRaw < 0) ? 0 : controlTargetRaw);
  trace.error = static_cast<int16_t>(error);
  trace.dError = static_cast<int16_t>(dErr);
  trace.requestedHz = static_cast<uint16_t>((requestedHz > 0xFFFFu) ? 0xFFFFu : requestedHz);
  trace.appliedHz = static_cast<uint16_t>((appliedHz > 0xFFFFu) ? 0xFFFFu : appliedHz);
  if (_pressureOk) trace.flags |= 0x01u;
  if (_stepping) trace.flags |= 0x02u;
  if (dir) trace.flags |= 0x04u;
  if (_quiet.active()) trace.flags |= 0x08u;
  if (_recoveryActive) trace.flags |= 0x10u;
  if (sample.lastReadRejected) trace.flags |= 0x20u;
  trace.ffBoostHzDiv16 = static_cast<uint8_t>((_recoveryCurrentBoostHz / 16u) > 0xFFu ? 0xFFu : (_recoveryCurrentBoostHz / 16u));
  recorder.recordSample(traceChannel(), trace);
}

void PressureRegulator::recordTraceEvent(PressureTraceEventType type, uint16_t value0, uint16_t value1) {
  auto& recorder = PressureTraceRecorder::instance();
  if (!recorder.isCapturing()) {
    return;
  }
  PressureTraceEvent event{};
  const uint32_t now = HAL_GetTick();
  const uint32_t dt = now - recorder.startTickMs();
  event.dtMs = static_cast<uint16_t>((dt > 0xFFFFu) ? 0xFFFFu : dt);
  event.type = static_cast<uint8_t>(type);
  event.value0 = value0;
  event.value1 = value1;
  recorder.recordEvent(traceChannel(), event);
}

void PressureRegulator::attachInnerLimitSwitch(GPIO_TypeDef* port,
                                               uint16_t      pin,
                                               TickType_t    debounceMs,
                                               bool          activeHigh)
{
  _innerPort       = port;
  _innerPin        = pin;
  _innerActiveHigh = activeHigh;

  // 1) Ensure clocks are on for this GPIO port and SYSCFG
  auto enable_gpio_clock = [](GPIO_TypeDef* p){
    if (p==GPIOA) __HAL_RCC_GPIOA_CLK_ENABLE();
    else if (p==GPIOB) __HAL_RCC_GPIOB_CLK_ENABLE();
    else if (p==GPIOC) __HAL_RCC_GPIOC_CLK_ENABLE();
    else if (p==GPIOD) __HAL_RCC_GPIOD_CLK_ENABLE();
    else if (p==GPIOE) __HAL_RCC_GPIOE_CLK_ENABLE();
    else if (p==GPIOF) __HAL_RCC_GPIOF_CLK_ENABLE();
    else if (p==GPIOG) __HAL_RCC_GPIOG_CLK_ENABLE();
    else if (p==GPIOH) __HAL_RCC_GPIOH_CLK_ENABLE();
  };
  enable_gpio_clock(port);
  __HAL_RCC_SYSCFG_CLK_ENABLE();

  // 2) Configure GPIO as EXTI with correct pull & edge
  GPIO_InitTypeDef gi{};
  gi.Pin   = pin;
  gi.Mode  = activeHigh ? GPIO_MODE_IT_RISING : GPIO_MODE_IT_FALLING;
  gi.Pull  = activeHigh ? GPIO_PULLDOWN       : GPIO_PULLUP;
  gi.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(port, &gi);

  // 3) Route to EXTI line via SYSCFG
  const int line  = pr_pin_number_from_mask(pin);   // 0..15
  const int reg   = line / 4;
  const int shift = (line % 4) * 4;
  uint32_t val    = SYSCFG->EXTICR[reg];
  val &= ~(0xFu << shift);
  val |= (uint32_t)pr_port_code(port) << shift;
  SYSCFG->EXTICR[reg] = val;

  // 4) Compute and enable the IRQ group
  _innerLine = (uint8_t)line;
  if      (line <= 4) _innerIRQn = (IRQn_Type)(EXTI0_IRQn + line);
  else if (line <= 9) _innerIRQn = EXTI9_5_IRQn;
  else                _innerIRQn = EXTI15_10_IRQn;

  HAL_NVIC_SetPriority(_innerIRQn, 6, 0);

  // Clear any latent pending bits before we enable the IRQ
  __HAL_GPIO_EXTI_CLEAR_FLAG(pin);

  // 5) Software one-shot debounce timer
  _innerDebounceTmr = xTimerCreate(
    "RegInnerDbnc", debounceMs, pdFALSE, this,
    PressureRegulator::_innerDebounceTimerCb
  );
  if (_innerDebounceTmr == nullptr) {
    Logger::instance()->fault(FaultLine("[PReg] debounce timer create failed port=")
        .number(_sensorPort).append("\r\n"));
  }
  HAL_NVIC_EnableIRQ(_innerIRQn);

}

void PressureRegulator::_onRawInnerLimitInterruptFromIsr()
{
#if LC_STAGED_LIMIT
  // During inhibited service no contact may schedule a future home.
  auto& trial = limitTrial();
  if (trial.active()) {
    trial.edge(_sensorPort, _stepper->getPosition(), HAL_GetTick());
    if (trial.fault || trial.phase != PressureLimitTrial::Train) return;
  } else if (!_active) {
    __HAL_GPIO_EXTI_CLEAR_FLAG(_innerPin);
    return;
  }
#endif
  // If RTOS isn't running yet, just clear and bail. We'll catch it later.
  if (!rtos_running()) {
    __HAL_GPIO_EXTI_CLEAR_FLAG(_innerPin);
    return;
  }

  BaseType_t woken = pdFALSE;
  _maskInnerExtiLineFromIsr();
  __HAL_GPIO_EXTI_CLEAR_FLAG(_innerPin);

  BaseType_t timerRc = pdFAIL;
  if (_innerDebounceTmr != nullptr) {
    timerRc = xTimerStartFromISR(_innerDebounceTmr, &woken);
  }

  const auto armAction = ExtiDebounce::decideArmAction(
      true,
      _innerDebounceTmr != nullptr,
      timerRc == pdPASS);
  if (armAction == ExtiDebounce::ArmAction::Armed) {
    portYIELD_FROM_ISR(woken);
    return;
  }

#if LC_STAGED_LIMIT
  limitTrial().fail(PressureLimitTrial::Switch); // timer could not be armed
#endif
  const bool pressed = _isInnerLimitAsserted();
  __HAL_GPIO_EXTI_CLEAR_FLAG(_innerPin);
  _unmaskInnerExtiLineFromIsr();
  if (pressed) {
    _notifyInnerLimitFromIsr(&woken);
  }
  portYIELD_FROM_ISR(woken);
}

void PressureRegulator::handleInnerLimitFromIsr(uint16_t pin)
{
  for (int i = 0; i < _regCount; ++i) {
    auto *r = _registry[i];
    if (r && r->_innerPin == pin) {
      r->_onRawInnerLimitInterruptFromIsr();
      break;
    }
  }
}

void PressureRegulator::_maskInnerExtiLineFromIsr()
{
  const uint32_t mask = ExtiDebounce::lineMask(_innerLine);
  if (mask != 0u) {
    EXTI->IMR &= ~mask;
  }
}

void PressureRegulator::_unmaskInnerExtiLineFromIsr()
{
  const uint32_t mask = ExtiDebounce::lineMask(_innerLine);
  if (mask != 0u) {
    EXTI->IMR |= mask;
  }
}

void PressureRegulator::_unmaskInnerExtiLine()
{
  taskENTER_CRITICAL();
  _unmaskInnerExtiLineFromIsr();
  taskEXIT_CRITICAL();
}

void PressureRegulator::_notifyInnerLimitFromIsr(BaseType_t* pxHigherPriorityTaskWoken)
{
  if (_taskHandle != nullptr) {
    xTaskNotifyFromISR(_taskHandle, NOTIF_INNER_LIMIT, eSetBits, pxHigherPriorityTaskWoken);
  }
}

void PressureRegulator::_innerDebounceTimerCb(TimerHandle_t timer)
{
  auto* self = static_cast<PressureRegulator*>(pvTimerGetTimerID(timer));
  if (self == nullptr) {
    return;
  }

  __HAL_GPIO_EXTI_CLEAR_FLAG(self->_innerPin);
  self->_unmaskInnerExtiLine();
#if LC_STAGED_LIMIT
  auto& trial = limitTrial();
  if (trial.active()) {
    if (!trial.raw || trial.fault || trial.phase != PressureLimitTrial::Train ||
        self->_sensorPort != trial.Port || !self->_isInnerLimitAsserted()) {
      trial.fail(PressureLimitTrial::Switch);
      return;
    }
    trial.confirmed = true;
  } else if (!self->_active) return;
#endif
  if (self->_isInnerLimitAsserted() && self->_taskHandle != nullptr) {
    xTaskNotify(self->_taskHandle, NOTIF_INNER_LIMIT, eSetBits);
  }
}

// C‐API wrappers

extern "C" void PressureRegulator_CaptureTelemetryContext(RegulatorTelemetryResetContext* out,
                                                          uint32_t pWatchdogEnabled,
                                                          uint32_t pWatchdogAgeMs,
                                                          uint32_t rWatchdogEnabled,
                                                          uint32_t rWatchdogAgeMs,
                                                          uint32_t snapshotTickMs)
{
  if (out == nullptr) {
    return;
  }
  RegulatorTelemetry_InitResetContext(out);
  out->valid = 1u;
  out->snapshotTickMs = snapshotTickMs;
  out->pWatchdogEnabled = static_cast<uint8_t>(pWatchdogEnabled ? 1u : 0u);
  out->rWatchdogEnabled = static_cast<uint8_t>(rWatchdogEnabled ? 1u : 0u);
  out->pWatchdogAgeMs = pWatchdogAgeMs;
  out->rWatchdogAgeMs = rWatchdogAgeMs;

  if (auto* regP = PressureRegulator::tryGet(0u)) {
    const auto snap = regP->getTelemetrySnapshot();
    out->pFlags = snap.flags;
    out->pLastEvent = snap.lastEvent;
    out->pLastEventAgeMs = snap.lastEventAgeMs;
  }

#if (LC_PRESSURE_PORTS > 1)
  if (auto* regR = PressureRegulator::tryGet(1u)) {
    const auto snap = regR->getTelemetrySnapshot();
    out->rFlags = snap.flags;
    out->rLastEvent = snap.lastEvent;
    out->rLastEventAgeMs = snap.lastEventAgeMs;
  }
#endif
}

extern "C" {

//// Regulator for chamber 1 (axis #4 / StepperP / TIM13)
//void MX_PRESSURE_REGP_Init(int32_t target, uint32_t minHz, uint32_t maxHz, int32_t tol) {
//  static PressureRegulator regP;
//  extern TIM_HandleTypeDef htim13;
//  // StepperP motor  initialized with MX_STEPPERP_Init()
//  regP.begin(*Stepper::stepperP(),
//             &htim13,
//			 0,		// Sensor port
//             target, minHz, maxHz, tol,
//			 GPIOD,GPIO_PIN_14,
//			 BIT_PRESSURE_P_READY);
//
//  // Inner limit on PG13 (active low with pull-up)
//  regP.attachInnerLimitSwitch(GPIOG, GPIO_PIN_13, pdMS_TO_TICKS(15), /*activeHigh=*/true);
//
//}
// Regulator for chamber 1 (axis #4 / StepperP / TIM13)
void MX_PRESSURE_REGP_Init(int32_t target, uint32_t minHz, uint32_t maxHz, int32_t tol) {
  static PressureRegulator regP;
  extern TIM_HandleTypeDef htim13;
  // StepperP motor  initialized with MX_STEPPERP_Init()
  auto *sp = Stepper::stepperP();
  if (!sp) {
    Logger::instance()->fault("[PReg] stepperP() is null\r\n");
    return;
  }
  regP.begin(*sp,
             &htim13,
			 0,		// Sensor port
             target, minHz, maxHz, tol,
			 GPIOD,GPIO_PIN_14,
			 BIT_PRESSURE_P_READY);

  // Inner limit on PG13 (active low with pull-up)
  regP.attachInnerLimitSwitch(GPIOG, GPIO_PIN_13, pdMS_TO_TICKS(15), /*activeHigh=*/true);

}


void MX_PRESSURE_REGP_SetTarget(int32_t p) {
  PressureRegulator::regP().setTarget(p);
}

void MX_REGP_HOME(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {
	PressureRegulator::regP().homeWithValve(fastHz, slowHz, backoffSteps);
}

#if (LC_PRESSURE_PORTS > 1)

//// Regulator for chamber 2 (axis #5 / StepperR / TIM14)
//void MX_PRESSURE_REGR_Init(int32_t target, uint32_t minHz, uint32_t maxHz, int32_t tol) {
//  static PressureRegulator regR;
//  extern TIM_HandleTypeDef htim14;
//
//  regR.begin(*Stepper::stepperR(),
//             &htim14,
//             1,        // Sensor port
//             target, minHz, maxHz, tol,
//             GPIOD, GPIO_PIN_15,
//             BIT_PRESSURE_R_READY);
//
//  regR.attachInnerLimitSwitch(GPIOG, GPIO_PIN_14, pdMS_TO_TICKS(15), /*activeHigh=*/true);
//}

// Regulator for chamber 2 (axis #5 / StepperR / TIM14)
void MX_PRESSURE_REGR_Init(int32_t target, uint32_t minHz, uint32_t maxHz, int32_t tol) {
  static PressureRegulator regR;
  extern TIM_HandleTypeDef htim14;
  auto *sp = Stepper::stepperR();
  if (!sp) {
    Logger::instance()->fault("[PReg] stepperR() is null\r\n");
    return;
  }
  regR.begin(*sp,
             &htim14,
             1,        // Sensor port
             target, minHz, maxHz, tol,
             GPIOD, GPIO_PIN_15,
             BIT_PRESSURE_R_READY);

  regR.attachInnerLimitSwitch(GPIOG, GPIO_PIN_14, pdMS_TO_TICKS(15), /*activeHigh=*/true);
}

void MX_PRESSURE_REGR_SetTarget(int32_t p) {
  PressureRegulator::regR().setTarget(p);
}

void MX_REGR_HOME(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {
  PressureRegulator::regR().homeWithValve(fastHz, slowHz, backoffSteps);
}

#else

// Legacy build: provide stubs so the whole firmware still links even if something calls these.
void MX_PRESSURE_REGR_Init(int32_t target, uint32_t minHz, uint32_t maxHz, int32_t tol) {
  (void)target; (void)minHz; (void)maxHz; (void)tol;
  Logger::instance()->log("[PReg] REGR init requested, but legacy build has 1 pressure channel\r\n");
}

void MX_PRESSURE_REGR_SetTarget(int32_t p) {
  (void)p;
  // optional: log once if you want (but avoid spamming)
}

void MX_REGR_HOME(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {
  (void)fastHz; (void)slowHz; (void)backoffSteps;
  Logger::instance()->log("[PReg] REGR home requested, but legacy build has 1 pressure channel\r\n");
}

#endif

void MX_REG_INNER_LIMIT(uint16_t GPIO_Pin) {
  PressureRegulator::handleInnerLimitFromIsr(GPIO_Pin);
}
} // extern "C"
