/*
 * Stepper.cpp
 *
 *  Created on: Jun 17, 2025
 *      Author: conar
 */

#include "Stepper.h"
#include "Driver1Y.h"
#if LC_DRIVER1_Y
#include "Driver1YPolicy.h"
#endif
#include "ExtiDebounce.h"
#include "MotionLimitDebounceTimer.h"
#include "MotionResumePolicy.h"
#include "MotionUnitScale.h"
#include "StepperProfileMath.h"
#include "Orchestrator.h"          // for getDoneEvents()
#include "Gantry.h"
#include "CrashLog.h"
#include "Logger.h"
#include "FreeRTOS.h"
#include "event_groups.h"
#include "task.h"
#include "timers.h"
#include "stm32f4xx_hal.h"
#include <stdint.h>
#include <algorithm>
#include <cstdlib>
#include <cmath>          // for cosf()
#include <limits>

// --- Timer helpers ----------------------------------------------------------
static inline bool is_apb2_timer(TIM_TypeDef* inst) {
  return inst==TIM1 || inst==TIM8 || inst==TIM9 || inst==TIM10 || inst==TIM11;
}
static inline bool is_32bit_timer(TIM_TypeDef* inst) {
  return inst==TIM2 || inst==TIM5;
}
static inline uint32_t timer_input_hz(TIM_HandleTypeDef* htim, uint16_t prescaler) {
  RCC_ClkInitTypeDef cfg; uint32_t flash;
  HAL_RCC_GetClockConfig(&cfg, &flash);

  const bool apb2 = is_apb2_timer(htim->Instance);
  const uint32_t pclk = apb2 ? HAL_RCC_GetPCLK2Freq() : HAL_RCC_GetPCLK1Freq();
  const bool x2 = apb2 ? (cfg.APB2CLKDivider != RCC_HCLK_DIV1)
                       : (cfg.APB1CLKDivider != RCC_HCLK_DIV1);
  const uint32_t tclk = x2 ? (pclk * 2u) : pclk;         // true timer clock
  return tclk / (uint32_t(prescaler) + 1u);
}
static inline uint32_t timer_max_arr(TIM_HandleTypeDef* htim) {
  return is_32bit_timer(htim->Instance) ? 0xFFFFFFFFu : 0xFFFFu;
}
static constexpr uint32_t kMoveWaitPollMs = 20u;
static constexpr uint32_t kMoveWaitSlackMs = 4000u;
static constexpr uint32_t kMoveWaitMinMs = 1000u;
static constexpr uint32_t kMoveWaitMaxMs = 30000u;

static StepperLimitPolicy::HomeMoveStartKind homeMoveStartKind(
    Stepper::DirectMoveStartStatus status)
{
  switch (status) {
    case Stepper::DirectMoveStartStatus::Started:
      return StepperLimitPolicy::HomeMoveStartKind::Started;
    case Stepper::DirectMoveStartStatus::Immediate:
      return StepperLimitPolicy::HomeMoveStartKind::Immediate;
    case Stepper::DirectMoveStartStatus::LimitBlocked:
      return StepperLimitPolicy::HomeMoveStartKind::LimitBlocked;
    case Stepper::DirectMoveStartStatus::Unavailable:
    case Stepper::DirectMoveStartStatus::Busy:
    case Stepper::DirectMoveStartStatus::InvalidRequest:
    case Stepper::DirectMoveStartStatus::PositionOutOfRange:
      return StepperLimitPolicy::HomeMoveStartKind::OtherFailure;
  }
  return StepperLimitPolicy::HomeMoveStartKind::OtherFailure;
}

static inline void stepperEnableCycleCounter()
{
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  if ((DWT->CTRL & DWT_CTRL_CYCCNTENA_Msk) == 0u) {
    DWT->CYCCNT = 0u;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
  }
}

static inline uint32_t stepperCycleNow()
{
  return DWT->CYCCNT;
}

static bool stepperCycleCounterReady()
{
  stepperEnableCycleCounter();
  if ((CoreDebug->DEMCR & CoreDebug_DEMCR_TRCENA_Msk) == 0u ||
      (DWT->CTRL & DWT_CTRL_CYCCNTENA_Msk) == 0u) {
    return false;
  }
  const uint32_t before = stepperCycleNow();
  __NOP(); __NOP(); __NOP(); __NOP();
  __NOP(); __NOP(); __NOP(); __NOP();
  return stepperCycleNow() != before;
}

#if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
static inline bool stepperInstrumentationAxis(Stepper::Axis axis)
{
  return axis == Stepper::X_AXIS || axis == Stepper::Y_AXIS;
}
#endif

static TickType_t stepperMsToAtLeast1Tick(uint32_t ms)
{
  if (ms == 0u) {
    return 0u;
  }
  TickType_t ticks = pdMS_TO_TICKS(ms);
  return (ticks == 0u) ? 1u : ticks;
}

static inline bool stepper_rtos_running()
{
  return xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
}

static void stepperDelayMs(uint32_t ms)
{
  if (ms == 0u) {
    return;
  }
  if (stepper_rtos_running()) {
    vTaskDelay(stepperMsToAtLeast1Tick(ms));
  } else {
    HAL_Delay(ms);
  }
}
// Compute ARR from desired square-wave frequency
static inline uint32_t arr_for_freq(uint32_t tclk_eff, uint32_t freq_hz) {
  return StepperProfileMath::arrForFreq(tclk_eff, freq_hz);
}

static inline uint8_t port_code(GPIO_TypeDef* p) {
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
static inline int pin_number_from_mask(uint16_t pinmask) {
  for (int i=0;i<16;++i) if ((pinmask & (1u<<i))!=0) return i;
  return 0;
}

// static storage for each axis
Stepper* Stepper::_axes[Stepper::NUM_AXES] = { nullptr };


Stepper::Stepper() {}

// retrieve by axis
Stepper* Stepper::getAxis(Axis axis) {
  if (axis < NUM_AXES) return _axes[axis];
  return nullptr;
}

StepperIsrInstrumentation::Snapshot Stepper::getLastMoveInstrumentationSnapshot() const {
  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  return StepperIsrInstrumentation::makeSnapshot(_isrInstrumentation);
  #else
  return StepperIsrInstrumentation::Snapshot{};
  #endif
}

Stepper::DirectMoveSnapshot Stepper::getLastDirectMoveSnapshot() const
{
  taskENTER_CRITICAL();
  DirectMoveSnapshot snapshot = _directMoveSnapshot;
  if (snapshot.state == DirectMoveState::Running ||
      snapshot.state == DirectMoveState::Paused) {
    snapshot.endPosition = _pos;
    snapshot.emittedEdges = _directMoveEmittedOffset + _togglesDone;
    snapshot.limitSeen = _limitSeenThisMove;
  }
  taskEXIT_CRITICAL();
  return snapshot;
}

MotionLimitDebouncePolicy::Snapshot Stepper::getLimitDebounceSnapshot() const
{
  if (_usesHardwareLimitDebounce()) {
    const auto axis = _axis == X_AXIS
        ? MotionLimitDebounceTimer::Axis::X
        : MotionLimitDebounceTimer::Axis::Y;
    return MotionLimitDebounceTimer::snapshot(axis).debounce;
  }
  taskENTER_CRITICAL();
  const MotionLimitDebouncePolicy::Snapshot snapshot =
      MotionLimitDebouncePolicy::makeSnapshot(_limitDebounceState);
  taskEXIT_CRITICAL();
  return snapshot;
}

bool Stepper::limitDebounceTimebaseValid() const
{
  return _limitDebounceTimebaseValid &&
      (!_usesHardwareLimitDebounce() || MotionLimitDebounceTimer::healthy());
}

void Stepper::begin(
	Axis			   axis,
    TIM_HandleTypeDef* htim,
    GPIO_TypeDef*      stepPort, uint16_t stepPin,
    GPIO_TypeDef*      dirPort,  uint16_t dirPin,
    GPIO_TypeDef*      enPort,   uint16_t enPin,
    uint32_t           doneBit, uint16_t prescaler,
	bool invertDirection, bool homeDirection
) {
  _htim     = htim;
  _stepPort = stepPort;  _stepPin = stepPin;
  _dirPort  = dirPort;   _dirPin  = dirPin;
  _enPort   = enPort;    _enPin   = enPin;
  _doneBit  = doneBit;   _prescaler = prescaler;
  _invertDirection = invertDirection;
  _homeTowardLimitDir = homeDirection;

  // mark in the static axis array
  _axis = axis;
  _axes[axis] = this;

  // no second driver at start
  _dualDriver = false;

  // make sure the pins are outputs and set enable high to disable the motor
  HAL_GPIO_WritePin(_enPort, _enPin, GPIO_PIN_SET);
}

// After you've called begin(), call this to wire up the second motor driver
void Stepper::addDriver(
    GPIO_TypeDef* stepPort, uint16_t stepPin,
    GPIO_TypeDef* dirPort,  uint16_t dirPin,
    GPIO_TypeDef* enPort,   uint16_t enPin
) {
  _dualDriver = true;
  _stepPort2  = stepPort; _stepPin2 = stepPin;
  _dirPort2   = dirPort;  _dirPin2  = dirPin;
  _enPort2    = enPort;   _enPin2   = enPin;
  // bring secondary enable high
  HAL_GPIO_WritePin(_enPort2, _enPin2, GPIO_PIN_SET);
}

Stepper::DirectMoveStartStatus Stepper::moveTo(bool sign,
                                               uint32_t newPos,
                                               uint32_t freqHz,
                                               uint32_t accelSteps) {
  // Interpret (sign,newPos) as a signed absolute position
  const int64_t targetWide = sign ? static_cast<int64_t>(newPos)
                                  : -static_cast<int64_t>(newPos);
  if (targetWide < std::numeric_limits<int32_t>::min() ||
      targetWide > std::numeric_limits<int32_t>::max()) {
    taskENTER_CRITICAL();
    _directMoveSnapshot = DirectMoveSnapshot{};
    _directMoveSnapshot.axis = _axis;
    _directMoveSnapshot.startStatus = DirectMoveStartStatus::PositionOutOfRange;
    _directMoveSnapshot.state = DirectMoveState::Faulted;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::StartRejected;
    _directMoveSnapshot.startPosition = _pos;
    _directMoveSnapshot.targetPosition = _pos;
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.direction = sign;
    _directMoveSnapshot.movingTowardLimit = sign == _homeTowardLimitDir;
    _directMoveSnapshot.limitAssertedAtStart = _isLimitAsserted();
    taskEXIT_CRITICAL();
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    return DirectMoveStartStatus::PositionOutOfRange;
  }
  const int32_t target = static_cast<int32_t>(targetWide);
  const int64_t deltaWide = static_cast<int64_t>(target) - _pos;

  if (deltaWide == 0) return move(sign, 0u, freqHz, accelSteps);

  const bool direction = (deltaWide > 0);
  const uint32_t steps = static_cast<uint32_t>(
      direction ? deltaWide : -deltaWide);
  return move(direction, steps, freqHz, accelSteps);
}

Stepper::DirectMoveStartStatus Stepper::move(bool direction,
                                             uint32_t steps,
                                             uint32_t freqHz,
                                             uint32_t accelSteps) {
  return _moveWithInitialRate(direction, steps, freqHz, accelSteps, 0u);
}

Stepper::DirectMoveStartStatus Stepper::_moveWithInitialRate(
    bool direction,
    uint32_t steps,
    uint32_t freqHz,
    uint32_t /*accelSteps ignored*/,
    uint32_t initialRateHz) {
  if (!_htim
#if LC_Z_PROOF
      || (_axis == Z_AXIS && !ZProof_ConsumeStart(direction, steps, freqHz))
#endif
#if LC_DRIVER1_Y
      || _driver1BlocksStart()
#endif
  ) {
    taskENTER_CRITICAL();
    _directMoveSnapshot = DirectMoveSnapshot{};
    _directMoveSnapshot.axis = _axis;
    _directMoveSnapshot.startStatus = DirectMoveStartStatus::Unavailable;
    _directMoveSnapshot.state = DirectMoveState::Faulted;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::StartRejected;
    _directMoveSnapshot.startPosition = _pos;
    _directMoveSnapshot.targetPosition = _pos;
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.direction = direction;
    _directMoveSnapshot.movingTowardLimit = direction == _homeTowardLimitDir;
    taskEXIT_CRITICAL();
    return DirectMoveStartStatus::Unavailable;
  }
  taskENTER_CRITICAL();
  if (_togglesRemaining != 0u || _coordinatedReserved || _legacyMoveStartPending) {
    taskEXIT_CRITICAL();
    return DirectMoveStartStatus::Busy;
  }
  const bool resuming = _directMoveResumePending;
  const DirectMoveSnapshot resumedFrom = _directMoveResumeSnapshot;
  _directMoveResumePending = false;
  _legacyMoveStartPending = true;
  taskEXIT_CRITICAL();

  _prepareForNewMove();
  _resetMoveLimitState();
  DirectStepperProfile::reset(_directProfileState);

  const int64_t requestedDelta = direction
      ? static_cast<int64_t>(steps)
      : -static_cast<int64_t>(steps);
  const MotionUnitScale::QuantizedDisplacement quantized =
      MotionUnitScale::quantizeDisplacement(_pos, requestedDelta);
  if (!quantized.valid ||
      quantized.nativeStepCycles >
          std::numeric_limits<uint32_t>::max() / 2u ||
      (resuming && quantized.target != resumedFrom.targetPosition)) {
	_legacyMoveStartPending = false;
    taskENTER_CRITICAL();
    _directMoveSnapshot = resuming ? resumedFrom : DirectMoveSnapshot{};
    _directMoveSnapshot.axis = _axis;
    _directMoveSnapshot.startStatus = DirectMoveStartStatus::InvalidRequest;
    _directMoveSnapshot.state = DirectMoveState::Faulted;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::StartRejected;
    if (!resuming) {
      _directMoveSnapshot.startPosition = _pos;
      _directMoveSnapshot.targetPosition = _pos;
      _directMoveSnapshot.requestedEdges = 0u;
    }
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.emittedEdges = resuming ? resumedFrom.emittedEdges : 0u;
    if (resuming) ++_directMoveSnapshot.resumeStartFailures;
    _directMoveSnapshot.direction = direction;
    _directMoveSnapshot.movingTowardLimit = direction == _homeTowardLimitDir;
    _directMoveSnapshot.limitAssertedAtStart = _isLimitAsserted();
    _directMoveEmittedOffset = _directMoveSnapshot.emittedEdges;
    taskEXIT_CRITICAL();
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    return DirectMoveStartStatus::InvalidRequest;
  }

  const uint32_t nativeSteps = quantized.nativeStepCycles;
  if (nativeSteps == 0u) {
	_legacyMoveStartPending = false;
    _targetPos = _pos;
    taskENTER_CRITICAL();
    _directMoveSnapshot = resuming ? resumedFrom : DirectMoveSnapshot{};
    _directMoveSnapshot.axis = _axis;
    _directMoveSnapshot.startStatus = DirectMoveStartStatus::Immediate;
    _directMoveSnapshot.state = DirectMoveState::Completed;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::Completed;
    if (!resuming) {
      _directMoveSnapshot.startPosition = _pos;
      _directMoveSnapshot.targetPosition = _pos;
      _directMoveSnapshot.requestedEdges = 0u;
    }
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.emittedEdges = resuming ? resumedFrom.emittedEdges : 0u;
    _directMoveSnapshot.direction = direction;
    _directMoveSnapshot.movingTowardLimit = direction == _homeTowardLimitDir;
    _directMoveSnapshot.limitAssertedAtStart = _isLimitAsserted();
    _directMoveEmittedOffset = _directMoveSnapshot.emittedEdges;
    taskEXIT_CRITICAL();
  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
    if (stepperInstrumentationAxis(_axis)) {
      stepperEnableCycleCounter();
      const uint32_t now = stepperCycleNow();
      StepperIsrInstrumentation::reset(_isrInstrumentation, now);
      StepperIsrInstrumentation::finishWithoutSample(_isrInstrumentation, now, false);
    }
  #endif
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    return DirectMoveStartStatus::Immediate;
  }

  // Track target position
  _targetPos     = quantized.target;
  const bool hwDir = direction ^ _invertDirection;
  _direction      = direction;
  _lastDirection  = direction;

  const bool limitAssertedAtStart = _isLimitAsserted();
  bool releaseConfirmed = !_limitDebounceIgnoreUntilRelease;
  if (!limitAssertedAtStart && !releaseConfirmed &&
      direction == _homeTowardLimitDir) {
    releaseConfirmed = _confirmReleasedForNextApproach(nullptr);
  }
  const StepperLimitPolicy::DirectStartDecision limitDecision =
      StepperLimitPolicy::classifyDirectStart(
          limitAssertedAtStart,
          direction,
          _homeTowardLimitDir,
          releaseConfirmed);

  taskENTER_CRITICAL();
  _directMoveSnapshot = resuming ? resumedFrom : DirectMoveSnapshot{};
  _directMoveSnapshot.axis = _axis;
  _directMoveSnapshot.startStatus = DirectMoveStartStatus::Started;
  _directMoveSnapshot.state = DirectMoveState::Armed;
  _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::None;
  if (!resuming) {
    _directMoveSnapshot.startPosition = _pos;
    _directMoveSnapshot.targetPosition = _targetPos;
    _directMoveSnapshot.requestedEdges = nativeSteps * 2u;
    _directMoveSnapshot.emittedEdges = 0u;
  }
  _directMoveSnapshot.endPosition = _pos;
  _directMoveSnapshot.direction = direction;
  _directMoveSnapshot.movingTowardLimit = direction == _homeTowardLimitDir;
  _directMoveSnapshot.limitAssertedAtStart = limitAssertedAtStart;
  _directMoveEmittedOffset = resuming ? resumedFrom.emittedEdges : 0u;
  taskEXIT_CRITICAL();

  // A switch which is already asserted may be left only in the direction
  // away from home. Do not treat that existing assertion as a new stop, but
  // require a continuous 15 ms released interval before a later approach.
  if (limitDecision == StepperLimitPolicy::DirectStartDecision::EscapeAssertedLimit) {
    _limitDebounceIgnoreUntilRelease = true;
    _limitReleasePending = false;
  } else if (limitDecision ==
                 StepperLimitPolicy::DirectStartDecision::RejectAssertedTowardLimit ||
             limitDecision ==
                 StepperLimitPolicy::DirectStartDecision::RejectUntilReleased) {
    _legacyMoveStartPending = false;
    taskENTER_CRITICAL();
    _directMoveSnapshot.startStatus = DirectMoveStartStatus::LimitBlocked;
    _directMoveSnapshot.state = DirectMoveState::Faulted;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::StartRejected;
    _directMoveSnapshot.endPosition = _pos;
    _targetPos = _pos;
    if (resuming) ++_directMoveSnapshot.resumeStartFailures;
    taskEXIT_CRITICAL();
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    return DirectMoveStartStatus::LimitBlocked;
  }

  const uint32_t tclkEff = timer_input_hz(_htim, _prescaler);
  const uint32_t maxARR  = timer_max_arr(_htim);
  StepperProfileMath::MovePlanInput planInput{};
  planInput.steps = nativeSteps;
  planInput.requestedHz = MotionUnitScale::toNativeRate(freqHz);
  planInput.initialHz = initialRateHz == 0u
      ? 0u
      : MotionUnitScale::toNativeRate(initialRateHz);
  planInput.maxSpeedHz = MotionUnitScale::toNativeRate(_max_speed_hz);
  planInput.accelStepsPerSec2 =
      MotionUnitScale::toNativeAcceleration(_accel_sps2);
  planInput.timerClockHz = tclkEff;
  planInput.timerMaxArr = maxARR;
  const StepperProfileMath::MovePlan plan = StepperProfileMath::planMove(planInput);

  _lastFreqHz = std::min(freqHz, _max_speed_hz);  // logical units for resume
  _lastAccel  = 0u;       // legacy field; not used anymore

  _inSoftStop = false;    // fresh move; no soft-stop armed yet

  // toggles: 2 per full step
  _totalToggles     = nativeSteps * 2u;
  _togglesRemaining = _totalToggles;
  _togglesDone      = 0u;

  _accelToggles = plan.accelToggles;
  _decelToggles = plan.decelToggles;
  _legacyMoveStartPending = false;

  _targetARR = plan.targetArr;
  _startARR = plan.startArr;
  if (resuming) {
    taskENTER_CRITICAL();
    _directMoveSnapshot.resumeStartArr = plan.startArr;
    taskEXIT_CRITICAL();
  }

  const bool useNormalizedCosineProfile =
      (_axis == X_AXIS || _axis == Y_AXIS || _axis == Z_AXIS) &&
      !_homeSequenceActive &&
      _profile == PROFILE_SCURVE_COSINE;
  if (useNormalizedCosineProfile &&
      !DirectStepperProfile::prepare(_directProfileState,
                                     _totalToggles,
                                     _accelToggles,
                                     _decelToggles,
                                     _startARR,
                                     _targetARR,
                                     plan.minArr,
                                     maxARR)) {
    _togglesRemaining = 0u;
    _togglesDone = 0u;
    taskENTER_CRITICAL();
    _directMoveSnapshot.state = DirectMoveState::Faulted;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::ProfileFault;
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.emittedEdges = _directMoveEmittedOffset;
    if (resuming) ++_directMoveSnapshot.resumeStartFailures;
    _targetPos = _pos;
    taskEXIT_CRITICAL();
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    return DirectMoveStartStatus::Started;
  }

  // ---------- GPIO DIR/EN ----------
  HAL_GPIO_WritePin(_dirPort,  _dirPin,  hwDir ? GPIO_PIN_SET : GPIO_PIN_RESET);
  if (_dualDriver) HAL_GPIO_WritePin(_dirPort2, _dirPin2, hwDir ? GPIO_PIN_SET : GPIO_PIN_RESET);

  enableMotor();

  // Linear fallback slope (kept for completeness; S-curve below uses _start/_target)
  const uint32_t Aeff = (_accelToggles ? _accelToggles : 1u);
  const int32_t  num  = (int32_t)_startARR - (int32_t)_targetARR;
  _deltaARR           = num / (int32_t)Aeff;

  // Prime timer
  __HAL_TIM_SET_PRESCALER (_htim, _prescaler);
  __HAL_TIM_SET_AUTORELOAD(_htim, _startARR);
  __HAL_TIM_SET_COUNTER   (_htim, 0);
  __HAL_TIM_CLEAR_FLAG    (_htim, TIM_FLAG_UPDATE);
  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  if (stepperInstrumentationAxis(_axis)) {
    stepperEnableCycleCounter();
    StepperIsrInstrumentation::reset(_isrInstrumentation, stepperCycleNow());
  }
  #endif
  taskENTER_CRITICAL();
  _directMoveSnapshot.state = DirectMoveState::Running;
  taskEXIT_CRITICAL();
  if (HAL_TIM_Base_Start_IT(_htim) != HAL_OK) {
    _togglesRemaining = 0u;
    _togglesDone = 0u;
    DirectStepperProfile::abort(_directProfileState);
    taskENTER_CRITICAL();
    _directMoveSnapshot.startStatus = DirectMoveStartStatus::Unavailable;
    _directMoveSnapshot.state = DirectMoveState::Faulted;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::StartRejected;
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.emittedEdges = _directMoveEmittedOffset;
    if (resuming) ++_directMoveSnapshot.resumeStartFailures;
    _targetPos = _pos;
    taskEXIT_CRITICAL();
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
    return DirectMoveStartStatus::Unavailable;
  }
  return DirectMoveStartStatus::Started;
}

void Stepper::setSpeedHz(uint32_t freqHz) {
  if (!_htim || !_togglesRemaining || _coordinatedReserved) return;

  const uint32_t tclkEff = timer_input_hz(_htim, _prescaler);
  const uint32_t maxARR  = timer_max_arr(_htim);

  // Respect min pulse width (same as in move())
  const uint32_t kMinPulseNs = 2000u;
  uint32_t minTicks = (uint32_t)(((uint64_t)kMinPulseNs * tclkEff + 999999999ULL) / 1000000000ULL);
  if (minTicks < 2u) minTicks = 2u;
  const uint32_t minARR = minTicks - 1u;

  uint32_t newARR = arr_for_freq(
      tclkEff, MotionUnitScale::toNativeRate(freqHz));
  if (newARR < minARR) newARR = minARR;
  if (newARR > maxARR) newARR = maxARR;

  _targetARR = newARR;
  // The normalized cursor is immutable after preparation. Dynamic rate
  // changes are used by P/R today; if one is ever applied to X/Y/Z, retain
  // the established behavior by falling back to the legacy calculation.
  DirectStepperProfile::abort(_directProfileState);
}

void Stepper::_requestSoftStop()
{
  if (_togglesRemaining == 0 || _inSoftStop) return;

  // Limit braking reshapes the remaining move and therefore cannot continue
  // an immutable cursor prepared for the original endpoint.
  DirectStepperProfile::abort(_directProfileState);

  const uint32_t tclkEff = timer_input_hz(_htim, _prescaler);

  // Current ARR -> instantaneous step rate
  uint32_t arr_now = __HAL_TIM_GET_AUTORELOAD(_htim);
  if (arr_now < 1u) arr_now = 1u;
  const uint32_t v_cur = (uint32_t)((uint64_t)tclkEff / (uint64_t)(2u * (arr_now + 1u)));

  // Pick braking accel: override > factor*normal > normal
  float a = (_accel_sps2 > 1.f) ? _accel_sps2 : 1.f;
  if (_softstop_accel_override_sps2 > 0.f) {
    a = _softstop_accel_override_sps2;
  } else if (_softstop_accel_factor > 1.f) {
    a *= _softstop_accel_factor;
  }
  a = MotionUnitScale::toNativeAcceleration(a);

  // Braking distance s = v^2/(2a)
  uint32_t s_decel = (uint32_t)std::ceil((double)v_cur * (double)v_cur / (2.0 * (double)a));
  if (s_decel < 1u) s_decel = 1u;

  // Convert to toggles and clamp to remaining
  uint32_t tail_toggles = s_decel * 2u;
  if (tail_toggles > _togglesRemaining) tail_toggles = _togglesRemaining;

  // --- CRITICAL FIX: make this tail the only remaining motion ---
  _accelToggles     = 0u;
  _decelToggles     = tail_toggles;
  _totalToggles     = _togglesDone + _decelToggles;
  _togglesRemaining = _decelToggles;                   // <— shrink rem so we actually stop

  // Decel shape: from current ARR to a slow floor
  const uint32_t maxARR = timer_max_arr(_htim);
  uint32_t arr_floor = arr_for_freq(
      tclkEff, MotionUnitScale::toNativeRate(_softstop_floor_hz));
  if (arr_floor > maxARR) arr_floor = maxARR;

  _targetARR = arr_now;      // start decel at current period (faster)
  _startARR  = arr_floor;    // end at slow rate

  _inSoftStop = true;
}

uint32_t Stepper::recommendedWaitTimeoutMs(uint32_t steps, uint32_t freqHz)
{
  const uint32_t safeHz = (freqHz == 0u) ? 1u : freqHz;
  const uint64_t motionMs = (((uint64_t)steps * 1000u) + safeHz - 1u) / safeHz;
  uint64_t timeoutMs = motionMs + kMoveWaitSlackMs;
  if (timeoutMs < kMoveWaitMinMs) timeoutMs = kMoveWaitMinMs;
  if (timeoutMs > kMoveWaitMaxMs) timeoutMs = kMoveWaitMaxMs;
  return (uint32_t)timeoutMs;
}

HomeInterruptionPolicy::Outcome Stepper::home(
    uint32_t fastHz,
    uint32_t slowHz,
    uint32_t backoffSteps,
    const HomeInterruptionPolicy::CancellationToken* cancelToken) {
  using HomeInterruptionPolicy::Outcome;
  _homeDiagnosticSnapshot = HomeDiagnosticSnapshot{};
  _homeDiagnosticSnapshot.startPositionSteps = _pos;
  _homeDiagnosticSnapshot.endPositionSteps = _pos;
#if LC_SIX_DRIVER_UART
  const bool traceGantry = cancelToken && (_axis == X_AXIS || _axis == Y_AXIS || _axis == Z_AXIS);
  auto& trace = _homeDiagnosticSnapshot.trace;
  if (traceGantry) {
    trace.begin(cancelToken->generation, HAL_GetTick(), _isLimitAsserted(), getLimitDebounceSnapshot());
  }
#endif

  taskENTER_CRITICAL();
#if LC_SIX_DRIVER_UART
  if (_regHome.armed) _regHome.entered = true;
#endif
  if (_coordinatedReserved || _homeSequenceActive) {
#if LC_SIX_DRIVER_UART
    if (_regHome.armed) _regHome.finish(HAL_GetTick(), _regulatorStepEdges, _isLimitAsserted());
#endif
    taskEXIT_CRITICAL();
    _homeDiagnosticSnapshot.outcome = Outcome::Failed;
#if LC_SIX_DRIVER_UART
    if (traceGantry) trace.finish(HAL_GetTick(), _isLimitAsserted(), getLimitDebounceSnapshot());
#endif
    return Outcome::Failed;
  }
  _homeSequenceActive = true;
  taskEXIT_CRITICAL();

  CrashHomeAxis crashAxis = CRASH_HOME_AXIS_X;
  switch (_axis) {
    case X_AXIS: crashAxis = CRASH_HOME_AXIS_X; break;
    case Y_AXIS: crashAxis = CRASH_HOME_AXIS_Y; break;
    case Z_AXIS: crashAxis = CRASH_HOME_AXIS_Z; break;
    case P_AXIS: crashAxis = CRASH_HOME_AXIS_P; break;
    case R_AXIS: crashAxis = CRASH_HOME_AXIS_R; break;
    default: break;
  }
  auto setHomeCheckpoint = [&](CrashHomeCheckpoint checkpoint) {
    CrashLog_SetHomeCheckpoint(crashAxis, checkpoint);
  };
  auto finishOutcome = [&](Outcome outcome) {
	taskENTER_CRITICAL();
	_homeSequenceActive = false;
#if LC_SIX_DRIVER_UART
    if (_regHome.armed) _regHome.finish(HAL_GetTick(), _regulatorStepEdges, _isLimitAsserted());
#endif
	taskEXIT_CRITICAL();
    _homeDiagnosticSnapshot.endPositionSteps = _pos;
    _homeDiagnosticSnapshot.outcome = outcome;
    _homeDiagnosticSnapshot.success = (outcome == Outcome::Succeeded);
#if LC_SIX_DRIVER_UART
    if (traceGantry) {
      trace.finish(HAL_GetTick(), _isLimitAsserted(), getLimitDebounceSnapshot());
      // Busy does not replace the preceding move snapshot.
      if (trace.command && _homeDiagnosticSnapshot.lastMoveStartStatus != DirectMoveStartStatus::Busy)
        trace.terminal = static_cast<uint8_t>(getLastDirectMoveSnapshot().terminalReason);
      if (_homeDiagnosticSnapshot.lastMoveStartStatus == DirectMoveStartStatus::Started)
        trace.targetArr = _targetARR;
    }
#endif
    CrashHomePhase phase = CRASH_HOME_PHASE_FAILED;
    if (outcome == Outcome::Succeeded) phase = CRASH_HOME_PHASE_SUCCEEDED;
    else if (outcome == Outcome::Canceled) phase = CRASH_HOME_PHASE_CANCELED;
    CrashLog_SetHomePhase(crashAxis, phase);
    setHomeCheckpoint(CRASH_HOME_CHECKPOINT_FINISHING);
    return outcome;
  };
  _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::InitialCheck;
  CrashLog_SetHomePhase(crashAxis, CRASH_HOME_PHASE_INITIAL_CHECK);

  auto cancellationRequested = [&]() {
    if (!HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
      return false;
    }
    stop();
    setHomeCheckpoint(CRASH_HOME_CHECKPOINT_BEFORE_EVENT_CLEAR);
    xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
    Logger::instance()->log("[Home %d] canceled\r\n", (int)_axis);
    return true;
  };

  if (cancellationRequested()) {
    return finishOutcome(Outcome::Canceled);
  }

  setHomeCheckpoint(CRASH_HOME_CHECKPOINT_BEFORE_LIMIT_SAMPLE);
  const bool initialRawLimit = _isLimitAsserted();
  const LimitStableSample initialLimit = _sampleLimitStable(cancelToken);
	setHomeCheckpoint(CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);
	if (cancellationRequested()) {
	  return finishOutcome(Outcome::Canceled);
	}
	Logger::instance()->log(
	  "[Home %d] lim pin=%u activeHigh=%d initial_raw=%s initial_stable=%s stable_cycles=%lu timebase=%u\r\n",
	  (int)_axis, (unsigned)_limPin, (int)_limitActiveHigh,
	  initialRawLimit ? "PRESSED" : "released",
	  initialLimit.stable ? "PRESSED" : "released",
	  (unsigned long)initialLimit.elapsedCycles,
	  (unsigned)initialLimit.timebaseValid);

  const float    saved_override = _softstop_accel_override_sps2;
  const uint32_t saved_floor    = _softstop_floor_hz;
  const uint32_t releaseChunkSteps = StepperLimitPolicy::normalizeBackoffSteps(backoffSteps);
  uint32_t releaseGuardSteps = StepperLimitPolicy::releaseSearchGuardSteps(releaseChunkSteps);
  if (releaseGuardSteps > _homeGuardSteps) {
    releaseGuardSteps = _homeGuardSteps;
  }
  auto restoreHomeState = [&]() {
    _softstop_accel_override_sps2 = saved_override;
    _softstop_floor_hz = saved_floor;
    _softStopOnLimit = false;
  };

  auto canceledWithRestore = [&]() {
    if (!cancellationRequested()) {
      return false;
    }
    restoreHomeState();
    return true;
  };

  struct MoveResult {
    bool completed = false;
    bool limitSeen = false;
    bool limitAsserted = false;
    bool limitDroppedAfterLatch = false;
    DirectMoveStartStatus startStatus = DirectMoveStartStatus::Unavailable;
    DirectMoveState terminalState = DirectMoveState::Idle;
    DirectMoveTerminalReason terminalReason = DirectMoveTerminalReason::None;
  };

  auto runMoveAndWait = [&](bool direction,
                            uint32_t steps,
                            uint32_t freqHz,
                            const char* phaseLabel) -> MoveResult {
    MoveResult result{};
    const bool movingTowardLimit = direction == _homeTowardLimitDir;
    bool retryAlreadyUsed = false;

    for (;;) {
      if (canceledWithRestore()) {
        return result;
      }
      setHomeCheckpoint(CRASH_HOME_CHECKPOINT_BEFORE_EVENT_CLEAR);
      xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
      setHomeCheckpoint(CRASH_HOME_CHECKPOINT_BEFORE_MOVE);
#if LC_SIX_DRIVER_UART
      if (traceGantry) trace.move(_pos, steps, movingTowardLimit, HAL_GetTick());
#endif
      result.startStatus = move(direction, steps, freqHz, 0u);
      _homeDiagnosticSnapshot.lastMoveStartStatus = result.startStatus;
#if LC_SIX_DRIVER_UART
      _recordRegulatorStart(result.startStatus);
#endif

      const StepperLimitPolicy::HomeMoveStartAction startAction =
          StepperLimitPolicy::classifyHomeMoveStart(
              homeMoveStartKind(result.startStatus),
              steps != 0u,
              movingTowardLimit,
              retryAlreadyUsed);
      if (startAction == StepperLimitPolicy::HomeMoveStartAction::WaitForMotion) {
        break;
      }

      // Immediate and rejected starts signal the normal stepper done bit even
      // though no timer-driven motion occurred. Consume it here so homing can
      // never confuse the notification with physical completion.
      xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
      if (startAction == StepperLimitPolicy::HomeMoveStartAction::CompleteNoOp) {
        const DirectMoveSnapshot snapshot = getLastDirectMoveSnapshot();
        result.terminalState = snapshot.state;
        result.terminalReason = snapshot.terminalReason;
        result.completed = snapshot.state == DirectMoveState::Completed &&
            snapshot.terminalReason == DirectMoveTerminalReason::Completed;
        setHomeCheckpoint(CRASH_HOME_CHECKPOINT_BEFORE_LIMIT_SAMPLE);
        result.limitAsserted = _isLimitAsserted();
        setHomeCheckpoint(CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);
        return result;
      }

      if (startAction == StepperLimitPolicy::HomeMoveStartAction::ReleaseAndRetry) {
        _homeDiagnosticSnapshot.blockedStartRecoveryCount++;
        Logger::instance()->log(
            "[Home %d] blocked start phase=%s status=%u; release and retry\r\n",
            (int)_axis,
            (phaseLabel != nullptr) ? phaseLabel : "approach",
            (unsigned)result.startStatus);
        if (!_backOffLimitUntilReleased(
                releaseChunkSteps,
                slowHz,
                releaseGuardSteps,
                false,
                phaseLabel,
                cancelToken)) {
          return result;
        }
        retryAlreadyUsed = true;
        continue;
      }

      _homeDiagnosticSnapshot.moveStartFailureCount++;
      Logger::instance()->log(
          "[Home %d] move start failed phase=%s status=%u toward=%u retry=%u\r\n",
          (int)_axis,
          (phaseLabel != nullptr) ? phaseLabel : "move",
          (unsigned)result.startStatus,
          movingTowardLimit ? 1u : 0u,
          retryAlreadyUsed ? 1u : 0u);
      _logLimitDebug("home move start failed");
      return result;
    }

    const uint32_t timeoutMs = Stepper::recommendedWaitTimeoutMs(steps, freqHz);
    setHomeCheckpoint(CRASH_HOME_CHECKPOINT_WAITING_FOR_MOVE);
    const bool moveCompleted = waitUntilDone(timeoutMs, cancelToken);
    setHomeCheckpoint(CRASH_HOME_CHECKPOINT_AFTER_MOVE);
    if (canceledWithRestore()) {
      return result;
    }
    if (moveCompleted) {
      const DirectMoveSnapshot snapshot = getLastDirectMoveSnapshot();
      result.terminalState = snapshot.state;
      result.terminalReason = snapshot.terminalReason;
      const bool terminalCompleted =
          snapshot.state == DirectMoveState::Completed &&
          snapshot.terminalReason == DirectMoveTerminalReason::Completed;
      const bool terminalLimitAborted =
          snapshot.state == DirectMoveState::LimitAborted &&
          snapshot.terminalReason == DirectMoveTerminalReason::LimitAborted;
      const bool endpointMatches =
          snapshot.endPosition == snapshot.targetPosition &&
          _pos == snapshot.targetPosition;
      result.completed = movingTowardLimit
          ? ((terminalCompleted && endpointMatches) || terminalLimitAborted)
          : (terminalCompleted && endpointMatches);
      result.limitSeen = _limitSeenThisMove;
      setHomeCheckpoint(CRASH_HOME_CHECKPOINT_BEFORE_LIMIT_SAMPLE);
      result.limitAsserted = _isLimitAsserted();
      setHomeCheckpoint(CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);
      result.limitDroppedAfterLatch = _limitDroppedAfterLatch;
      if (!result.completed) {
        Logger::instance()->log(
            "[Home %d] invalid terminal phase=%s state=%u reason=%u pos=%ld target=%ld\r\n",
            (int)_axis,
            (phaseLabel != nullptr) ? phaseLabel : "move",
            (unsigned)snapshot.state,
            (unsigned)snapshot.terminalReason,
            (long)_pos,
            (long)snapshot.targetPosition);
        _logLimitDebug("home move terminal invalid");
      }
      return result;
    }
    Logger::instance()->log("[Home %d] move timeout phase=%s steps=%lu hz=%lu\r\n",
                            (int)_axis,
                            (phaseLabel != nullptr) ? phaseLabel : "move",
                            (unsigned long)steps,
                            (unsigned long)freqHz);
    _homeDiagnosticSnapshot.moveTimeoutCount++;
    _logLimitDebug("move timeout");
    restoreHomeState();
    result.limitSeen = _limitSeenThisMove;
    result.limitAsserted = _isLimitAsserted();
    result.limitDroppedAfterLatch = _limitDroppedAfterLatch;
    return result;
  };

  if (initialLimit.stable) {
    _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::InitialRelease;
    CrashLog_SetHomePhase(crashAxis, CRASH_HOME_PHASE_RELEASE);
    if (!_backOffLimitUntilReleased(releaseChunkSteps, slowHz, releaseGuardSteps, false, "initial release", cancelToken)) {
      restoreHomeState();
      return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);
    }
  }
//  // If already pressed, back off in the opposite direction until it releases
//  if (HAL_GPIO_ReadPin(_limPort, _limPin) == (_limitActiveHigh ? GPIO_PIN_SET : GPIO_PIN_RESET)) {
//    move(!_homeTowardLimitDir, backoffSteps*2, slowHz, 0); waitUntilDone();
//    while (HAL_GPIO_ReadPin(_limPort, _limPin) == (_limitActiveHigh ? GPIO_PIN_SET : GPIO_PIN_RESET)) {
//      move(!_homeTowardLimitDir, backoffSteps*2, slowHz, 0); waitUntilDone();
//    }
//  }
  const float kMinHomeBrakeAccel = 800000.f; // steps/s^2
  float home_brake_accel = _accel_sps2 * _softstop_accel_factor;
  if (home_brake_accel < kMinHomeBrakeAccel) home_brake_accel = kMinHomeBrakeAccel;

  _softstop_accel_override_sps2 = home_brake_accel;
  _softstop_floor_hz            = 200u;

  // Coarse approach with finite guard
  _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::CoarseSeek;
  _homeDiagnosticSnapshot.coarseCommandSteps = _homeGuardSteps;
  const int32_t coarseStartPosition = _pos;
  CrashLog_SetHomePhase(crashAxis, CRASH_HOME_PHASE_COARSE_SEEK);
  _softStopOnLimit = true;
  const MoveResult coarse = runMoveAndWait(
      _homeTowardLimitDir, _homeGuardSteps, fastHz, "coarse seek");
  const int64_t coarseDelta = static_cast<int64_t>(_pos) -
                              static_cast<int64_t>(coarseStartPosition);
  _homeDiagnosticSnapshot.coarseAccountedSteps = static_cast<uint32_t>(
      coarseDelta < 0 ? -coarseDelta : coarseDelta);
  _homeDiagnosticSnapshot.limitSeen = coarse.limitSeen;
  _homeDiagnosticSnapshot.limitAsserted = coarse.limitAsserted;
#if LC_SIX_DRIVER_UART
  trace.coarseSeen = coarse.limitSeen;
  trace.coarseRaw = coarse.limitAsserted;
#endif
  if (!coarse.completed) {
    return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);
  }
  _softStopOnLimit = false;


  bool coarseDetected = StepperLimitPolicy::homeLimitDetected(coarse.limitSeen, coarse.limitAsserted);
  if (!coarseDetected) {
    _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::Probe;
    _softStopOnLimit = true;
    const MoveResult probe = runMoveAndWait(
        _homeTowardLimitDir, backoffSteps * 4u, slowHz, "probe");
    _homeDiagnosticSnapshot.limitSeen =
        _homeDiagnosticSnapshot.limitSeen || probe.limitSeen;
    _homeDiagnosticSnapshot.limitAsserted = probe.limitAsserted;
    if (!probe.completed) {
      return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);
    }
    _softStopOnLimit = false;

    coarseDetected = StepperLimitPolicy::homeLimitDetected(probe.limitSeen, probe.limitAsserted);
    if (!coarseDetected) {
#if LC_SIX_DRIVER_UART
      if (traceGantry) trace.failure = "switch_missing";
      if (_regHome.armed) _regHome.why = "switch_missing";
#endif
      Logger::instance()->log("[Home] Limit not detected on %d — abort\r\n", (int)_axis);
      _logLimitDebug("limit not detected after probe");
      restoreHomeState();
      return finishOutcome(Outcome::Failed);
    }
  }
//  // If we arrived without the switch, try a short slow probe; else abort
//  GPIO_PinState s_now = HAL_GPIO_ReadPin(_limPort, _limPin);
//  if (s_now != (_limitActiveHigh ? GPIO_PIN_SET : GPIO_PIN_RESET)) {
//    _softStopOnLimit = true;
//    move(_homeTowardLimitDir, backoffSteps*4, slowHz, 0);
//    waitUntilDone();
//    _softStopOnLimit = false;
//
//    s_now = HAL_GPIO_ReadPin(_limPort, _limPin);
//    if (s_now != (_limitActiveHigh ? GPIO_PIN_SET : GPIO_PIN_RESET)) {
//      Logger::instance()->log("[Home] Limit not detected on %d — abort\r\n", (int)_axis);
//      _softstop_accel_override_sps2 = saved_override;
//      _softstop_floor_hz            = saved_floor;
//      return;
//    }
//  }

  _softstop_accel_override_sps2 = 0.f;
  _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::PreFineRelease;
  CrashLog_SetHomePhase(crashAxis, CRASH_HOME_PHASE_RELEASE);
  if (!_backOffLimitUntilReleased(releaseChunkSteps, slowHz, releaseGuardSteps, true, "pre-fine release", cancelToken)) {
    restoreHomeState();
    return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);
  }
  _resetMoveLimitState();

  // Fine approach (short)
  _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::FineSeek;
  CrashLog_SetHomePhase(crashAxis, CRASH_HOME_PHASE_FINE_SEEK);
  _softstop_accel_override_sps2 = home_brake_accel;
  _softStopOnLimit = true;
  const MoveResult fine = runMoveAndWait(
      _homeTowardLimitDir, backoffSteps * 8u, slowHz, "fine seek");
  _homeDiagnosticSnapshot.limitSeen =
      _homeDiagnosticSnapshot.limitSeen || fine.limitSeen;
  _homeDiagnosticSnapshot.limitAsserted = fine.limitAsserted;
#if LC_SIX_DRIVER_UART
  if (traceGantry) trace.fine(fine.completed, fine.limitSeen, fine.limitAsserted);
#endif
  if (!fine.completed) {
    return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);
  }
  _softStopOnLimit = false;
  if (!StepperLimitPolicy::fineHomeLimitDetected(true, fine.limitSeen, fine.limitAsserted)) {
#if LC_SIX_DRIVER_UART
    if (_regHome.armed) _regHome.why = "switch_missing";
#endif
    Logger::instance()->log("[Home %d] Fine limit not detected abort\r\n", (int)_axis);
    _logLimitDebug("fine limit not detected");
    restoreHomeState();
    return finishOutcome(Outcome::Failed);
  }

  // Zero & move off switch slightly
  _homeDiagnosticSnapshot.phase = HomeDiagnosticSnapshot::Phase::FinalBackoff;
  CrashLog_SetHomePhase(crashAxis, CRASH_HOME_PHASE_FINAL_BACKOFF);
  _homeDiagnosticSnapshot.fineLimitPositionSteps = _pos;
#if LC_GANTRY_TIMING
  if (_usesHardwareLimitDebounce())
    _homeDiagnosticSnapshot.fine.finish(_moveGeneration, _limitHandledThisMove, _pos);
#endif
  _pos = 0;
  _softstop_accel_override_sps2 = 0.f;
  const uint32_t finalBackoffSteps =
      StepperLimitPolicy::finalHomeBackoffSteps(backoffSteps);
  if (!runMoveAndWait(
          !_homeTowardLimitDir,
          finalBackoffSteps,
          slowHz,
          "final backoff").completed) {
    return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);
  }
  if (canceledWithRestore()) {
    return finishOutcome(Outcome::Canceled);
  }
  _homeDiagnosticSnapshot.finalBackoffPositionSteps = _pos;
#if LC_DRIVER1_Y
  if (_axis == X_AXIS || _axis == Y_AXIS) {
    Logger::instance()->log("[YFixture] homed axis=%u start=%ld fine=%ld end=%ld\r\n",
        (unsigned)_axis, (long)_homeDiagnosticSnapshot.startPositionSteps,
        (long)_homeDiagnosticSnapshot.fineLimitPositionSteps, (long)_pos);
  }
#endif

  restoreHomeState();
  return finishOutcome(Outcome::Succeeded);
}

bool Stepper::waitUntilDone(
    uint32_t timeoutMs,
    const HomeInterruptionPolicy::CancellationToken* cancelToken) {
  if (timeoutMs == 0u) {
    xEventGroupWaitBits(
        Orchestrator::getDoneEvents(),
        _doneBit,
        pdTRUE, pdTRUE,
        portMAX_DELAY
    );
    return true;
  }

  const TickType_t pollTicks = stepperMsToAtLeast1Tick(kMoveWaitPollMs);
  const uint32_t startMs = HAL_GetTick();
  for (;;) {
    if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
      stop();
      xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
      return false;
    }
    const EventBits_t result = xEventGroupWaitBits(
        Orchestrator::getDoneEvents(),
        _doneBit,
        pdTRUE, pdTRUE,
        pollTicks
    );
    if ((result & _doneBit) != 0u) {
      return true;
    }

    // The final physical edge makes _togglesRemaining zero one timer update
    // before _stepTick() stops the timer, records the terminal snapshot, and
    // signals _doneBit. Do not allow a following homing phase to start in
    // that interval. Terminal snapshots also cover a completion whose event
    // was consumed by another waiter without treating an armed/running move
    // as complete.
    const DirectMoveSnapshot snapshot = getLastDirectMoveSnapshot();
    const bool terminal =
        snapshot.state == DirectMoveState::Completed ||
        snapshot.state == DirectMoveState::Canceled ||
        snapshot.state == DirectMoveState::LimitAborted ||
        snapshot.state == DirectMoveState::Faulted;
    if (terminal && _togglesRemaining == 0u) {
      return true;
    }
    if ((HAL_GetTick() - startMs) >= timeoutMs) {
      Logger::instance()->log("[Stepper %d] wait timeout rem=%lu pos=%ld target=%ld\r\n",
                              (int)_axis,
                              (unsigned long)_togglesRemaining,
                              (long)_pos,
                              (long)_targetPos);
      stop();
      xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
      return false;
    }
  }
}

Stepper::LimitStableSample Stepper::_sampleLimitStable(
    const HomeInterruptionPolicy::CancellationToken* cancelToken)
{
  return _sampleLimitLevelStable(true, cancelToken);
}

Stepper::LimitStableSample Stepper::_sampleLimitLevelStable(
    bool assertedLevel,
    const HomeInterruptionPolicy::CancellationToken* cancelToken)
{
  LimitStableSample sample{};
  const bool hardwareDebounce = _usesHardwareLimitDebounce();
  sample.timebaseValid = limitDebounceTimebaseValid();
  if (_isLimitAsserted() != assertedLevel) {
    if (!hardwareDebounce && assertedLevel &&
        _limitDebounceState.phase == MotionLimitDebouncePolicy::Phase::Pending) {
      _observeLimitLevelFromTask(false, stepperCycleNow());
    }
    return sample;
  }
  if (!sample.timebaseValid || _limitDebounceCycles == 0u) {
    // Missing timing evidence fails safe for an assertion. It cannot prove a
    // released interval, so an approach remains inhibited in that case.
    if (!hardwareDebounce && assertedLevel &&
        !_limitDebounceIgnoreUntilRelease) {
      _observeLimitLevelFromTask(true, 0u);
    }
    sample.stable = assertedLevel;
    return sample;
  }

  const uint32_t startCycle = stepperCycleNow();
  for (;;) {
    if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
      return sample;
    }
    const bool currentAsserted = _isLimitAsserted();
    const uint32_t nowCycle = stepperCycleNow();
    if (!hardwareDebounce && assertedLevel &&
        !_limitDebounceIgnoreUntilRelease) {
      _observeLimitLevelFromTask(currentAsserted, nowCycle);
      const MotionLimitDebouncePolicy::Snapshot snapshot =
          getLimitDebounceSnapshot();
      sample.elapsedCycles = static_cast<uint32_t>(nowCycle - startCycle);
      if (snapshot.confirmed) {
        sample.stable = true;
        return sample;
      }
      if (!currentAsserted) {
        return sample;
      }
      stepperDelayMs(1u);
      continue;
    }
    if (currentAsserted != assertedLevel) {
      sample.elapsedCycles = static_cast<uint32_t>(nowCycle - startCycle);
      return sample;
    }
    sample.elapsedCycles = static_cast<uint32_t>(nowCycle - startCycle);
    if (sample.elapsedCycles >= _limitDebounceCycles) {
      sample.stable = true;
      return sample;
    }
    stepperDelayMs(1u);
  }
}

bool Stepper::_confirmReleasedForNextApproach(
    const HomeInterruptionPolicy::CancellationToken* cancelToken)
{
  if (!_limitDebounceIgnoreUntilRelease) {
    if (!_isLimitAsserted()) {
      return true;
    }
    _limitDebounceIgnoreUntilRelease = true;
    _limitReleasePending = false;
  }
  const LimitStableSample released =
      _sampleLimitLevelStable(false, cancelToken);
  if (!released.stable) {
    return false;
  }
  taskENTER_CRITICAL();
  _limitDebounceIgnoreUntilRelease = false;
  _limitReleasePending = false;
  _limitReleaseStartCycle = 0u;
  MotionLimitDebouncePolicy::resetTransient(_limitDebounceState);
  taskEXIT_CRITICAL();
  return true;
}

void Stepper::stop() {

  if (!_htim || _coordinatedReserved) return;

  HAL_TIM_Base_Stop_IT(_htim);
  DirectStepperProfile::abort(_directProfileState);

  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  if (stepperInstrumentationAxis(_axis) && _isrInstrumentation.active) {
    StepperIsrInstrumentation::finishWithoutSample(
        _isrInstrumentation, stepperCycleNow(), true);
  }
  #endif

  _togglesRemaining = _togglesDone = 0;
  _inSoftStop = false;
  if (_usesHardwareLimitDebounce()) {
    MotionLimitDebounceTimer::cancel(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y);
  }
}

void Stepper::_prepareForNewMove()
{
  _moveGeneration = StepperLimitPolicy::nextMoveGeneration(_moveGeneration);
  _debounceArmedGeneration = 0u;

  if (_usesHardwareLimitDebounce()) {
    MotionLimitDebounceTimer::cancel(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y,
        true);
  } else if (_debounceTimer != nullptr) {
    xTimerStop(_debounceTimer, 0u);
  }
  taskENTER_CRITICAL();
  MotionLimitDebouncePolicy::resetTransient(_limitDebounceState, true);
  taskEXIT_CRITICAL();
  __HAL_GPIO_EXTI_CLEAR_FLAG(_limPin);
  _unmaskExtiLine();
}

bool Stepper::_backOffLimitUntilReleased(uint32_t chunkSteps,
                                         uint32_t freqHz,
                                         uint32_t releaseGuardSteps,
                                         bool alwaysBackOffOnce,
                                         const char* phaseLabel,
                                         const HomeInterruptionPolicy::CancellationToken* cancelToken)
{
  CrashHomeAxis crashAxis = CRASH_HOME_AXIS_X;
  switch (_axis) {
    case X_AXIS: crashAxis = CRASH_HOME_AXIS_X; break;
    case Y_AXIS: crashAxis = CRASH_HOME_AXIS_Y; break;
    case Z_AXIS: crashAxis = CRASH_HOME_AXIS_Z; break;
    case P_AXIS: crashAxis = CRASH_HOME_AXIS_P; break;
    case R_AXIS: crashAxis = CRASH_HOME_AXIS_R; break;
    default: break;
  }
  const uint32_t chunk = StepperLimitPolicy::normalizeBackoffSteps(chunkSteps);
  const uint32_t guard = (releaseGuardSteps == 0u) ? chunk : releaseGuardSteps;
  uint32_t moved = 0u;
  CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_BEFORE_LIMIT_SAMPLE);
  const LimitStableSample initiallyAsserted = _sampleLimitStable(cancelToken);
  bool shouldMove = alwaysBackOffOnce || initiallyAsserted.stable;
  if (initiallyAsserted.stable) {
    _limitDebounceIgnoreUntilRelease = true;
    _limitReleasePending = false;
  }
  CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);

  while (shouldMove && moved < guard) {
    if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
      stop();
      return false;
    }
    uint32_t stepThisMove = chunk;
    const uint32_t remainingGuard = guard - moved;
    if (stepThisMove > remainingGuard) {
      stepThisMove = remainingGuard;
    }
    if (stepThisMove == 0u) {
      break;
    }

    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_BEFORE_EVENT_CLEAR);
    xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_BEFORE_MOVE);
#if LC_SIX_DRIVER_UART
    if (_axis == X_AXIS || _axis == Y_AXIS || _axis == Z_AXIS)
      _homeDiagnosticSnapshot.trace.move(_pos, stepThisMove, false, HAL_GetTick());
#endif
    const DirectMoveStartStatus startStatus =
        move(!_homeTowardLimitDir, stepThisMove, freqHz, 0u);
    _homeDiagnosticSnapshot.lastMoveStartStatus = startStatus;
#if LC_SIX_DRIVER_UART
    _recordRegulatorStart(startStatus);
#endif
    const StepperLimitPolicy::HomeMoveStartAction startAction =
        StepperLimitPolicy::classifyHomeMoveStart(
            homeMoveStartKind(startStatus),
            true,
            false,
            false);
    if (startAction != StepperLimitPolicy::HomeMoveStartAction::WaitForMotion) {
      xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
      _homeDiagnosticSnapshot.moveStartFailureCount++;
      Logger::instance()->log(
          "[Home %d] release start failed phase=%s status=%u steps=%lu\r\n",
          (int)_axis,
          (phaseLabel != nullptr) ? phaseLabel : "release",
          (unsigned)startStatus,
          (unsigned long)stepThisMove);
      _logLimitDebug("home release start failed");
      return false;
    }
    const uint32_t timeoutMs = Stepper::recommendedWaitTimeoutMs(stepThisMove, freqHz);
    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_WAITING_FOR_MOVE);
    if (!waitUntilDone(timeoutMs, cancelToken)) {
      if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
        stop();
        xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);
        return false;
      }
      Logger::instance()->log("[Home %d] release move timeout phase=%s steps=%lu hz=%lu\r\n",
                              (int)_axis,
                              (phaseLabel != nullptr) ? phaseLabel : "release",
                              (unsigned long)stepThisMove,
                              (unsigned long)freqHz);
      _homeDiagnosticSnapshot.moveTimeoutCount++;
      return false;
    }
    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_AFTER_MOVE);

    const DirectMoveSnapshot terminal = getLastDirectMoveSnapshot();
    const bool terminalCompleted =
        terminal.state == DirectMoveState::Completed &&
        terminal.terminalReason == DirectMoveTerminalReason::Completed &&
        terminal.endPosition == terminal.targetPosition &&
        _pos == terminal.targetPosition;
    if (!terminalCompleted) {
      Logger::instance()->log(
          "[Home %d] release terminal invalid phase=%s state=%u reason=%u pos=%ld target=%ld\r\n",
          (int)_axis,
          (phaseLabel != nullptr) ? phaseLabel : "release",
          (unsigned)terminal.state,
          (unsigned)terminal.terminalReason,
          (long)_pos,
          (long)terminal.targetPosition);
      _logLimitDebug("home release terminal invalid");
      return false;
    }

    moved += stepThisMove;
    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_BEFORE_LIMIT_SAMPLE);
    shouldMove = !_confirmReleasedForNextApproach(cancelToken);
    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);
  }

  if (HomeInterruptionPolicy::cancellationRequested(cancelToken)) {
    stop();
    return false;
  }

  CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_BEFORE_LIMIT_SAMPLE);
  if (!_confirmReleasedForNextApproach(cancelToken)) {
#if LC_SIX_DRIVER_UART
    _homeDiagnosticSnapshot.trace.failure = "release_stuck";
    if (_regHome.armed) _regHome.why = "release_stuck";
#endif
    CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);
    Logger::instance()->log("[Home %d] limit release not detected phase=%s after %lu steps\r\n",
                            (int)_axis,
                            (phaseLabel != nullptr) ? phaseLabel : "release",
                            (unsigned long)moved);
    _logLimitDebug("limit release not detected");
    return false;
  }
  CrashLog_SetHomeCheckpoint(crashAxis, CRASH_HOME_CHECKPOINT_AFTER_LIMIT_SAMPLE);

  return true;
}

void Stepper::_resetMoveLimitState()
{
  _limitSeenThisMove = false;
  _limitHandledThisMove = false;
  _limitDroppedAfterLatch = false;
}

void Stepper::_logLimitDebug(const char* reason) const
{
  if (_limPort == nullptr || _limPin == 0u) {
    return;
  }

  const int line = pin_number_from_mask(_limPin);
  const uint32_t lineMask = ExtiDebounce::lineMask((line >= 0) ? static_cast<uint8_t>(line) : 0u);
  const uint32_t bitShift = static_cast<uint32_t>(line * 2);
  const uint32_t moder = (_limPort->MODER >> bitShift) & 0x3u;
  const uint32_t idr = (_limPort->IDR & _limPin) ? 1u : 0u;
  const uint32_t exticr = (SYSCFG->EXTICR[line / 4] >> ((line % 4) * 4)) & 0xFu;
  const uint32_t imr  = (EXTI->IMR  & lineMask) ? 1u : 0u;
  const uint32_t rtsr = (EXTI->RTSR & lineMask) ? 1u : 0u;
  const uint32_t ftsr = (EXTI->FTSR & lineMask) ? 1u : 0u;
  const uint32_t pr   = (EXTI->PR   & lineMask) ? 1u : 0u;

  Logger::instance()->log(
      "[Stepper %d] %s lim=%u idr=%lu pull=%lu mode=%lu latched=%u dropped=%u hits=%lu drops=%lu exti(map=%lu imr=%lu rtsr=%lu ftsr=%lu pr=%lu)\r\n",
      (int)_axis,
      (reason != nullptr) ? reason : "limit diag",
      (unsigned)_limPin,
      (unsigned long)idr,
      (unsigned long)_limitPull,
      (unsigned long)moder,
      (unsigned)_limitSeenThisMove,
      (unsigned)_limitDroppedAfterLatch,
      (unsigned long)_limitHitCount,
      (unsigned long)_limitDropCount,
      (unsigned long)exticr,
      (unsigned long)imr,
      (unsigned long)rtsr,
      (unsigned long)ftsr,
      (unsigned long)pr);
}

bool Stepper::_tryReserveCoordinated()
{
  taskENTER_CRITICAL();
  const bool available = _htim != nullptr &&
                         (_axis == X_AXIS || _axis == Y_AXIS) &&
                         !_coordinatedReserved &&
                         !_homeSequenceActive &&
                         !_legacyMoveStartPending &&
                         _togglesRemaining == 0u;
  if (available) {
    _coordinatedReserved = true;
  }
  taskEXIT_CRITICAL();
  return available;
}

void Stepper::_releaseCoordinatedReservation()
{
  _coordinatedReserved = false;
}

void Stepper::_prepareCoordinatedAxis(bool participating,
                                      bool direction,
                                      int32_t targetPosition)
{
  if (!_coordinatedReserved) return;

  _prepareForNewMove();
  _resetMoveLimitState();
  DirectStepperProfile::reset(_directProfileState);
  _targetPos = targetPosition;
  _direction = direction;
  _lastDirection = direction;
  if (_isLimitAsserted() && direction != _homeTowardLimitDir) {
    _limitDebounceIgnoreUntilRelease = true;
    _limitReleasePending = false;
    _limitReleaseStartCycle = 0u;
  }
  _inSoftStop = false;
  _totalToggles = 0u;
  _togglesRemaining = 0u;
  _togglesDone = 0u;
  _accelToggles = 0u;
  _decelToggles = 0u;

  if (!participating) return;

  const bool hwDirection = direction ^ _invertDirection;
  HAL_GPIO_WritePin(_dirPort,
                    _dirPin,
                    hwDirection ? GPIO_PIN_SET : GPIO_PIN_RESET);
  if (_dualDriver) {
    HAL_GPIO_WritePin(_dirPort2,
                      _dirPin2,
                      hwDirection ? GPIO_PIN_SET : GPIO_PIN_RESET);
  }
  enableMotor();
}

#if defined(__GNUC__) && !defined(UNIT_TEST)
#define LC_COORDINATED_GPIO_OPTIMIZED __attribute__((optimize("O2"), hot))
#else
#define LC_COORDINATED_GPIO_OPTIMIZED
#endif

LC_COORDINATED_GPIO_OPTIMIZED
void Stepper::_writeCoordinatedStep(bool high)
{
  const uint32_t primaryWrite = high
      ? static_cast<uint32_t>(_stepPin)
      : static_cast<uint32_t>(_stepPin) << 16u;
  _stepPort->BSRR = primaryWrite;
  if (_dualDriver) {
    const uint32_t secondaryWrite = high
        ? static_cast<uint32_t>(_stepPin2)
        : static_cast<uint32_t>(_stepPin2) << 16u;
    _stepPort2->BSRR = secondaryWrite;
  }
}

LC_COORDINATED_GPIO_OPTIMIZED
void Stepper::_accountCoordinatedEdge()
{
  if (!_coordinatedReserved) return;
  const int32_t logicalStep = static_cast<int32_t>(
      MotionUnitScale::logicalUnitsPerCoordinatedActiveEdge());
  _pos += _direction ? logicalStep : -logicalStep;
}

LC_COORDINATED_GPIO_OPTIMIZED
void Stepper::_finishCoordinatedAxis(bool aborted)
{
  _writeCoordinatedStep(false);
  if (aborted) {
    _targetPos = _pos;
  }
  MotionLimitDebounceTimer::recordStopPositionFromIsr(
      _axis == X_AXIS
          ? MotionLimitDebounceTimer::Axis::X
          : MotionLimitDebounceTimer::Axis::Y,
      _pos);
  _inSoftStop = false;
  _coordinatedReserved = false;
  MotionLimitDebounceTimer::cancel(
      _axis == X_AXIS
          ? MotionLimitDebounceTimer::Axis::X
          : MotionLimitDebounceTimer::Axis::Y);
}

LC_COORDINATED_GPIO_OPTIMIZED
void Stepper::_finishAbortedCoordinatedAxisFromLow()
{
  // ISR aborts reach cleanup only before a new rise or after accounting the
  // current falling edge. Preserve the task-context forced-low finalizer for
  // paths where that invariant has not already been established.
  _targetPos = _pos;
  _inSoftStop = false;
  _coordinatedReserved = false;
}

LC_COORDINATED_GPIO_OPTIMIZED
void Stepper::_finishCompletedCoordinatedAxisFromLow()
{
  // Successful coordinated completion is entered only after the final
  // falling edge. Avoid repeating the STEP-low GPIO write in that bounded
  // terminal path; abort cleanup continues to force all STEP pins low.
  _inSoftStop = false;
  _coordinatedReserved = false;
}

bool Stepper::_coordinatedStepIsLow() const
{
  bool high = false;
  return _readCoordinatedStepHigh(high) && !high;
}

bool Stepper::_readCoordinatedStepHigh(bool& high) const
{
  if (_stepPort == nullptr) return false;
  const bool primaryHigh = (_stepPort->ODR & _stepPin) != 0u;
  if (_dualDriver) {
    if (_stepPort2 == nullptr) return false;
    const bool secondaryHigh = (_stepPort2->ODR & _stepPin2) != 0u;
    if (secondaryHigh != primaryHigh) return false;
  }
  high = primaryHigh;
  return true;
}

#undef LC_COORDINATED_GPIO_OPTIMIZED

#if LC_DRIVER1_Y
bool Stepper::_driver1BlocksStart() const {
#if LC_SIX_DRIVER_UART
  const bool regulator = _axis == P_AXIS || _axis == R_AXIS;
  return (!regulator && _axis != X_AXIS && _axis != Y_AXIS && _axis != Z_AXIS) ||
      !SixDriver_Allows(regulator) || !Driver1Y_Ready() ||
      (regulator && (!Orchestrator::instance()->pressureSessionLive() ||
                     PressureRegulator::driveFaulted()));
#elif LC_GANTRY_STALLGUARD
  return (_axis != X_AXIS && _axis != Y_AXIS && _axis != Z_AXIS) ||
      !Driver1Y_Ready() || !Driver1Y_SharedReady();
#elif LC_Z_PROOF
  // The Z qualification carrier is the only bridge this image may enable.
  return _axis != Z_AXIS || !ZProof_Ready() || Driver1Y_Faulted();
#else
#if LC_GANTRY_UART
  if (_axis != X_AXIS && _axis != Y_AXIS) return true;
#endif
  if (Driver1Y_SharedSending()) return true;
  if (_axis == X_AXIS) return !Driver1Y_Ready() || !Driver1Y_SharedReady();
  if (_axis == Y_AXIS) return !Driver1Y_Ready();
  return _axis == Z_AXIS && Driver1Y_Faulted();
#endif
}
#endif

void Stepper::enableMotor() {
#if LC_DRIVER1_Y
  // Serialize active-low enable writes with the priority-5 DIAG interrupt.
  taskENTER_CRITICAL();
  if (_driver1BlocksStart()) {
    taskEXIT_CRITICAL();
    return;
  }
#endif
  HAL_GPIO_WritePin(_enPort, _enPin, GPIO_PIN_RESET);
  if (_dualDriver) {
	HAL_GPIO_WritePin(_enPort2, _enPin2, GPIO_PIN_RESET);
  }
#if LC_DRIVER1_Y
  taskEXIT_CRITICAL();
#endif
}

void Stepper::disableMotor() {
  HAL_GPIO_WritePin(_enPort, _enPin, GPIO_PIN_SET);
  if (_dualDriver) {
	HAL_GPIO_WritePin(_enPort2, _enPin2, GPIO_PIN_SET);
  }
}

bool Stepper::_rearmDriverForResume() {
#if LC_GANTRY_STALLGUARD
  if (_driver1BlocksStart()) return false;
#endif
#if LC_Z_PROOF
  if (_axis == Z_AXIS) { ZProof_Abort(); return false; }
#endif
  if (!stepIsLow()) {
    _stepPort->BSRR = static_cast<uint32_t>(_stepPin) << 16u;
    if (_dualDriver) {
      _stepPort2->BSRR = static_cast<uint32_t>(_stepPin2) << 16u;
    }
    disableMotor();
    return false;
  }

  disableMotor();
  vTaskDelay(pdMS_TO_TICKS(MotionResumePolicy::kDriverDisablePulseMs));
  const bool disabled = enableOutputsDeassertedForDiagnostics();

  enableMotor();
  vTaskDelay(pdMS_TO_TICKS(MotionResumePolicy::kDriverPoweredSettleMs));
  const bool ready = disabled &&
      enableOutputsAssertedForDiagnostics() && stepIsLow();
  if (!ready) {
    disableMotor();
  }
  return ready;
}

void Stepper::pauseMove() {
  if (!_htim || _coordinatedReserved || _togglesRemaining == 0u) return;
#if LC_Z_PROOF
  // The one-shot proof cannot resume. Keep the current STEP phase and EN.
  if (_axis == Z_AXIS) { ZProof_Abort(); return; }
#endif
  HAL_TIM_Base_Stop_IT(_htim);
  bool completedWhilePausing = false;
  taskENTER_CRITICAL();
#if LC_GANTRY_STALLGUARD
  if (Driver1Y_Faulted()) {
    taskEXIT_CRITICAL();
    cancelMove();
    return;
  }
#endif
  if (_directMoveSnapshot.state == DirectMoveState::Running) {
    // Do not leave STEP asserted across a pause. A rising edge has already
    // moved the motor, so finish and account that pulse before resuming from
    // the retained command endpoint.
    if ((_togglesDone & 1u) != 0u && _togglesRemaining != 0u) {
      const int32_t logicalStep = static_cast<int32_t>(
          MotionUnitScale::logicalUnitsPerNativeStep());
      _pos += (_direction ? logicalStep : -logicalStep);
      ++_togglesDone;
      --_togglesRemaining;
      ++_directMoveSnapshot.pauseCleanupEdges;
      _stepPort->BSRR = static_cast<uint32_t>(_stepPin) << 16u;
      if (_dualDriver) {
        _stepPort2->BSRR = static_cast<uint32_t>(_stepPin2) << 16u;
      }
    }
    completedWhilePausing = _togglesRemaining == 0u;
    _directMoveSnapshot.state = completedWhilePausing
        ? DirectMoveState::Completed
        : DirectMoveState::Paused;
    _directMoveSnapshot.terminalReason = completedWhilePausing
        ? DirectMoveTerminalReason::Completed
        : DirectMoveTerminalReason::None;
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.emittedEdges =
        _directMoveEmittedOffset + _togglesDone;
    _directMoveSnapshot.limitSeen = _limitSeenThisMove;
  }
  taskEXIT_CRITICAL();
  if (completedWhilePausing) {
    xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
  }
}

Stepper::DirectMoveStartStatus Stepper::resumeMove() {
	if (!_htim) return DirectMoveStartStatus::Unavailable;
	if (_coordinatedReserved) return DirectMoveStartStatus::Busy;
	if (_togglesRemaining == 0u) return DirectMoveStartStatus::Immediate;
	const DirectMoveSnapshot paused = getLastDirectMoveSnapshot();
	if (paused.state != DirectMoveState::Paused) {
	  return DirectMoveStartStatus::Busy;
	}
	const MotionResumePolicy::RemainingMove remaining =
	    MotionResumePolicy::remainingMove(_pos, paused.targetPosition);
	if (!remaining.valid) {
	  taskENTER_CRITICAL();
	  _directMoveSnapshot.startStatus = DirectMoveStartStatus::InvalidRequest;
	  _directMoveSnapshot.state = DirectMoveState::Faulted;
	  _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::StartRejected;
	  _directMoveSnapshot.endPosition = _pos;
	  ++_directMoveSnapshot.resumeStartFailures;
	  taskEXIT_CRITICAL();
	  return DirectMoveStartStatus::InvalidRequest;
	}
	if (remaining.immediate) {
	  taskENTER_CRITICAL();
	  _togglesRemaining = _togglesDone = 0u;
	  _directMoveSnapshot.state = DirectMoveState::Completed;
	  _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::Completed;
	  _directMoveSnapshot.endPosition = _pos;
	  taskEXIT_CRITICAL();
	  xEventGroupSetBits(Orchestrator::getDoneEvents(), _doneBit);
	  return DirectMoveStartStatus::Immediate;
	}

	const uint32_t resumeHz = _lastFreqHz;
	const uint32_t resumeAccel = _lastAccel;
	const uint32_t resumeStartHz =
	    MotionResumePolicy::selectStartRateHz(resumeHz);
	if (!_rearmDriverForResume()) {
	  DirectStepperProfile::abort(_directProfileState);
	  taskENTER_CRITICAL();
	  _directMoveSnapshot = paused;
	  _directMoveSnapshot.startStatus = DirectMoveStartStatus::Unavailable;
	  _directMoveSnapshot.state = DirectMoveState::Faulted;
	  _directMoveSnapshot.terminalReason =
	      DirectMoveTerminalReason::StartRejected;
	  _directMoveSnapshot.endPosition = _pos;
	  ++_directMoveSnapshot.resumeCount;
	  _directMoveSnapshot.resumeStartRateHz = resumeStartHz;
	  ++_directMoveSnapshot.resumeStartFailures;
	  ++_directMoveSnapshot.resumeDriverRearmFailures;
	  taskEXIT_CRITICAL();
	  return DirectMoveStartStatus::Unavailable;
	}
	DirectStepperProfile::abort(_directProfileState);
	taskENTER_CRITICAL();
	_directMoveResumeSnapshot = paused;
	++_directMoveResumeSnapshot.resumeCount;
	_directMoveResumeSnapshot.resumeStartRateHz = resumeStartHz;
	++_directMoveResumeSnapshot.resumeDriverRearmCount;
	_directMoveResumePending = true;
	_togglesRemaining = _togglesDone = 0u;
	_accelToggles = _decelToggles = 0u;
	taskEXIT_CRITICAL();

	return _moveWithInitialRate(remaining.positive,
	                            remaining.magnitude,
	                            resumeHz,
	                            resumeAccel,
	                            resumeStartHz);
}

bool Stepper::stepIsLow() const {
  bool high = false;
  return _readCoordinatedStepHigh(high) && !high;
}

void Stepper::cancelMove() {
  // stop *and* clear all counts
  if (!_htim || _togglesRemaining == 0 || _coordinatedReserved) return;
  taskENTER_CRITICAL();
  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  if (stepperInstrumentationAxis(_axis)) {
    StepperIsrInstrumentation::markAborted(_isrInstrumentation);
  }
  #endif
  _directMoveSnapshot.state = DirectMoveState::Canceled;
  _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::Canceled;
  _directMoveSnapshot.endPosition = _pos;
  _directMoveSnapshot.emittedEdges =
      _directMoveEmittedOffset + _togglesDone;
  _directMoveSnapshot.limitSeen = _limitSeenThisMove;
  _togglesRemaining = 0;
  _inSoftStop = false;
  DirectStepperProfile::abort(_directProfileState);
  taskEXIT_CRITICAL();
  if (_usesHardwareLimitDebounce()) {
    MotionLimitDebounceTimer::cancel(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y);
  }
}

void Stepper::_stepTick() {
#if LC_Z_PROOF || LC_GANTRY_STALLGUARD
  if ((_axis == Z_AXIS
#if LC_SIX_DRIVER_UART
       || _axis == P_AXIS || _axis == R_AXIS
#endif
      ) && Driver1Y_Faulted()) {
    Driver1Y::stopDirectIfBlocked(true, _directMoveSnapshot, _pos, _directMoveEmittedOffset + _togglesDone,
        [&] { stop(); }, [] {}, [&] {
            BaseType_t woken = pdFALSE;
            xEventGroupSetBitsFromISR(Orchestrator::getDoneEvents(), _doneBit, &woken);
            portYIELD_FROM_ISR(woken);
        });
    return;
  }
#endif
#if LC_DRIVER1_Y
  const bool xy = _axis == X_AXIS || _axis == Y_AXIS;
  if (xy && Driver1Y::stopDirectIfBlocked(!Driver1Y_Ready(),
          _directMoveSnapshot, _pos, _directMoveEmittedOffset + _togglesDone,
          [&] { stop(); }, [&] { _writeCoordinatedStep(false); }, [&] {
              if (_axis == Y_AXIS)
                  Driver1Y_RecordStoppedEdges(DRIVER1_DIRECT_Y, 0, _directMoveSnapshot.emittedEdges);
#if LC_DUAL_X
              else if (_axis == X_AXIS)
                  Driver1Y_RecordStoppedEdges(DRIVER_DIRECT_X, _directMoveSnapshot.emittedEdges, 0);
#endif
              BaseType_t woken = pdFALSE;
              xEventGroupSetBitsFromISR(Orchestrator::getDoneEvents(), _doneBit, &woken);
              portYIELD_FROM_ISR(woken);
          })) return;
#endif
  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  const bool instrumentThisAxis = stepperInstrumentationAxis(_axis);
  const uint32_t instrumentationEntryCycle = instrumentThisAxis ? stepperCycleNow() : 0u;
  #endif

  if (_togglesRemaining != 0u) {
    const bool asserted = _isLimitAsserted();
#if LC_SIX_DRIVER_UART
    if ((_axis == P_AXIS || _axis == R_AXIS) && _homeSequenceActive) _regHome.sample(asserted);
#endif
    if (_usesHardwareLimitDebounce()) {
      if (_limitDebounceIgnoreUntilRelease) {
        _observeLimitLevelFromIsr(asserted, stepperCycleNow());
      }
    } else if (asserted ||
        _limitDebounceState.phase == MotionLimitDebouncePolicy::Phase::Pending ||
        _limitDebounceIgnoreUntilRelease) {
      #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
      const uint32_t limitCycle = instrumentThisAxis
          ? instrumentationEntryCycle
          : stepperCycleNow();
      #else
      const uint32_t limitCycle = stepperCycleNow();
      #endif
      _observeLimitLevelFromIsr(asserted, limitCycle);
    }
    if (_takeConfirmedLimitFromIsr() && _stopForConfirmedLimitFromIsr()) {
      return;
    }
  }

  uint32_t done = _togglesDone;
  uint32_t rem  = _togglesRemaining;

  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  const StepperIsrInstrumentation::Phase instrumentationPhase =
      StepperIsrInstrumentation::classifyPhase(
          done, rem, _totalToggles, _accelToggles, _decelToggles);
  #endif

  if (rem == 0) {
    // complete
    if (_directProfileState.selected && _directProfileState.active) {
      (void)DirectStepperProfile::finish(_directProfileState);
    }
    HAL_TIM_Base_Stop_IT(_htim);
    _directMoveSnapshot.state = DirectMoveState::Completed;
    _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::Completed;
    _directMoveSnapshot.endPosition = _pos;
    _directMoveSnapshot.emittedEdges =
        _directMoveEmittedOffset + _totalToggles;
    _directMoveSnapshot.limitSeen = _limitSeenThisMove;
    if (_usesHardwareLimitDebounce()) {
      MotionLimitDebounceTimer::cancel(
          _axis == X_AXIS
              ? MotionLimitDebounceTimer::Axis::X
              : MotionLimitDebounceTimer::Axis::Y);
    }

    // signal orchestrator
    BaseType_t woken = pdFALSE;
    xEventGroupSetBitsFromISR(
      Orchestrator::getDoneEvents(),
      _doneBit,
      &woken
    );
    portYIELD_FROM_ISR(woken);
    #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
    if (instrumentThisAxis) {
      const uint32_t exitCycle = stepperCycleNow();
      const bool updatePending =
          (__HAL_TIM_GET_FLAG(_htim, TIM_FLAG_UPDATE) != RESET);
      StepperIsrInstrumentation::recordSample(
          _isrInstrumentation,
          instrumentationPhase,
          instrumentationEntryCycle,
          exitCycle,
          updatePending,
          false,
          true);
    }
    #endif
    return;
  }

  auto ease01 = [&](float t)->float {
	    return StepperProfileMath::ease01(static_cast<StepperProfileMath::Profile>(_profile), t);
	  };

  // choose period
  int32_t arr;
  if (_directProfileState.selected && _directProfileState.active) {
    DirectStepperProfile::Sample sample{};
    if (!DirectStepperProfile::nextSample(
            _directProfileState, done, rem, sample)) {
#if LC_Z_PROOF
      if (_axis == Z_AXIS) { ZProof_Abort(); return; }
#endif
      // A corrupt cursor must not emit an edge using untrusted timing. If the
      // prior callback raised STEP, finish that pulse low and account it once
      // before failing the move closed.
      if ((done & 1u) != 0u) {
        const int32_t logicalStep = static_cast<int32_t>(
            MotionUnitScale::logicalUnitsPerNativeStep());
        _pos += (_direction ? logicalStep : -logicalStep);
      }
      _directMoveSnapshot.state = DirectMoveState::Faulted;
      _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::ProfileFault;
      _directMoveSnapshot.endPosition = _pos;
      _directMoveSnapshot.emittedEdges = _directMoveEmittedOffset + done +
          ((done & 1u) != 0u ? 1u : 0u);
      _directMoveSnapshot.limitSeen = _limitSeenThisMove;
      stop();
#if LC_GANTRY_STALLGUARD
      if (_axis != Z_AXIS || !Driver1Y_Faulted())
#endif
        _stepPort->BSRR = static_cast<uint32_t>(_stepPin) << 16u;
      if (_dualDriver) {
        _stepPort2->BSRR = static_cast<uint32_t>(_stepPin2) << 16u;
      }
      BaseType_t woken = pdFALSE;
      xEventGroupSetBitsFromISR(
          Orchestrator::getDoneEvents(), _doneBit, &woken);
      portYIELD_FROM_ISR(woken);
      return;
    }
    arr = static_cast<int32_t>(sample.arr);
  }
  else if (done < _accelToggles) {
    float t    = float(done) / float(_accelToggles);    // 0…1
    float e    = ease01(t);
    arr        = _startARR + int32_t((float(_targetARR) - float(_startARR)) * e);
  }
  else if (done > (_totalToggles - _decelToggles)) {
    uint32_t d = done - (_totalToggles - _decelToggles);
    float t    = float(d) / float(_decelToggles);       // 0…1
    float e    = ease01(t);
    arr        = _targetARR + int32_t((float(_startARR) - float(_targetARR)) * e);
  }
  else {
    arr = _targetARR;
  }

  // update timer period
  __HAL_TIM_SET_AUTORELOAD(_htim, uint32_t(arr));

  // toggle STEP
#if LC_GANTRY_STALLGUARD
  // A Z falling edge also moves the carriage. Serialize the last DIAG
  // observation and GPIO write, then let the next tick retire a blocked move.
  const uint32_t mask = __get_PRIMASK();
  __disable_irq();
  if (!Driver1Y_Ready()) {
    __set_PRIMASK(mask);
    return;
  }
#endif
#if LC_Z_PROOF
  if (_axis == Z_AXIS) {
    if (!ZProof_Edge()) return;
  } else
#endif
  HAL_GPIO_TogglePin(_stepPort, _stepPin);
  if (_dualDriver) {
    HAL_GPIO_TogglePin(_stepPort2, _stepPin2);
  }
#if LC_GANTRY_STALLGUARD
  __set_PRIMASK(mask);
#endif
//  HAL_GPIO_TogglePin(GPIOA, GPIO_PIN_13);

  --_togglesRemaining;
  ++_togglesDone;
#if LC_SIX_DRIVER_UART
  if (_axis == P_AXIS || _axis == R_AXIS) ++_regulatorStepEdges;
#endif

  // every two toggles = one full step
  if ((_togglesDone & 1) == 0) {
    const int32_t logicalStep = static_cast<int32_t>(
        MotionUnitScale::logicalUnitsPerNativeStep());
    _pos += (_direction ? logicalStep : -logicalStep);
  }

  #if (LC_STEPPER_ISR_INSTRUMENTATION_ENABLE != 0)
  if (instrumentThisAxis) {
    const uint32_t exitCycle = stepperCycleNow();
    const bool updatePending =
        (__HAL_TIM_GET_FLAG(_htim, TIM_FLAG_UPDATE) != RESET);
    StepperIsrInstrumentation::recordSample(
        _isrInstrumentation,
        instrumentationPhase,
        instrumentationEntryCycle,
        exitCycle,
        updatePending,
        ((_togglesDone & 1u) == 0u),
        false);
  }
  #endif
}

// dispatch timer IRQ to correct axis
void Stepper::dispatch(TIM_HandleTypeDef* htim) {
  if (Gantry::dispatchCoordinatedTimerFromIsr(htim)) {
    return;
  }
  for (int i = 0; i < NUM_AXES; ++i) {
    Stepper* s = _axes[i];
    if (s && s->_htim == htim) {
      s->_stepTick();
      break;
    }
  }
}

// Call this once (e.g. in MX_STEPPERx_Init) before using attachLimitSwitch()
void Stepper::configureLimitPin(GPIO_TypeDef* port, uint16_t pin) {
  // 1) Enable GPIO port & SYSCFG clocks
  __HAL_RCC_GPIOG_CLK_ENABLE();
  __HAL_RCC_SYSCFG_CLK_ENABLE();

  // 2) Configure PG6 as input with pull-up
  GPIO_InitTypeDef gi = {};
  gi.Pin  = pin;
  gi.Mode = GPIO_MODE_IT_RISING;     // interrupt on active-low press
  gi.Pull = GPIO_PULLUP;
  HAL_GPIO_Init(port, &gi);

  // 3) Route PG6 to EXTI6 via SYSCFG
  //    EXTI6 is in EXTICR[1] (lines 4-7)
  uint32_t idx = 6 - 4;               // line offset within EXTICR[1]
  uint32_t shift = (idx & 3) * 4;
  SYSCFG->EXTICR[1] = (SYSCFG->EXTICR[1] & ~(0xF << shift))
                    | (0x6 /* port G */ << shift);

  // 4) Enable & prioritize the EXTI9_5_IRQn
  HAL_NVIC_SetPriority(EXTI9_5_IRQn, 5, 0);
  HAL_NVIC_EnableIRQ(EXTI9_5_IRQn);
}


void Stepper::attachLimitSwitch(GPIO_TypeDef* port,
                                uint16_t      pin,
                                bool          activeHigh,
                                StepperLimitPolicy::PullMode pullMode)
{
  _limPort = port;
  _limPin  = pin;
  _limitActiveHigh = activeHigh;
  _limitPull = static_cast<uint32_t>(StepperLimitPolicy::resolvePullMode(pullMode, activeHigh));
  const uint64_t debounceCycles =
      (static_cast<uint64_t>(SystemCoreClock) *
       MotionLimitDebouncePolicy::kDebounceMs + 999u) / 1000u;
  _limitDebounceTimebaseValid = stepperCycleCounterReady() &&
      debounceCycles != 0u &&
      debounceCycles <= std::numeric_limits<uint32_t>::max();
  _limitDebounceCycles = _limitDebounceTimebaseValid
      ? static_cast<uint32_t>(debounceCycles)
      : 0u;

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

  // 1) Configure GPIO as EXTI with correct edge + pull
  GPIO_InitTypeDef gi{};
  gi.Pin   = pin;
  gi.Mode  = _usesHardwareLimitDebounce()
      ? GPIO_MODE_IT_RISING_FALLING
      : (activeHigh ? GPIO_MODE_IT_RISING : GPIO_MODE_IT_FALLING);
  gi.Pull  = _limitPull;
  gi.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(port, &gi);

  // 2) Program SYSCFG EXTICR for the correct port/line
  const int line   = pin_number_from_mask(pin);   // 0..15
  const int reg    = line / 4;                    // 0..3
  const int shift  = (line % 4) * 4;
  uint32_t val     = SYSCFG->EXTICR[reg];
  val &= ~(0xFu << shift);
  val |= (uint32_t)port_code(port) << shift;
  SYSCFG->EXTICR[reg] = val;

  // 3) Pick and enable the right NVIC IRQ for this EXTI line group
  _extiLine = (uint8_t)line;
  if      (line <= 4)      _extiIRQn = (IRQn_Type)(EXTI0_IRQn + line);
  else if (line <= 9)      _extiIRQn = EXTI9_5_IRQn;
  else                     _extiIRQn = EXTI15_10_IRQn;

  // Match the step-timer interrupt priority. EXTI9_5 has a lower IRQ number
  // than TIM2/TIM7, so a pending physical limit can run at the next exception
  // boundary instead of being perpetually outranked by saturated step timers.
  // Priority 5 remains FreeRTOS FromISR-safe for this project.
  HAL_NVIC_SetPriority(_extiIRQn, 5, 0);
  __HAL_GPIO_EXTI_CLEAR_FLAG(pin);

  // 4) X/Y use independent TIM5 compare channels. Z/P/R retain the existing
  // one-shot FreeRTOS timer path.
  if (_usesHardwareLimitDebounce()) {
    (void)MotionLimitDebounceTimer::attach(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y,
        port,
        pin,
        activeHigh);
  } else {
    _debounceTimer = xTimerCreate(
      "LmtDbnc",
      stepperMsToAtLeast1Tick(MotionLimitDebouncePolicy::kDebounceMs),
      pdFALSE,
      this,
      Stepper::_debounceTimerCb
    );
    if (_debounceTimer == nullptr) {
      Logger::instance()->log("[Stepper %d] debounce timer create failed\r\n", (int)_axis);
    }
  }
  HAL_NVIC_EnableIRQ(_extiIRQn);
}

#if defined(__GNUC__) && !defined(UNIT_TEST)
__attribute__((optimize("O2"), hot))
#endif
void Stepper::_observeLimitLevelFromIsr(bool asserted, uint32_t nowCycle)
{
  if (_limitDebounceIgnoreUntilRelease) {
    if (asserted) {
      _limitReleasePending = false;
      _limitReleaseStartCycle = 0u;
      return;
    }
    if (!_limitDebounceTimebaseValid || _limitDebounceCycles == 0u) {
      return;
    }
    if (!_limitReleasePending) {
      _limitReleasePending = true;
      _limitReleaseStartCycle = nowCycle;
      return;
    }
    if (static_cast<uint32_t>(nowCycle - _limitReleaseStartCycle) <
        _limitDebounceCycles) {
      return;
    }
    _limitDebounceIgnoreUntilRelease = false;
    _limitReleasePending = false;
    _limitReleaseStartCycle = 0u;
    MotionLimitDebouncePolicy::resetTransient(_limitDebounceState);
    return;
  }

  // Moving X/Y assertions are owned exclusively by EXTI + TIM5. Motion-timer
  // sampling remains release-only so it cannot create or advance a candidate.
  if (_usesHardwareLimitDebounce()) {
    return;
  }

  const MotionLimitDebouncePolicy::Decision decision =
      MotionLimitDebouncePolicy::observe(
          _limitDebounceState,
          asserted,
          nowCycle,
          _limitDebounceCycles,
          _limitDebounceTimebaseValid);
  if (decision == MotionLimitDebouncePolicy::Decision::Rejected) {
    _limitDroppedAfterLatch = true;
    if (_limitDropCount != std::numeric_limits<uint32_t>::max()) {
      ++_limitDropCount;
    }
  } else if (decision == MotionLimitDebouncePolicy::Decision::Confirmed) {
    _limitSeenThisMove = true;
    if (_limitHitCount != std::numeric_limits<uint32_t>::max()) {
      ++_limitHitCount;
    }
  }
}

void Stepper::_observeLimitLevelFromTask(bool asserted, uint32_t nowCycle)
{
  taskENTER_CRITICAL();
  _observeLimitLevelFromIsr(asserted, nowCycle);
  taskEXIT_CRITICAL();
}

#if defined(__GNUC__) && !defined(UNIT_TEST)
__attribute__((optimize("O2"), hot))
#endif
bool Stepper::_takeConfirmedLimitFromIsr()
{
  if (_limitHandledThisMove) {
    return false;
  }
  if (_usesHardwareLimitDebounce()) {
    const bool confirmed = MotionLimitDebounceTimer::takeConfirmedFromIsr(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y,
        _moveGeneration,
        _pos);
    if (!confirmed) {
      return false;
    }
    _limitSeenThisMove = true;
    if (_limitHitCount != std::numeric_limits<uint32_t>::max()) {
      ++_limitHitCount;
    }
  } else if (_limitDebounceState.phase !=
             MotionLimitDebouncePolicy::Phase::Confirmed) {
    return false;
  }
  _limitHandledThisMove = true;
  _limitDebounceIgnoreUntilRelease = true;
  _limitReleasePending = false;
  _limitReleaseStartCycle = 0u;
  return true;
}

bool Stepper::_stopForConfirmedLimitFromIsr()
{
#if LC_Z_PROOF
  if (_axis == Z_AXIS) { ZProof_Abort(); return true; }
#endif
  if (_togglesRemaining == 0u) {
    return false;
  }
  // If the previous callback raised STEP, this callback is the safe falling
  // edge. Account the completed pulse before stop() clears the toggle state.
  if ((_togglesDone & 1u) != 0u) {
    const int32_t logicalStep = static_cast<int32_t>(
        MotionUnitScale::logicalUnitsPerNativeStep());
    _pos += (_direction ? logicalStep : -logicalStep);
  }
  _directMoveSnapshot.state = DirectMoveState::LimitAborted;
  _directMoveSnapshot.terminalReason = DirectMoveTerminalReason::LimitAborted;
  _directMoveSnapshot.endPosition = _pos;
  _directMoveSnapshot.emittedEdges =
      _directMoveEmittedOffset + _togglesDone +
      ((_togglesDone & 1u) != 0u ? 1u : 0u);
  _directMoveSnapshot.limitSeen = true;
#if LC_SIX_DRIVER_UART
  // The limit handler below also forces a high STEP output low.
  if ((_axis == P_AXIS || _axis == R_AXIS) && !stepIsLow()) ++_regulatorStepEdges;
#endif
  if (_usesHardwareLimitDebounce()) {
    MotionLimitDebounceTimer::recordStopPositionFromIsr(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y,
        _pos);
  }
  stop();
#if LC_GANTRY_STALLGUARD
  if (_axis != Z_AXIS || !Driver1Y_Faulted())
#endif
    _stepPort->BSRR = static_cast<uint32_t>(_stepPin) << 16u;
  if (_dualDriver) {
    _stepPort2->BSRR = static_cast<uint32_t>(_stepPin2) << 16u;
  }
  BaseType_t woken = pdFALSE;
  xEventGroupSetBitsFromISR(Orchestrator::getDoneEvents(), _doneBit, &woken);
  portYIELD_FROM_ISR(woken);
  return true;
}

// This should be called from your HAL_GPIO_EXTI_Callback in main.c:
void Stepper::_onRawLimitInterruptFromIsr()
{
  if (!stepper_rtos_running()) {
    __HAL_GPIO_EXTI_CLEAR_FLAG(_limPin);
    return;
  }

  if (_usesHardwareLimitDebounce()) {
    const bool asserted = _isLimitAsserted();
    if (_limitDebounceIgnoreUntilRelease) {
      _observeLimitLevelFromIsr(asserted, stepperCycleNow());
      return;
    }
    const bool moving = _togglesRemaining != 0u ||
        (_coordinatedReserved && _targetPos != _pos);
#if LC_GANTRY_TIMING
    if (asserted && moving && _direction == _homeTowardLimitDir && !_limitHandledThisMove &&
        _homeDiagnosticSnapshot.phase == HomeDiagnosticSnapshot::Phase::FineSeek)
      _homeDiagnosticSnapshot.fine.assertion(_moveGeneration, _pos);
#endif
    MotionLimitDebounceTimer::onExtiFromIsr(
        _axis == X_AXIS
            ? MotionLimitDebounceTimer::Axis::X
            : MotionLimitDebounceTimer::Axis::Y,
        _moveGeneration,
        _pos,
        moving && _direction == _homeTowardLimitDir &&
            !_limitHandledThisMove);
    return;
  }

  BaseType_t woken = pdFALSE;
  _maskExtiLineFromIsr();
  __HAL_GPIO_EXTI_CLEAR_FLAG(_limPin);

  const bool pressed = _isLimitAsserted();
  if (pressed ||
      _limitDebounceState.phase == MotionLimitDebouncePolicy::Phase::Pending ||
      _limitDebounceIgnoreUntilRelease) {
    _observeLimitLevelFromIsr(pressed, stepperCycleNow());
  }

  BaseType_t timerRc = pdFAIL;
  if (_debounceTimer != nullptr) {
    _debounceArmedGeneration = _moveGeneration;
    timerRc = xTimerStartFromISR(_debounceTimer, &woken);
  }

  const auto armAction = ExtiDebounce::decideArmAction(
      true,
      _debounceTimer != nullptr,
      timerRc == pdPASS);
  if (armAction == ExtiDebounce::ArmAction::Armed) {
    portYIELD_FROM_ISR(woken);
    return;
  }

  _debounceArmedGeneration = 0u;
  __HAL_GPIO_EXTI_CLEAR_FLAG(_limPin);
  _unmaskExtiLineFromIsr();
  portYIELD_FROM_ISR(woken);
}

// Your public handler once debounce confirms it’s really pressed
//------------------------------------------------------------------------------
// Static dispatcher from HAL’s EXTI callback — call this in main.c:
void Stepper::handleExtiFromIsr(uint16_t pin)
{
  for (int i = 0; i < NUM_AXES; ++i) {
	Stepper* s = _axes[i];
	if (s && s->_limPin == pin) {
	  s->_onRawLimitInterruptFromIsr();
	  break;
	}
  }
}

void Stepper::_maskExtiLineFromIsr()
{
  const uint32_t mask = ExtiDebounce::lineMask(_extiLine);
  if (mask != 0u) {
    EXTI->IMR &= ~mask;
  }
}

void Stepper::_unmaskExtiLineFromIsr()
{
  const uint32_t mask = ExtiDebounce::lineMask(_extiLine);
  if (mask != 0u) {
    EXTI->IMR |= mask;
  }
}

void Stepper::_unmaskExtiLine()
{
  taskENTER_CRITICAL();
  _unmaskExtiLineFromIsr();
  taskEXIT_CRITICAL();
}

void Stepper::_debounceTimerCb(TimerHandle_t timer)
{
  auto* self = static_cast<Stepper*>(pvTimerGetTimerID(timer));
  if (self == nullptr) {
    return;
  }

  __HAL_GPIO_EXTI_CLEAR_FLAG(self->_limPin);
  self->_unmaskExtiLine();
  const uint32_t armedGeneration = self->_debounceArmedGeneration;
  self->_debounceArmedGeneration = 0u;
  if (!StepperLimitPolicy::shouldApplyDebounceCallback(armedGeneration, self->_moveGeneration)) {
    return;
  }
  const bool pressed = self->_isLimitAsserted();
  if (pressed ||
      self->_limitDebounceState.phase == MotionLimitDebouncePolicy::Phase::Pending ||
      self->_limitDebounceIgnoreUntilRelease) {
    self->_observeLimitLevelFromTask(pressed, stepperCycleNow());
  }
}


// =============================================================================
//  C‐API wrappers: one set per motor
// =============================================================================

extern TIM_HandleTypeDef htim2;
extern TIM_HandleTypeDef htim7;
extern TIM_HandleTypeDef htim10;
extern TIM_HandleTypeDef htim13;
extern TIM_HandleTypeDef htim14;
#if (LC_PRESSURE_PORTS > 1)
extern TIM_HandleTypeDef htim14;
#endif

extern "C" void MX_STEPPERX_Init(void) {
  static Stepper s1;
#if (LC_PRESSURE_PORTS > 1)
  bool invertDir = false;
  bool homeDir = false;
#else
  bool invertDir = true;
  bool homeDir = false;
#endif
  s1.begin(Stepper::X_AXIS,
		   &htim2,
           GPIOF, GPIO_PIN_11,    // STEP
           GPIOG, GPIO_PIN_3,    // DIR
           GPIOG, GPIO_PIN_5,  // ENABLE

		   BIT_STEPPER1_DONE,	// Stop-bit
		   0,					// Prescaler
		   invertDir,				// Invert direction
		   homeDir);				// Home direction
  s1.attachLimitSwitch(GPIOG, GPIO_PIN_6);
#if LC_DRIVER1_Y
  s1.setHomeGuardSteps(65000u);
#endif
  s1.addDriver(GPIOG, GPIO_PIN_4,    // STEP
               GPIOC, GPIO_PIN_1,    // DIR
               GPIOA, GPIO_PIN_0);  // ENABLE
}

extern "C" void MX_STEPPERY_Init(void) {
  static Stepper s2;
#if (LC_PRESSURE_PORTS > 1)
  bool invertDir = true;
  bool homeDir = false;
#else
  bool invertDir = false;
  bool homeDir = true;
#endif
  s2.begin(Stepper::Y_AXIS,
		   &htim7,
           GPIOG, GPIO_PIN_0,    // STEP
           GPIOG, GPIO_PIN_1,    // DIR
           GPIOF, GPIO_PIN_15,  // ENABLE
		   BIT_STEPPER2_DONE,	// Stop-bit
		   0,					// Prescaler
		   invertDir,			// Invert direction
		   homeDir);			// Home direction
  s2.attachLimitSwitch(GPIOG, GPIO_PIN_9);
#if LC_DRIVER1_Y
  s2.setHomeGuardSteps(65000u);
#endif
}

extern "C" void MX_STEPPERZ_Init(void) {
  static Stepper s3;
  s3.begin(Stepper::Z_AXIS,
		   &htim10,
           GPIOF, GPIO_PIN_13,   // STEP
           GPIOF, GPIO_PIN_12,   // DIR
           GPIOF, GPIO_PIN_14,  // ENABLE
		   BIT_STEPPER3_DONE,	// Stop-bit
		   1,					// Prescaler - TIM10 uses APB2 which is twice as fast as APB1
		   true,				// Invert direction
		   false);				// Home direction
  s3.attachLimitSwitch(GPIOG,
                       GPIO_PIN_10,
                       true,
                       StepperLimitPolicy::PullMode::None);
  s3.setMaxSpeedHz(60000);
}

extern "C" void MX_STEPPERP_Init(void) {
	  static Stepper s4;
#if (LC_PRESSURE_PORTS > 1)
	  bool invertDir = false;
	  bool homeDir = false;
#else
	  bool invertDir = true;
	  bool homeDir = false;
#endif
	  s4.begin(Stepper::P_AXIS,
			   &htim13,
	           GPIOF, GPIO_PIN_9,    // STEP
	           GPIOF, GPIO_PIN_10,    // DIR
	           GPIOG, GPIO_PIN_2,  // ENABLE
			   BIT_STEPPER4_DONE,	// Stop-bit
			   0,					// Prescaler
			   invertDir,				// Invert direction
			   homeDir);				// Home direction
	  s4.attachLimitSwitch(GPIOG, GPIO_PIN_11);
	}
#if (LC_PRESSURE_PORTS > 1)
extern "C" void MX_STEPPERR_Init(void) {
  static Stepper s5;
  s5.begin(Stepper::R_AXIS,
		   &htim14,
           GPIOC, GPIO_PIN_13,    // STEP
           GPIOF, GPIO_PIN_0,    // DIR
           GPIOF, GPIO_PIN_1,  // ENABLE
		   BIT_STEPPER5_DONE,	// Stop-bit
		   0,					// Prescaler
		   false,				// Invert direction
		   false);				// Home direction
  s5.attachLimitSwitch(GPIOG, GPIO_PIN_12);
}
#endif

extern "C" void MX_STEPPERX_Move(uint8_t d,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperX()->move(d, steps, freq, accelSteps);}
extern "C" void MX_STEPPERY_Move(uint8_t d,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperY()->move(d, steps, freq, accelSteps);}
extern "C" void MX_STEPPERZ_Move(uint8_t d,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperZ()->move(d, steps, freq, accelSteps);}
extern "C" void MX_STEPPERP_Move(uint8_t d,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperP()->move(d, steps, freq, accelSteps);}
#if (LC_PRESSURE_PORTS > 1)
extern "C" void MX_STEPPERR_Move(uint8_t d,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperR()->move(d, steps, freq, accelSteps);}
#endif

extern "C" void MX_STEPPERX_MoveTo(uint8_t s,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperX()->moveTo(s, steps, freq, accelSteps);}
extern "C" void MX_STEPPERY_MoveTo(uint8_t s,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperY()->moveTo(s, steps, freq, accelSteps);}
extern "C" void MX_STEPPERZ_MoveTo(uint8_t s,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperZ()->moveTo(s, steps, freq, accelSteps);}
extern "C" void MX_STEPPERP_MoveTo(uint8_t s,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperP()->moveTo(s, steps, freq, accelSteps);}
#if (LC_PRESSURE_PORTS > 1)
extern "C" void MX_STEPPERR_MoveTo(uint8_t s,uint32_t steps,uint32_t freq,uint32_t accelSteps) {Stepper::stepperR()->moveTo(s, steps, freq, accelSteps);}
#endif

extern "C" void MX_STEPPERX_Home(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {Stepper::stepperX()->home(fastHz, slowHz, backoffSteps);}
extern "C" void MX_STEPPERY_Home(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {Stepper::stepperY()->home(fastHz, slowHz, backoffSteps);}
extern "C" void MX_STEPPERZ_Home(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {Stepper::stepperZ()->home(fastHz, slowHz, backoffSteps);}
extern "C" void MX_STEPPERP_Home(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {Stepper::stepperP()->home(fastHz, slowHz, backoffSteps);}
#if (LC_PRESSURE_PORTS > 1)
extern "C" void MX_STEPPERR_Home(uint32_t fastHz, uint32_t slowHz, uint32_t backoffSteps) {Stepper::stepperR()->home(fastHz, slowHz, backoffSteps);}
#endif

extern uint8_t MX_STEPPERX_IsBusy(void){ return Stepper::stepperX()->isBusy(); }
extern uint8_t MX_STEPPERY_IsBusy(void){ return Stepper::stepperY()->isBusy(); }
extern uint8_t MX_STEPPERZ_IsBusy(void){ return Stepper::stepperZ()->isBusy(); }
extern uint8_t MX_STEPPERP_IsBusy(void){ return Stepper::stepperP()->isBusy(); }
#if (LC_PRESSURE_PORTS > 1)
extern uint8_t MX_STEPPERR_IsBusy(void){ return Stepper::stepperR()->isBusy(); }
#endif

extern "C" void MX_STEPPERX_Stop(void)  { Stepper::stepperX()->stop(); }
extern "C" void MX_STEPPERY_Stop(void)  { Stepper::stepperY()->stop(); }
extern "C" void MX_STEPPERZ_Stop(void)  { Stepper::stepperZ()->stop(); }
extern "C" void MX_STEPPERP_Stop(void)  { Stepper::stepperP()->stop(); }
#if (LC_PRESSURE_PORTS > 1)
extern "C" void MX_STEPPERR_Stop(void)  { Stepper::stepperR()->stop(); }
#endif

extern "C" int32_t MX_STEPPERX_GetPos(){ return Stepper::stepperX()->getPosition(); }
extern "C" int32_t MX_STEPPERY_GetPos(){ return Stepper::stepperY()->getPosition(); }
extern "C" int32_t MX_STEPPERZ_GetPos(){ return Stepper::stepperZ()->getPosition(); }
extern "C" int32_t MX_STEPPERP_GetPos(){ return Stepper::stepperP()->getPosition(); }
#if (LC_PRESSURE_PORTS > 1)
extern "C" int32_t MX_STEPPERR_GetPos(){ return Stepper::stepperR()->getPosition(); }
#endif

extern "C" void MX_DISPATCH(TIM_HandleTypeDef* htim) {
	Stepper::dispatch(htim);
}

extern "C" void MX_ATTACH_LIMIT(uint16_t GPIO_Pin){
	Stepper::handleExtiFromIsr(GPIO_Pin);
}
