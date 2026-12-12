/*
 * Gantry.cpp
 *
 *  Created on: Jun 18, 2025
 *      Author: conar
 */

#include "Gantry.h"
#include "Driver1Y.h"
#if LC_DRIVER1_Y
#include "Driver1YPolicy.h"
#endif
#include "CoordinatedDoneSignal.h"
#include "MotionLimitDebounceTimer.h"
#include "MotionResumePolicy.h"
#include "Stepper.h"
#include "MotionUnitScale.h"
#include "Orchestrator.h"
#include "TMC2208Configuration.h"
#include "cmsis_os.h"      // for osDelay
#include "task.h"
#include <algorithm>       // for std::max
#include <cmath>           // for std::abs
#include <limits>
#include <utility>   // <-- for std::pair

// the three C APIs you already have for your steppers:
extern "C" void MX_STEPPERX_Init(void);
extern "C" void MX_STEPPERY_Init(void);
extern "C" void MX_STEPPERZ_Init(void);

extern "C" void MX_STEPPERX_Move(uint8_t dir, uint32_t steps, uint32_t freqHz,uint32_t accelSteps);
extern "C" void MX_STEPPERY_Move(uint8_t dir, uint32_t steps, uint32_t freqHz,uint32_t accelSteps);
extern "C" void MX_STEPPERZ_Move(uint8_t dir, uint32_t steps, uint32_t freqHz,uint32_t accelSteps);

extern "C" uint8_t MX_STEPPERX_IsBusy(void);
extern "C" uint8_t MX_STEPPERY_IsBusy(void);
extern "C" uint8_t MX_STEPPERZ_IsBusy(void);

extern "C" int32_t MX_STEPPERX_GetPos(void);
extern "C" int32_t MX_STEPPERY_GetPos(void);
extern "C" int32_t MX_STEPPERZ_GetPos(void);

extern TIM_HandleTypeDef htim2;
extern TIM_HandleTypeDef htim7;

#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
extern "C" {
volatile uint8_t g_lcCoordinatedTim2IrqTimingArmed = 0u;
volatile uint8_t g_lcCoordinatedTim2IrqEntryValid = 0u;
volatile uint8_t g_lcCoordinatedTim2IrqEntryTimerValid = 0u;
volatile uint32_t g_lcCoordinatedTim2IrqEntryCycle = 0u;
volatile uint32_t g_lcCoordinatedTim2IrqEntryTimerCount = 0u;
volatile uint32_t g_lcCoordinatedTim2IrqEntryTimerArr = 0u;
}
#endif

namespace {

constexpr EventBits_t kXyDoneBits = BIT_STEPPER1_DONE | BIT_STEPPER2_DONE;
CoordinatedDoneSignal xyDone;

#if defined(__GNUC__) && !defined(UNIT_TEST)
#define LC_COORDINATED_HW_OPTIMIZED __attribute__((optimize("O2"), hot))
#define LC_COORDINATED_HW_ALWAYS_INLINE \
  inline __attribute__((always_inline, optimize("O2")))
#else
#define LC_COORDINATED_HW_OPTIMIZED
#define LC_COORDINATED_HW_ALWAYS_INLINE inline
#endif

bool gantryIsApb2Timer(TIM_TypeDef* instance) {
  return instance == TIM1 || instance == TIM8 || instance == TIM9 ||
         instance == TIM10 || instance == TIM11;
}

uint32_t gantryTimerInputHz(TIM_HandleTypeDef* timer, uint16_t prescaler) {
  RCC_ClkInitTypeDef clocks{};
  uint32_t flashLatency = 0u;
  HAL_RCC_GetClockConfig(&clocks, &flashLatency);
  const bool apb2 = gantryIsApb2Timer(timer->Instance);
  const uint32_t pclk = apb2 ? HAL_RCC_GetPCLK2Freq() : HAL_RCC_GetPCLK1Freq();
  const bool doubled = apb2
      ? clocks.APB2CLKDivider != RCC_HCLK_DIV1
      : clocks.APB1CLKDivider != RCC_HCLK_DIV1;
  return (doubled ? pclk * 2u : pclk) / (static_cast<uint32_t>(prescaler) + 1u);
}

uint32_t gantryTimerMaxArr(TIM_HandleTypeDef* timer) {
  return (timer->Instance == TIM2 || timer->Instance == TIM5)
      ? std::numeric_limits<uint32_t>::max()
      : 0xFFFFu;
}

LC_COORDINATED_HW_ALWAYS_INLINE
uint32_t gantryCycleNow() {
  return DWT->CYCCNT;
}

LC_COORDINATED_HW_ALWAYS_INLINE
CoordinatedXyIsrInstrumentation::Phase gantryTimingPhase(
    CoordinatedXyPlanner::ProfilePhase phase) {
  switch (phase) {
    case CoordinatedXyPlanner::ProfilePhase::Acceleration:
      return CoordinatedXyIsrInstrumentation::Phase::Acceleration;
    case CoordinatedXyPlanner::ProfilePhase::Deceleration:
      return CoordinatedXyIsrInstrumentation::Phase::Deceleration;
    case CoordinatedXyPlanner::ProfilePhase::Cruise:
    default:
      return CoordinatedXyIsrInstrumentation::Phase::Cruise;
  }
}

void gantryEnableCycleCounter() {
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  if ((DWT->CTRL & DWT_CTRL_CYCCNTENA_Msk) == 0u) {
    DWT->CYCCNT = 0u;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
  }
}

bool gantryCycleCounterReady() {
  gantryEnableCycleCounter();
  if ((DWT->CTRL & DWT_CTRL_CYCCNTENA_Msk) == 0u) return false;
  const uint32_t before = DWT->CYCCNT;
  __NOP();
  __NOP();
  __NOP();
  __NOP();
  __NOP();
  __NOP();
  __NOP();
  __NOP();
  return DWT->CYCCNT != before;
}

LC_COORDINATED_HW_ALWAYS_INLINE
void gantrySaturatingIncrement(volatile uint32_t& value,
                               volatile uint32_t& saturationFlags) {
  constexpr uint32_t maximum = std::numeric_limits<uint32_t>::max();
  if (value == maximum) {
    saturationFlags |= 1u;
    return;
  }
  ++value;
}

LC_COORDINATED_HW_ALWAYS_INLINE
void gantryStopAndClearUpdateTimer(TIM_HandleTypeDef* timer) {
  if (timer == nullptr || timer->Instance == nullptr) return;

  // Coordinated execution owns these base timers exclusively. Avoid the
  // comparatively expensive HAL stop path on the terminal edge so the final
  // active edge has the same bounded ISR budget as every other edge.
  timer->Instance->DIER &= ~TIM_IT_UPDATE;
  timer->Instance->CR1 &= ~TIM_CR1_CEN;
  timer->Instance->SR = ~TIM_FLAG_UPDATE;
  // HAL_TIM_Base_Start_IT() refuses a timer whose handle is still BUSY.
  // Mirror HAL_TIM_Base_Stop_IT()'s ownership handoff so a terminal
  // coordinated move can be followed immediately by a legacy move.
  timer->State = HAL_TIM_STATE_READY;
}

}  // namespace


//----------------------------------------------------------------------
// Singleton
// singleton init
Gantry* Gantry::_instance = nullptr;

Gantry* Gantry::instance() {
  return _instance;
}

void Gantry::beginDoneObservation(bool inject) {
  taskENTER_CRITICAL();
  xyDone.beginObservation(inject);
  taskEXIT_CRITICAL();
}

CoordinatedDoneSignal::Observation Gantry::endDoneObservation() {
  taskENTER_CRITICAL();
  const auto observed = xyDone.endObservation();
  taskEXIT_CRITICAL();
  return observed;
}

EventBits_t Gantry::waitForCoordinatedDone(BaseType_t clearOnExit, TickType_t ticks) {
  return xyDone.wait(Orchestrator::getDoneEvents(), kXyDoneBits, clearOnExit, ticks);
}

Gantry::Gantry() {};

void Gantry::begin() {
  _instance = this;
}

CoordinatedStartStatus Gantry::moveTo(int32_t x,
                                      int32_t y,
                                      uint32_t feedHz) {
	(void)feedHz;
	const GantryPosition current = getPosition();
	int32_t canonicalX = current.x;
	int32_t canonicalY = current.y;
	if (!MotionUnitScale::canonicalizeAbsoluteTarget(
	        current.x, x, canonicalX) ||
	    !MotionUnitScale::canonicalizeAbsoluteTarget(
	        current.y, y, canonicalY)) {
	  return CoordinatedStartStatus::PositionOutOfRange;
	}
	return startCoordinatedXY(
	    static_cast<int64_t>(canonicalX) - current.x,
	    static_cast<int64_t>(canonicalY) - current.y,
#if LC_DRIVER1_Y
	    Driver1Y_SearchOwned() ? feedHz : 0u);
#else
	    0u);
#endif
}
//----------------------------------------------------------------------
CoordinatedStartStatus Gantry::moveBy(int32_t dx,
                                      int32_t dy,
                                      int32_t dz,
                                      uint32_t /*feedHz unused*/) {
  if (dz != 0 && (dx != 0 || dy != 0)) {
    return CoordinatedStartStatus::UnsupportedMixedAxis;
  }
  if (dz == 0) {
    return startCoordinatedXY(dx, dy, 0u);
  }
  const uint32_t Nx = static_cast<uint32_t>(
      dx < 0 ? -static_cast<int64_t>(dx) : static_cast<int64_t>(dx));
  const uint32_t Ny = static_cast<uint32_t>(
      dy < 0 ? -static_cast<int64_t>(dy) : static_cast<int64_t>(dy));
  const uint32_t Nz = static_cast<uint32_t>(
      dz < 0 ? -static_cast<int64_t>(dz) : static_cast<int64_t>(dz));

  const uint32_t Nmax = std::max(std::max(Nx, Ny), Nz);
  if (Nmax == 0u) return CoordinatedStartStatus::Immediate;

  Stepper* sx = Stepper::stepperX();
  Stepper* sy = Stepper::stepperY();
  Stepper* sz = Stepper::stepperZ();
  if (!sx || !sy || !sz) return CoordinatedStartStatus::HardwareMismatch;

  // Find which axis is the "longest" for this move
  Stepper* slong = (Nmax == Nx) ? sx : (Nmax == Ny ? sy : sz);
  const uint32_t feedRefHz = slong->maxSpeedHz();  // run the longest at its own max

  auto planHz = [&](Stepper* s, uint32_t Nsteps)->uint32_t {
    if (Nsteps == 0u) return 0u;
    uint64_t v_scaled = (uint64_t)feedRefHz * (uint64_t)Nsteps / (uint64_t)Nmax; // proportional
    uint32_t v = (uint32_t)std::min<uint64_t>(v_scaled, s->maxSpeedHz());        // clamp to axis cap
    if (v < _minStepHz) v = _minStepHz;                                          // floor for smoothness
    return v;
  };

  const uint32_t fx = planHz(sx, Nx);
  const uint32_t fy = planHz(sy, Ny);
  const uint32_t fz = planHz(sz, Nz);

  MX_STEPPERX_Move(dx >= 0, Nx, fx, /*accelSteps ignored*/ 0u);
  MX_STEPPERY_Move(dy >= 0, Ny, fy, /*accelSteps ignored*/ 0u);
  MX_STEPPERZ_Move(dz >= 0, Nz, fz, /*accelSteps ignored*/ 0u);
  return CoordinatedStartStatus::Started;
}

CoordinatedStartStatus Gantry::startCoordinatedXY(int64_t dx,
                                                  int64_t dy,
                                                  uint32_t requestedRateHz) {
  Stepper* sx = Stepper::stepperX();
  Stepper* sy = Stepper::stepperY();
  Stepper* sz = Stepper::stepperZ();
#if LC_DRIVER1_Y
  if (!Driver1Y_Ready() || !Driver1Y_SharedReady()
#if LC_SIX_DRIVER_UART
      || !SixDriver_Allows(false)
#endif
      ) {
    _coordinatedStartStatus = CoordinatedStartStatus::HardwareMismatch;
    return _coordinatedStartStatus;
  }
#endif
  if (sx == nullptr || sy == nullptr || sz == nullptr ||
      sx->_htim != &htim2 || sy->_htim != &htim7 ||
      sx->_htim == sy->_htim) {
    _coordinatedStartStatus = CoordinatedStartStatus::HardwareMismatch;
    return _coordinatedStartStatus;
  }

  taskENTER_CRITICAL();
  const bool alreadyActive = _coordinatedTimerOwned ||
      CoordinatedXyExecutor::isActive(_coordinatedCursor);
  taskEXIT_CRITICAL();
  if (alreadyActive ||
      sx->isBusy() || sx->_homeSequenceActive || sx->_legacyMoveStartPending ||
      sy->isBusy() || sy->_homeSequenceActive || sy->_legacyMoveStartPending ||
      sz->isBusy() || sz->_homeSequenceActive || sz->_legacyMoveStartPending) {
    _coordinatedStartStatus = CoordinatedStartStatus::Busy;
    return _coordinatedStartStatus;
  }

  const int32_t initialX = sx->_pos;
  const int32_t initialY = sy->_pos;
  const MotionUnitScale::QuantizedDisplacement xMove =
      MotionUnitScale::quantizeDisplacement(initialX, dx);
  const MotionUnitScale::QuantizedDisplacement yMove =
      MotionUnitScale::quantizeDisplacement(initialY, dy);
  if (!xMove.valid || !yMove.valid) {
    _coordinatedStartStatus = CoordinatedStartStatus::PositionOutOfRange;
    return _coordinatedStartStatus;
  }

  const uint32_t xActiveEdges = MotionUnitScale::toCoordinatedActiveEdges(
      xMove.logicalMagnitude);
  const uint32_t yActiveEdges = MotionUnitScale::toCoordinatedActiveEdges(
      yMove.logicalMagnitude);
  const int64_t edgeDx = xMove.positive
      ? static_cast<int64_t>(xActiveEdges)
      : -static_cast<int64_t>(xActiveEdges);
  const int64_t edgeDy = yMove.positive
      ? static_cast<int64_t>(yActiveEdges)
      : -static_cast<int64_t>(yActiveEdges);

  auto accelerationLimit = [](Stepper* stepper) -> uint32_t {
    const float acceleration = stepper->accelStepsPerSec2();
    if (!std::isfinite(acceleration) || acceleration < 1.0f ||
        acceleration > static_cast<float>(std::numeric_limits<uint32_t>::max())) {
      return 0u;
    }
    return static_cast<uint32_t>(acceleration);
  };

  CoordinatedXyPlanner::PlanRequest request{};
  request.deltaX = edgeDx;
  request.deltaY = edgeDy;
  request.requestedMasterRateHz = requestedRateHz;
  request.xLimits = {
      sx->maxSpeedHz(), accelerationLimit(sx)};
  request.yLimits = {
      sy->maxSpeedHz(), accelerationLimit(sy)};
  request.timer = {
      gantryTimerInputHz(sx->_htim, sx->_prescaler),
      gantryTimerMaxArr(sx->_htim),
      2000u,
  };

  CoordinatedXyPlanner::CoordinatedXyPlan plan{};
  const CoordinatedXyPlanner::PlanStatus planStatus =
      CoordinatedXyPlanner::prepare(request, plan);
  if (planStatus == CoordinatedXyPlanner::PlanStatus::Immediate) {
    _coordinatedRequestedRateHz = plan.masterRateHz;
    _coordinatedRequestedXEdges = plan.xEdges;
    _coordinatedRequestedYEdges = plan.yEdges;
    _coordinatedXEdgeOffset = _coordinatedYEdgeOffset = 0u;
    _coordinatedTimer2Offset = _coordinatedPlannedOffset = 0u;
    _coordinatedCleanupOffset = 0u;
    _coordinatedXCleanupOffset = _coordinatedYCleanupOffset = 0u;
    _coordinatedResumeCount = 0u;
    _coordinatedResumeStartRateHz = 0u;
    _coordinatedResumeStartArr = 0u;
    _coordinatedResumeStartFailures = 0u;
    _coordinatedResumeDriverRearmCount = 0u;
    _coordinatedResumeDriverRearmFailures = 0u;
    _coordinatedPlan = plan;
    (void)CoordinatedXyExecutor::arm(plan, _coordinatedCursor);
    sx->_targetPos = sx->_pos;
    sy->_targetPos = sy->_pos;
    _coordinatedX = sx;
    _coordinatedY = sy;
    _coordinatedMasterTimer = sx->_htim;
    _coordinatedTimerOwned = false;
    _coordinatedProgrammedArr = 0u;
    _resetCoordinatedInstrumentation(0u);
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
    CoordinatedXyIsrInstrumentation::finishWithoutSample(
        _coordinatedTiming, gantryCycleNow(), false);
#endif
    _coordinatedStartStatus = CoordinatedStartStatus::Immediate;
    xyDone.clearForStart(Orchestrator::getDoneEvents(), kXyDoneBits);
    xEventGroupSetBits(Orchestrator::getDoneEvents(),
                       BIT_STEPPER1_DONE | BIT_STEPPER2_DONE);
    return _coordinatedStartStatus;
  }
  if (planStatus != CoordinatedXyPlanner::PlanStatus::Ready) {
    _coordinatedStartStatus = CoordinatedStartStatus::InvalidPlan;
    return _coordinatedStartStatus;
  }
  const bool xParticipates = plan.xEdges != 0u;
#if LC_DRIVER1_Y
  if (!Driver1Y_FrameSpeedAllowed(plan.masterRateHz)) {
    _coordinatedStartStatus = CoordinatedStartStatus::InvalidPlan;
    return _coordinatedStartStatus;
  }
#endif
  const bool yParticipates = plan.yEdges != 0u;
  const bool xDirection =
      plan.xDirection == CoordinatedXyPlanner::Direction::Positive;
  const bool yDirection =
      plan.yDirection == CoordinatedXyPlanner::Direction::Positive;
  auto limitBlocksStart = [](Stepper* stepper,
                             bool participates,
                             bool direction) {
    if (participates && direction != stepper->_homeTowardLimitDir &&
        stepper->_isLimitAsserted()) {
      return false;
    }
    if (participates && direction == stepper->_homeTowardLimitDir &&
        stepper->_limitDebounceIgnoreUntilRelease &&
        !stepper->_confirmReleasedForNextApproach(nullptr)) {
      return true;
    }
    return stepper->_sampleLimitStable(nullptr).stable;
  };
  if (limitBlocksStart(sx, xParticipates, xDirection) ||
      limitBlocksStart(sy, yParticipates, yDirection)) {
    _coordinatedStartStatus = CoordinatedStartStatus::LimitAsserted;
    return _coordinatedStartStatus;
  }

  if (!gantryCycleCounterReady() ||
       plan.targetArr <
           CoordinatedXyTimerSchedulePolicy::kConditionalGuardTicks) {
    _coordinatedStartStatus = CoordinatedStartStatus::HardwareMismatch;
    return _coordinatedStartStatus;
  }

  const CoordinatedXyExecutor::AxisReservationState xReservation{
      sx->_togglesRemaining != 0u || sx->_legacyMoveStartPending,
      sx->_homeSequenceActive,
      sx->_coordinatedReserved,
  };
  const CoordinatedXyExecutor::AxisReservationState yReservation{
      sy->_togglesRemaining != 0u || sy->_legacyMoveStartPending,
      sy->_homeSequenceActive,
      sy->_coordinatedReserved,
  };
  if (CoordinatedXyExecutor::evaluateReservation(xReservation, yReservation) !=
      CoordinatedXyExecutor::ReservationStatus::Ready) {
    _coordinatedStartStatus = CoordinatedStartStatus::Busy;
    return _coordinatedStartStatus;
  }

  if (!sx->_tryReserveCoordinated()) {
    _coordinatedStartStatus = CoordinatedStartStatus::Busy;
    return _coordinatedStartStatus;
  }
  if (!sy->_tryReserveCoordinated()) {
    sx->_releaseCoordinatedReservation();
    _coordinatedStartStatus = CoordinatedStartStatus::Busy;
    return _coordinatedStartStatus;
  }

  // The position and limit checks above are intentionally repeated after both
  // reservations. A legacy move may finish between planning and reservation;
  // once reserved, neither position can change before the coordinated start.
  const bool positionChanged = sx->_pos != initialX || sy->_pos != initialY;
  if (positionChanged) {
    sy->_releaseCoordinatedReservation();
    sx->_releaseCoordinatedReservation();
    _coordinatedStartStatus = CoordinatedStartStatus::Busy;
    return _coordinatedStartStatus;
  }
  if (limitBlocksStart(sx, xParticipates, xDirection) ||
      limitBlocksStart(sy, yParticipates, yDirection)) {
    sy->_releaseCoordinatedReservation();
    sx->_releaseCoordinatedReservation();
    _coordinatedStartStatus = CoordinatedStartStatus::LimitAsserted;
    return _coordinatedStartStatus;
  }

  HAL_TIM_Base_Stop_IT(sx->_htim);
  HAL_TIM_Base_Stop_IT(sy->_htim);
  __HAL_TIM_CLEAR_FLAG(sx->_htim, TIM_FLAG_UPDATE);
  __HAL_TIM_CLEAR_FLAG(sy->_htim, TIM_FLAG_UPDATE);
  NVIC_ClearPendingIRQ(TIM2_IRQn);
  NVIC_ClearPendingIRQ(TIM7_IRQn);

  bool initialXStepHigh = false;
  bool initialYStepHigh = false;
  if (!sx->_readCoordinatedStepHigh(initialXStepHigh) ||
      !sy->_readCoordinatedStepHigh(initialYStepHigh) ||
      initialXStepHigh || initialYStepHigh) {
    sy->_releaseCoordinatedReservation();
    sx->_releaseCoordinatedReservation();
    _coordinatedStartStatus = CoordinatedStartStatus::HardwareMismatch;
    return _coordinatedStartStatus;
  }

  CoordinatedXyExecutor::Cursor executorCursor{};
  if (CoordinatedXyExecutor::arm(
          plan, executorCursor, initialXStepHigh, initialYStepHigh) !=
      CoordinatedXyExecutor::ArmStatus::Ready) {
    sy->_releaseCoordinatedReservation();
    sx->_releaseCoordinatedReservation();
    _coordinatedStartStatus = CoordinatedStartStatus::InvalidPlan;
    return _coordinatedStartStatus;
  }
  const uint32_t firstProgrammedArr = executorCursor.cachedEvent.arr;
#if LC_DRIVER1_Y
  const bool needsFrameGuard = yMove.target < 0
#if LC_DUAL_X
      || (Driver1Y_XSearchActive() && xMove.target < 0)
#endif
      ;
  if (needsFrameGuard && !Driver1Y_ArmFrame(initialX, initialY, xMove.target,
          yMove.target, plan.masterRateHz, sx->getLastHomeDiagnosticSnapshot().success &&
          sy->getLastHomeDiagnosticSnapshot().success)) {
    sy->_releaseCoordinatedReservation();
    sx->_releaseCoordinatedReservation();
    _coordinatedStartStatus = CoordinatedStartStatus::PositionOutOfRange;
    return _coordinatedStartStatus;
  }
#endif

  sx->_prepareCoordinatedAxis(
      xParticipates,
      xDirection,
      xMove.target);
  sy->_prepareCoordinatedAxis(
      yParticipates,
      yDirection,
      yMove.target);

  _coordinatedRequestedRateHz = plan.masterRateHz;
  _coordinatedRequestedXEdges = plan.xEdges;
  _coordinatedRequestedYEdges = plan.yEdges;
  _coordinatedXEdgeOffset = _coordinatedYEdgeOffset = 0u;
  _coordinatedTimer2Offset = _coordinatedPlannedOffset = 0u;
  _coordinatedCleanupOffset = 0u;
  _coordinatedXCleanupOffset = _coordinatedYCleanupOffset = 0u;
  _coordinatedResumeCount = 0u;
  _coordinatedResumeStartRateHz = 0u;
  _coordinatedResumeStartArr = 0u;
  _coordinatedResumeStartFailures = 0u;
  _coordinatedResumeDriverRearmCount = 0u;
  _coordinatedResumeDriverRearmFailures = 0u;
  _coordinatedPlan = plan;
  _coordinatedCursor = executorCursor;
  _coordinatedX = sx;
  _coordinatedY = sy;
  _coordinatedMasterTimer = sx->_htim;
  _resetCoordinatedInstrumentation(_coordinatedCursor.cachedEvent.arr);
  xyDone.clearForStart(Orchestrator::getDoneEvents(), kXyDoneBits);

  __HAL_TIM_SET_PRESCALER(_coordinatedMasterTimer, sx->_prescaler);
  _coordinatedProgrammedArr = firstProgrammedArr;
  __HAL_TIM_SET_AUTORELOAD(_coordinatedMasterTimer, firstProgrammedArr);
  __HAL_TIM_SET_COUNTER(_coordinatedMasterTimer, 0u);
  __HAL_TIM_CLEAR_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE);

  taskENTER_CRITICAL();
  _coordinatedTimerOwned = true;
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  g_lcCoordinatedTim2IrqTimingArmed = 1u;
#endif
  const CoordinatedXyExecutor::ControlDisposition startDisposition =
      CoordinatedXyExecutor::start(_coordinatedCursor);
  taskEXIT_CRITICAL();
  if (startDisposition != CoordinatedXyExecutor::ControlDisposition::Deferred ||
      HAL_TIM_Base_Start_IT(_coordinatedMasterTimer) != HAL_OK) {
    taskENTER_CRITICAL();
    (void)CoordinatedXyExecutor::requestCancel(_coordinatedCursor);
    _finishCoordinatedHardware(true);
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
    CoordinatedXyIsrInstrumentation::finishWithoutSample(
        _coordinatedTiming, gantryCycleNow(), true);
#endif
    taskEXIT_CRITICAL();
    _coordinatedStartStatus = CoordinatedStartStatus::HardwareMismatch;
    return _coordinatedStartStatus;
  }

  _coordinatedStartStatus = CoordinatedStartStatus::Started;
  return _coordinatedStartStatus;
}

void Gantry::_resetCoordinatedInstrumentation(uint32_t firstArr) {
#if LC_GANTRY_TIMING
  _stepTiming = XyStepTiming::Capture{};
#endif
  gantryEnableCycleCounter();
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  g_lcCoordinatedTim2IrqTimingArmed = 0u;
  g_lcCoordinatedTim2IrqEntryValid = 0u;
  g_lcCoordinatedTim2IrqEntryTimerValid = 0u;
  g_lcCoordinatedTim2IrqEntryCycle = 0u;
  g_lcCoordinatedTim2IrqEntryTimerCount = 0u;
  g_lcCoordinatedTim2IrqEntryTimerArr = 0u;
#endif
  _coordinatedTim7Interrupts = 0u;
  _coordinatedPendingUpdateCount = 0u;
  _coordinatedTimerRearmCount = 0u;
  _coordinatedTimerRearmPendingCount = 0u;
  _coordinatedTimerRearmDelayMaxCycles = 0u;
  _coordinatedConditionalDecisionCount = 0u;
  _coordinatedConditionalDecisionMissingCount = 0u;
  _coordinatedConditionalNonRearmSlackMinTicks = 0u;
  _coordinatedTimerScheduleSaturationFlags = 0u;
  _coordinatedArrMin = firstArr;
  _coordinatedArrMax = firstArr;
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  CoordinatedXyIsrInstrumentation::reset(
      _coordinatedTiming, gantryCycleNow());
#else
  _coordinatedTiming = CoordinatedXyIsrInstrumentation::State{};
#endif
}

LC_COORDINATED_HW_ALWAYS_INLINE
void Gantry::_observeCoordinatedArr(uint32_t arr) {
  if (arr < _coordinatedArrMin) _coordinatedArrMin = arr;
  if (arr > _coordinatedArrMax) _coordinatedArrMax = arr;
}

LC_COORDINATED_HW_ALWAYS_INLINE
void Gantry::_finishCoordinatedHardware(bool aborted,
                                        bool stepStateKnownLow) {
#if LC_DRIVER1_Y
  Driver1Y_EndFrame();
#endif
  gantryStopAndClearUpdateTimer(_coordinatedMasterTimer);
  if (_coordinatedY != nullptr) {
    gantryStopAndClearUpdateTimer(_coordinatedY->_htim);
  }
  NVIC_ClearPendingIRQ(TIM2_IRQn);
  NVIC_ClearPendingIRQ(TIM7_IRQn);
  if (_coordinatedX != nullptr) {
    if (aborted) {
      if (stepStateKnownLow) {
        _coordinatedX->_finishAbortedCoordinatedAxisFromLow();
      } else {
        _coordinatedX->_finishCoordinatedAxis(true);
      }
    } else {
      _coordinatedX->_finishCompletedCoordinatedAxisFromLow();
    }
  }
  if (_coordinatedY != nullptr) {
    if (aborted) {
      if (stepStateKnownLow) {
        _coordinatedY->_finishAbortedCoordinatedAxisFromLow();
      } else {
        _coordinatedY->_finishCoordinatedAxis(true);
      }
    } else {
      _coordinatedY->_finishCompletedCoordinatedAxisFromLow();
    }
  }
  _coordinatedTimerOwned = false;
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  g_lcCoordinatedTim2IrqTimingArmed = 0u;
  g_lcCoordinatedTim2IrqEntryValid = 0u;
#endif
}

LC_COORDINATED_HW_ALWAYS_INLINE
void Gantry::_finishCoordinatedFromIsr(bool aborted,
                                       BaseType_t* woken,
                                       bool timingSampleWillFollow) {
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  if (aborted) {
    CoordinatedXyIsrInstrumentation::markAborted(_coordinatedTiming);
  }
#endif
  MotionLimitDebounceTimer::completeCoordinatedMoveFromIsr(
      _coordinatedX != nullptr ? _coordinatedX->_pos : 0,
      _coordinatedY != nullptr ? _coordinatedY->_pos : 0);
  // Executor terminal transitions are accepted only after every active edge
  // has been accounted and both STEP outputs are known low.
  _finishCoordinatedHardware(aborted, true);
  xyDone.postFromIsr(Orchestrator::getDoneEvents(), kXyDoneBits, woken);
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  if (!timingSampleWillFollow) {
    CoordinatedXyIsrInstrumentation::finishWithoutSample(
        _coordinatedTiming, gantryCycleNow(), aborted);
  }
#else
  (void)timingSampleWillFollow;
#endif
}

LC_COORDINATED_HW_ALWAYS_INLINE
bool Gantry::_handleCoordinatedTimerFromIsr(TIM_HandleTypeDef* htim) {
  if (!_coordinatedTimerOwned || htim == nullptr) return false;
  if (_coordinatedY != nullptr && htim == _coordinatedY->_htim) {
    ++_coordinatedTim7Interrupts;
    HAL_TIM_Base_Stop_IT(htim);
    __HAL_TIM_CLEAR_FLAG(htim, TIM_FLAG_UPDATE);
    return true;
  }
  if (htim != _coordinatedMasterTimer) return false;
  return _handleCoordinatedTim2BodyFromIsr();
}

#if defined(__GNUC__) && !defined(UNIT_TEST)
#pragma GCC push_options
#pragma GCC optimize("O2")
#endif
bool Gantry::_handleCoordinatedTim2BodyFromIsr() {

#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  const bool irqEntryValid = g_lcCoordinatedTim2IrqEntryValid != 0u;
  const uint32_t irqEntryCycle = g_lcCoordinatedTim2IrqEntryCycle;
  g_lcCoordinatedTim2IrqEntryValid = 0u;
#endif
  const uint32_t entryCycle = gantryCycleNow();
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  const CoordinatedXyIsrInstrumentation::Phase timingPhase =
      gantryTimingPhase(_coordinatedCursor.cachedEvent.phase);
  const uint32_t timingArr = _coordinatedProgrammedArr;
#endif
  CoordinatedXyExecutor::ControlDisposition observedLimit =
      CoordinatedXyExecutor::ControlDisposition::AlreadySatisfied;
  bool xLimitConfirmed = false;
  bool yLimitConfirmed = false;
  if (_coordinatedX != nullptr) {
    if (_coordinatedX->_limitDebounceIgnoreUntilRelease) {
      _coordinatedX->_observeLimitLevelFromIsr(
          _coordinatedX->_coordinatedLimitAssertedFast(), entryCycle);
    }
    xLimitConfirmed = _coordinatedX->_takeConfirmedLimitFromIsr();
  }
  if (_coordinatedY != nullptr) {
    if (_coordinatedY->_limitDebounceIgnoreUntilRelease) {
      _coordinatedY->_observeLimitLevelFromIsr(
          _coordinatedY->_coordinatedLimitAssertedFast(), entryCycle);
    }
    if (!xLimitConfirmed
#if LC_DUAL_X && !LC_GANTRY_STALLGUARD
        || Driver1Y_XSearchActive()
#endif
        ) {
      yLimitConfirmed = _coordinatedY->_takeConfirmedLimitFromIsr();
    }
  }
#if LC_DRIVER1_Y
  // The normal four-driver harness cannot own a frame search. Never
  // consume an optical limit as a calibration crossing on this path.
#if !LC_GANTRY_STALLGUARD
#if LC_DUAL_X
  if (Driver1Y_XSearchActive()) {
    if (Driver1Y_FrameTick(_coordinatedXEdgeOffset + _coordinatedCursor.xActiveEdges,
                           xLimitConfirmed, yLimitConfirmed)) xLimitConfirmed = false;
  } else
#endif
  if (Driver1Y_FrameTick(_coordinatedYEdgeOffset + _coordinatedCursor.yActiveEdges,
                         yLimitConfirmed, xLimitConfirmed)) yLimitConfirmed = false;
#endif
  const bool driver1Tripped = !Driver1Y_Ready();
  if (driver1Tripped) {
    // A DIAG fault takes precedence over an endstop reported on the same tick.
    xLimitConfirmed = yLimitConfirmed = false;
  }
#endif
  if (xLimitConfirmed) {
    observedLimit = CoordinatedXyExecutor::requestLimitAbort(
        _coordinatedCursor, CoordinatedXyExecutor::LimitAxis::X);
  } else if (yLimitConfirmed) {
    observedLimit = CoordinatedXyExecutor::requestLimitAbort(
        _coordinatedCursor, CoordinatedXyExecutor::LimitAxis::Y);
  }

  if (observedLimit == CoordinatedXyExecutor::ControlDisposition::StopNow) {
    BaseType_t woken = pdFALSE;
    _finishCoordinatedFromIsr(true, &woken, true);
    const uint32_t recordedExitCycle = gantryCycleNow();
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
    const bool entryTimerValid =
        g_lcCoordinatedTim2IrqEntryTimerValid != 0u;
    const uint32_t entryTimerCount =
        g_lcCoordinatedTim2IrqEntryTimerCount;
    const uint32_t entryTimerArr = g_lcCoordinatedTim2IrqEntryTimerArr;
    g_lcCoordinatedTim2IrqEntryTimerValid = 0u;
    CoordinatedXyIsrInstrumentation::recordSample(
        _coordinatedTiming,
        timingPhase,
        entryCycle,
        recordedExitCycle,
        timingArr,
        false,
        false,
        true);
    const uint32_t finalExitCycle = gantryCycleNow();
    CoordinatedXyIsrInstrumentation::completeSampleTiming(
        _coordinatedTiming,
        timingPhase,
        entryCycle,
        recordedExitCycle,
        finalExitCycle,
        true);
    CoordinatedXyIsrInstrumentation::beginIrqPathSample(
        _coordinatedTiming,
        irqEntryValid,
        irqEntryCycle,
        entryTimerValid,
        entryTimerCount,
        entryTimerArr,
        entryCycle,
        false,
        true);
#endif
    portYIELD_FROM_ISR(woken);
    return true;
  }

  CoordinatedXyExecutor::TickResult tick{};
  CoordinatedXyExecutor::TickStatus status;
#if LC_DRIVER1_Y
  if (driver1Tripped) {
    // Fault cleanup can lower a high STEP pin after its bridge has been inhibited.
    const uint32_t stopX = _coordinatedXEdgeOffset + _coordinatedCursor.xActiveEdges;
    const uint32_t stopY = _coordinatedYEdgeOffset + _coordinatedCursor.yActiveEdges;
    status = Driver1Y::trippedXyTick(_coordinatedPlan, _coordinatedCursor, tick);
    if (status == CoordinatedXyExecutor::TickStatus::Faulted) {
      Driver1Y_RecordStoppedEdges(DRIVER1_COORD_XY, stopX, stopY);
    }
  } else
#endif
  {
    status = CoordinatedXyExecutor::onTimerUpdate(_coordinatedPlan, _coordinatedCursor, tick);
  }
  _observeCoordinatedArr(tick.arr);
  const uint8_t edgeMask = static_cast<uint8_t>(tick.edgeMask);
  const uint8_t highMask = static_cast<uint8_t>(tick.highMask);
  const uint8_t lowMask = static_cast<uint8_t>(tick.lowMask);
  const uint8_t accountMask = static_cast<uint8_t>(tick.accountEdgeMask);
  const uint8_t xMask =
      static_cast<uint8_t>(CoordinatedXyPlanner::EdgeMask::X);
  const uint8_t yMask =
      static_cast<uint8_t>(CoordinatedXyPlanner::EdgeMask::Y);

  if ((highMask & xMask) != 0u) _coordinatedX->_writeCoordinatedStep(true);
  if ((highMask & yMask) != 0u) _coordinatedY->_writeCoordinatedStep(true);
  if ((lowMask & xMask) != 0u) _coordinatedX->_writeCoordinatedStep(false);
  if ((lowMask & yMask) != 0u) _coordinatedY->_writeCoordinatedStep(false);
  const bool physicalEdgeEmitted = edgeMask != 0u;
  const uint32_t emittedEdgeCycle =
      physicalEdgeEmitted ? gantryCycleNow() : 0u;

#if LC_DRIVER1_Y && !LC_GANTRY_STALLGUARD
#if LC_DUAL_X
  if (Driver1Y_XSearchActive()) {
    if ((accountMask & xMask) != 0u)
      Driver1Y_FrameEdgeEmitted(_coordinatedXEdgeOffset + _coordinatedCursor.xActiveEdges, emittedEdgeCycle);
  } else
#endif
  if ((accountMask & yMask) != 0u)
    Driver1Y_FrameEdgeEmitted(_coordinatedYEdgeOffset + _coordinatedCursor.yActiveEdges, emittedEdgeCycle);
#endif

  // DEDGE makes every physical transition an active motor step. Account it
  // immediately so a later scheduling fault can never discard real travel.
  if ((accountMask & xMask) != 0u) _coordinatedX->_accountCoordinatedEdge();
  if ((accountMask & yMask) != 0u) _coordinatedY->_accountCoordinatedEdge();

  if (tick.updateArr) {
    _observeCoordinatedArr(tick.nextArr);
    _coordinatedProgrammedArr = tick.nextArr;
    __HAL_TIM_SET_AUTORELOAD(_coordinatedMasterTimer, tick.nextArr);
  }

  BaseType_t woken = pdFALSE;
  bool updatePending = false;
  bool shouldRearm = false;
  const bool timerSampleValid = _coordinatedMasterTimer != nullptr &&
      _coordinatedMasterTimer->Instance != nullptr;
  const uint32_t timerCount = timerSampleValid
      ? _coordinatedMasterTimer->Instance->CNT
      : 0u;
  const uint32_t timerArr = timerSampleValid
      ? _coordinatedMasterTimer->Instance->ARR
      : 0u;
  const bool timerUpdatePending = timerSampleValid &&
      (_coordinatedMasterTimer->Instance->SR & TIM_SR_UIF) != 0u;
  const CoordinatedXyTimerSchedulePolicy::Decision scheduleDecision =
      CoordinatedXyTimerSchedulePolicy::decide(
          physicalEdgeEmitted,
          tick.stopTimer,
          timerSampleValid,
          timerCount,
          timerArr,
          timerUpdatePending);
  if (scheduleDecision.applicable) {
    if (!scheduleDecision.sampleValid) {
      gantrySaturatingIncrement(
          _coordinatedConditionalDecisionMissingCount,
          _coordinatedTimerScheduleSaturationFlags);
      // Do not force STEP low in this ISR. If the emitted active edge left an
      // axis high, the executor schedules one accounted cleanup falling edge
      // on the next timer interval.
      status = CoordinatedXyExecutor::forcePlannerFault(
          _coordinatedCursor, tick);
    } else {
      gantrySaturatingIncrement(_coordinatedConditionalDecisionCount,
                                _coordinatedTimerScheduleSaturationFlags);
      if (!scheduleDecision.rearm &&
          (_coordinatedConditionalNonRearmSlackMinTicks == 0u ||
           scheduleDecision.remainingTicks <
               _coordinatedConditionalNonRearmSlackMinTicks)) {
        _coordinatedConditionalNonRearmSlackMinTicks =
            scheduleDecision.remainingTicks;
      }
    }
    shouldRearm = scheduleDecision.sampleValid && scheduleDecision.rearm;
  }
  if (shouldRearm) {
    // Stop the counter while rebasing it so an update cannot race the UIF
    // observation/clear sequence. The next interval begins when CEN is set,
    // a bounded number of core cycles after the emitted STEP edge.
    CLEAR_BIT(_coordinatedMasterTimer->Instance->CR1, TIM_CR1_CEN);
    if (__HAL_TIM_GET_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE) != RESET) {
      gantrySaturatingIncrement(_coordinatedPendingUpdateCount,
                                _coordinatedTimerScheduleSaturationFlags);
      gantrySaturatingIncrement(_coordinatedTimerRearmPendingCount,
                                _coordinatedTimerScheduleSaturationFlags);
      updatePending = true;
    }
    __HAL_TIM_SET_COUNTER(_coordinatedMasterTimer, 0u);
    __HAL_TIM_CLEAR_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE);
    NVIC_ClearPendingIRQ(TIM2_IRQn);
    SET_BIT(_coordinatedMasterTimer->Instance->CR1, TIM_CR1_CEN);
    gantrySaturatingIncrement(_coordinatedTimerRearmCount,
                              _coordinatedTimerScheduleSaturationFlags);
    const uint32_t rearmDelayCycles = gantryCycleNow() - emittedEdgeCycle;
    if (rearmDelayCycles > _coordinatedTimerRearmDelayMaxCycles) {
      _coordinatedTimerRearmDelayMaxCycles = rearmDelayCycles;
    }
  }

  const bool terminal = tick.stopTimer &&
      status != CoordinatedXyExecutor::TickStatus::Paused;
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  const bool completedTerminal = terminal &&
      status == CoordinatedXyExecutor::TickStatus::Completed;
  uint32_t terminalShutdownStartCycle = 0u;
  uint32_t terminalShutdownEndCycle = 0u;
#endif
  if (tick.stopTimer) {
    if (status == CoordinatedXyExecutor::TickStatus::Paused) {
      HAL_TIM_Base_Stop_IT(_coordinatedMasterTimer);
      __HAL_TIM_CLEAR_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE);
    } else {
      const bool aborted = status != CoordinatedXyExecutor::TickStatus::Completed;
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
      if (completedTerminal) terminalShutdownStartCycle = gantryCycleNow();
#endif
      _finishCoordinatedFromIsr(aborted, &woken, true);
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
      if (completedTerminal) terminalShutdownEndCycle = gantryCycleNow();
#endif
    }
  } else if (!shouldRearm &&
             __HAL_TIM_GET_FLAG(
                 _coordinatedMasterTimer, TIM_FLAG_UPDATE) != RESET) {
    gantrySaturatingIncrement(_coordinatedPendingUpdateCount,
                              _coordinatedTimerScheduleSaturationFlags);
    updatePending = true;
  }

  const uint32_t recordedExitCycle = gantryCycleNow();
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  // Consume the new entry-register capture only after the existing pending
  // observation so Stage 1 cannot perturb the value it is correlating.
  const bool entryTimerValid =
      g_lcCoordinatedTim2IrqEntryTimerValid != 0u;
  const uint32_t entryTimerCount =
      g_lcCoordinatedTim2IrqEntryTimerCount;
  const uint32_t entryTimerArr = g_lcCoordinatedTim2IrqEntryTimerArr;
  g_lcCoordinatedTim2IrqEntryTimerValid = 0u;
  CoordinatedXyIsrInstrumentation::recordSample(
      _coordinatedTiming,
      timingPhase,
      entryCycle,
      recordedExitCycle,
      timingArr,
      updatePending,
      physicalEdgeEmitted,
      terminal);
  const uint32_t finalExitCycle = gantryCycleNow();
  CoordinatedXyIsrInstrumentation::completeSampleTiming(
      _coordinatedTiming,
      timingPhase,
      entryCycle,
      recordedExitCycle,
      finalExitCycle,
      terminal);
  if (completedTerminal) {
    CoordinatedXyIsrInstrumentation::recordTerminalStages(
        _coordinatedTiming,
        entryCycle,
        terminalShutdownStartCycle,
        terminalShutdownEndCycle,
        finalExitCycle);
  }
  CoordinatedXyIsrInstrumentation::beginIrqPathSample(
      _coordinatedTiming,
      irqEntryValid,
      irqEntryCycle,
      entryTimerValid,
      entryTimerCount,
      entryTimerArr,
      entryCycle,
      updatePending,
      terminal);
#if LC_GANTRY_TIMING
  if (physicalEdgeEmitted)
    _stepTiming.edge(static_cast<uint8_t>(timingPhase), emittedEdgeCycle,
                     timingArr, timerCount, shouldRearm, terminal);
#endif
#endif
  portYIELD_FROM_ISR(woken);
  return true;
}
#if defined(__GNUC__) && !defined(UNIT_TEST)
#pragma GCC pop_options
#endif

bool Gantry::dispatchCoordinatedTimerFromIsr(TIM_HandleTypeDef* htim) {
  return _instance != nullptr && _instance->_handleCoordinatedTimerFromIsr(htim);
}

LC_COORDINATED_HW_OPTIMIZED
void Gantry::recordCoordinatedTim2IrqExitFromIsr(uint32_t irqExitCycle) {
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  if (_instance != nullptr) {
    TIM_HandleTypeDef* timer = _instance->_coordinatedMasterTimer;
    const bool timerValid = timer != nullptr && timer->Instance != nullptr;
    CoordinatedXyIsrInstrumentation::recordTim2Deadline(
        _instance->_coordinatedTiming,
        timerValid,
        timerValid ? timer->Instance->CNT : 0u,
        timerValid ? timer->Instance->ARR : 0u,
        timerValid && (timer->Instance->SR & TIM_SR_UIF) != 0u);
#if LC_GANTRY_TIMING
    if (_instance->_coordinatedTiming.irqPathSampleOpen)
      _instance->_stepTiming.irqExit(irqExitCycle - _instance->_coordinatedTiming.irqPathEntryCycle);
#endif
    CoordinatedXyIsrInstrumentation::completeIrqPath(
        _instance->_coordinatedTiming, irqExitCycle);
  }
#else
  (void)irqExitCycle;
#endif
}

extern "C" LC_COORDINATED_HW_OPTIMIZED
void MX_GANTRY_RecordTim2IrqExit(uint32_t irqExitCycle) {
  Gantry::recordCoordinatedTim2IrqExitFromIsr(irqExitCycle);
}

#undef LC_COORDINATED_HW_OPTIMIZED
#undef LC_COORDINATED_HW_ALWAYS_INLINE

//// moveBy: fan-in three axes so they finish simultaneously
//void Gantry::moveBy(int32_t dx, int32_t dy, int32_t dz, uint32_t feedHz) {
//  // 1) how many steps on each
//  uint32_t absx = std::abs(dx),
//           absy = std::abs(dy),
//           absz = std::abs(dz);
//
//  // 2) longest axis
//  uint32_t longest = std::max({absx, absy, absz});
//  if (longest == 0u) return;  // nothing to do
//
//  // ---- distance-aware policy ------------------------------------------------
//  // The shorter the move, the lower the top speed and the fatter the ramps.
//  // Tunables (steps):
//  const uint32_t L1 = 50u;
//  const uint32_t L2 = 200u;
//  const uint32_t L3 = 1000u;
//  const uint32_t L4 = 2000u;
//
//  // Fixed accel budgets (FULL steps) for medium/large moves (tune as needed)
////  const uint32_t A_MED   = 800u;   // for L2 < longest <= L3
//  const uint32_t A_LONG  = 1500u;  // for L3 < longest <= L4
//  const uint32_t A_XLONG = 2500u;  // for L4 < longest
//
//  // Tunables per bracket
//  float     feedScale     = 1.0f;     // scales the user feedHz
//  uint32_t  minFloorHz    = _minStepHz;
//  bool      useFracAccel  = false;    // true → fractional accel; false → fixed accel
//  float     accelFrac     = 0.0f;     // only used if useFracAccel==true
//  uint32_t  accelFixed    = 0u;       // only used if useFracAccel==false
//
//  if (longest <= L1) {
//    // Very short: very gentle, heavy ramping
//    feedScale    = 0.25f;
//    minFloorHz   = 600u;
//    useFracAccel = true;
//    accelFrac    = 0.90f;
//  } else if (longest <= L2) {
//    // Short: still gentle
//    feedScale    = 0.30f;
//    minFloorHz   = 1200u;
//    useFracAccel = true;
//    accelFrac    = 0.90f;
//  } else if (longest <= L3) {
//    // Medium: fixed accel so we reach speed quickly
//    feedScale    = 0.30f;
//    minFloorHz   = 1200u;
//    useFracAccel = true;
//    accelFrac    = 0.90f;
//  } else if (longest <= L4) {
//    // Long: fixed accel, near full speed
//    feedScale    = 1.00f;
//    minFloorHz   = 2500u;
//    useFracAccel = false;
//    accelFixed   = A_LONG;
//  } else {
//    // Very long: fixed accel, full speed
//    feedScale    = 1.00f;
//    minFloorHz   = _minStepHz;  // let your global floor rule
//    useFracAccel = false;
//    accelFixed   = A_XLONG;
//  }
//
//  const uint32_t feedHzEff = static_cast<uint32_t>(float(feedHz) * feedScale);
//
//  // Time-coupled per-axis top rates so all axes finish together
//  auto rateFor = [&](uint32_t axisSteps)->uint32_t {
//    if (axisSteps == 0u) return 0u;
//    uint32_t f = static_cast<uint32_t>((uint64_t)feedHzEff * axisSteps / longest);
//    // floor is lower for tiny moves; higher for bigger moves
//    uint32_t floorHz = std::min(_minStepHz, minFloorHz);
//    return std::max(f, floorHz);
//  };
//
//  // Per-axis accel budget (FULL steps)
//  auto accelFor = [&](uint32_t axisSteps)->uint32_t {
//    if (axisSteps == 0u) return 0u;
//
//    // never spend more than half the move on accel (triangular fallback)
//    uint32_t cap = axisSteps / 2u;
//    if (cap == 0u) cap = 1u;
//
//    uint32_t a;
//    if (useFracAccel) {
//      a = static_cast<uint32_t>(std::ceil(float(axisSteps) * accelFrac));
//    } else {
//      a = accelFixed;
//    }
//
//    if (a > cap) a = cap;
//    if (a < 1u)  a = 1u;
//    return a;
//  };
//
//  uint32_t fx = rateFor(absx),
//           fy = rateFor(absy),
//           fz = rateFor(absz);
//
//  uint32_t ax = accelFor(absx),
//		   ay = accelFor(absy),
//		   az = accelFor(absz);
//
//  // 4) start all three
//  MX_STEPPERX_Move(dx >= 0, absx, fx, ax);
//  MX_STEPPERY_Move(dy >= 0, absy, fy, ay);
//  MX_STEPPERZ_Move(dz >= 0, absz, fz, az);
//
//}
void Gantry::setAxisAccel(Stepper::Axis ax, float a) {
  if (auto s = Stepper::getAxis(ax)) s->setAccelStepsPerSec2(a);
}
void Gantry::setAccelAll(float a) {
  setAxisAccel(Stepper::X_AXIS, a);
  setAxisAccel(Stepper::Y_AXIS, a);
  setAxisAccel(Stepper::Z_AXIS, a);
}
void Gantry::setAccelProfileAll(Stepper::AccelProfile p) {
  if (auto s = Stepper::stepperX()) s->setAccelProfile(p);
  if (auto s = Stepper::stepperY()) s->setAccelProfile(p);
  if (auto s = Stepper::stepperZ()) s->setAccelProfile(p);
}

void Gantry::_pauseCoordinatedTask() {
  taskENTER_CRITICAL();
#if LC_DRIVER1_Y
  Driver1Y_EndFrame();
#endif
  const CoordinatedXyExecutor::ControlDisposition disposition =
      CoordinatedXyExecutor::requestPause(_coordinatedCursor);
  if (disposition == CoordinatedXyExecutor::ControlDisposition::StopNow &&
      _coordinatedMasterTimer != nullptr) {
    HAL_TIM_Base_Stop_IT(_coordinatedMasterTimer);
    __HAL_TIM_CLEAR_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE);
    NVIC_ClearPendingIRQ(TIM2_IRQn);
  }
  taskEXIT_CRITICAL();
}

void Gantry::_accumulateCoordinatedSegment() {
  _coordinatedXEdgeOffset += _coordinatedCursor.xActiveEdges;
  _coordinatedYEdgeOffset += _coordinatedCursor.yActiveEdges;
  _coordinatedTimer2Offset += _coordinatedCursor.timerInterrupts;
  _coordinatedPlannedOffset += _coordinatedCursor.plannedEdgeEvents;
  _coordinatedCleanupOffset += _coordinatedCursor.cleanupEdgeEvents;
  _coordinatedXCleanupOffset += _coordinatedCursor.xCleanupEdges;
  _coordinatedYCleanupOffset += _coordinatedCursor.yCleanupEdges;
}

MotionResumeStatus Gantry::_failCoordinatedResume(
    CoordinatedStartStatus status) {
  taskENTER_CRITICAL();
  CoordinatedXyExecutor::TickResult fault{};
  (void)CoordinatedXyExecutor::forcePlannerFault(
      _coordinatedCursor, fault);
  ++_coordinatedResumeStartFailures;
  _coordinatedStartStatus = status;
  _finishCoordinatedHardware(true);
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
  CoordinatedXyIsrInstrumentation::finishWithoutSample(
      _coordinatedTiming, gantryCycleNow(), true);
#endif
  taskEXIT_CRITICAL();
  xEventGroupSetBits(Orchestrator::getDoneEvents(),
                     BIT_STEPPER1_DONE | BIT_STEPPER2_DONE);
  return MotionResumeStatus::Failed;
}

bool Gantry::_rearmCoordinatedDriversForResume(bool rearmX, bool rearmY) {
  Stepper* sx = _coordinatedX;
  Stepper* sy = _coordinatedY;
  const bool axesValid = (!rearmX || sx != nullptr) && (!rearmY || sy != nullptr);
  const bool stepsLow = axesValid &&
      (!rearmX || sx->stepIsLow()) && (!rearmY || sy->stepIsLow());
  if (!stepsLow) {
    if (rearmX && sx != nullptr) sx->disableMotor();
    if (rearmY && sy != nullptr) sy->disableMotor();
    ++_coordinatedResumeDriverRearmFailures;
    return false;
  }

  if (rearmX) sx->disableMotor();
  if (rearmY) sy->disableMotor();
  vTaskDelay(pdMS_TO_TICKS(MotionResumePolicy::kDriverDisablePulseMs));
  const bool disabled =
      (!rearmX || sx->enableOutputsDeassertedForDiagnostics()) &&
      (!rearmY || sy->enableOutputsDeassertedForDiagnostics());

  if (rearmX) sx->enableMotor();
  if (rearmY) sy->enableMotor();
  vTaskDelay(pdMS_TO_TICKS(MotionResumePolicy::kDriverPoweredSettleMs));
  const bool ready = disabled &&
      (!rearmX || (sx->enableOutputsAssertedForDiagnostics() && sx->stepIsLow())) &&
      (!rearmY || (sy->enableOutputsAssertedForDiagnostics() && sy->stepIsLow()));
  if (!ready) {
    if (rearmX) sx->disableMotor();
    if (rearmY) sy->disableMotor();
    ++_coordinatedResumeDriverRearmFailures;
    return false;
  }

  ++_coordinatedResumeDriverRearmCount;
  return true;
}

MotionResumeStatus Gantry::_resumeCoordinatedTask() {
  Stepper* sx = _coordinatedX;
  Stepper* sy = _coordinatedY;
  if (sx == nullptr || sy == nullptr || _coordinatedMasterTimer == nullptr) {
    return _failCoordinatedResume(CoordinatedStartStatus::HardwareMismatch);
  }

  int32_t currentX = 0;
  int32_t currentY = 0;
  int32_t targetX = 0;
  int32_t targetY = 0;
  taskENTER_CRITICAL();
  if (_coordinatedCursor.pendingControl ==
          CoordinatedXyExecutor::PendingControl::Pause ||
      (_coordinatedCursor.state == CoordinatedXyExecutor::State::Running &&
       !_coordinatedTimerOwned)) {
    taskEXIT_CRITICAL();
    return MotionResumeStatus::Deferred;
  }
  if (_coordinatedCursor.state != CoordinatedXyExecutor::State::Paused ||
      !_coordinatedTimerOwned) {
    taskEXIT_CRITICAL();
    return MotionResumeStatus::Failed;
  }
  currentX = sx->_pos;
  currentY = sy->_pos;
  targetX = sx->_targetPos;
  targetY = sy->_targetPos;
  taskEXIT_CRITICAL();

  const MotionResumePolicy::RemainingMove xRemaining =
      MotionResumePolicy::remainingMove(currentX, targetX);
  const MotionResumePolicy::RemainingMove yRemaining =
      MotionResumePolicy::remainingMove(currentY, targetY);
  if (!xRemaining.valid || !yRemaining.valid) {
    return _failCoordinatedResume(CoordinatedStartStatus::PositionOutOfRange);
  }

  const int64_t edgeDx = xRemaining.positive
      ? static_cast<int64_t>(MotionUnitScale::toCoordinatedActiveEdges(
            xRemaining.magnitude))
      : -static_cast<int64_t>(MotionUnitScale::toCoordinatedActiveEdges(
            xRemaining.magnitude));
  const int64_t edgeDy = yRemaining.positive
      ? static_cast<int64_t>(MotionUnitScale::toCoordinatedActiveEdges(
            yRemaining.magnitude))
      : -static_cast<int64_t>(MotionUnitScale::toCoordinatedActiveEdges(
            yRemaining.magnitude));

  auto accelerationLimit = [](Stepper* stepper) -> uint32_t {
    const float acceleration = stepper->accelStepsPerSec2();
    if (!std::isfinite(acceleration) || acceleration < 1.0f ||
        acceleration > static_cast<float>(std::numeric_limits<uint32_t>::max())) {
      return 0u;
    }
    return static_cast<uint32_t>(acceleration);
  };

  CoordinatedXyPlanner::PlanRequest request{};
  request.deltaX = edgeDx;
  request.deltaY = edgeDy;
  request.requestedMasterRateHz = _coordinatedRequestedRateHz;
  request.initialMasterRateHz = MotionResumePolicy::selectStartRateHz(
      _coordinatedRequestedRateHz);
  request.xLimits = {sx->maxSpeedHz(), accelerationLimit(sx)};
  request.yLimits = {sy->maxSpeedHz(), accelerationLimit(sy)};
  request.timer = {
      gantryTimerInputHz(sx->_htim, sx->_prescaler),
      gantryTimerMaxArr(sx->_htim),
      2000u,
  };

  CoordinatedXyPlanner::CoordinatedXyPlan plan{};
  const CoordinatedXyPlanner::PlanStatus planStatus =
      CoordinatedXyPlanner::prepare(request, plan);
  if (planStatus != CoordinatedXyPlanner::PlanStatus::Ready &&
      planStatus != CoordinatedXyPlanner::PlanStatus::Immediate) {
    return _failCoordinatedResume(CoordinatedStartStatus::InvalidPlan);
  }

  const bool xParticipates = plan.xEdges != 0u;
  const bool yParticipates = plan.yEdges != 0u;
  const bool xDirection =
      plan.xDirection == CoordinatedXyPlanner::Direction::Positive;
  const bool yDirection =
      plan.yDirection == CoordinatedXyPlanner::Direction::Positive;
  auto limitBlocksResume = [](Stepper* stepper,
                              bool participates,
                              bool direction) {
    if (!participates) return false;
    if (direction != stepper->_homeTowardLimitDir &&
        stepper->_isLimitAsserted()) {
      return false;
    }
    if (direction == stepper->_homeTowardLimitDir &&
        stepper->_limitDebounceIgnoreUntilRelease &&
        !stepper->_confirmReleasedForNextApproach(nullptr)) {
      return true;
    }
    return stepper->_sampleLimitStable(nullptr).stable;
  };
  if (limitBlocksResume(sx, xParticipates, xDirection) ||
      limitBlocksResume(sy, yParticipates, yDirection)) {
    return _failCoordinatedResume(CoordinatedStartStatus::LimitAsserted);
  }

  bool xStepHigh = false;
  bool yStepHigh = false;
  if (!sx->_readCoordinatedStepHigh(xStepHigh) ||
      !sy->_readCoordinatedStepHigh(yStepHigh) ||
      xStepHigh || yStepHigh) {
    return _failCoordinatedResume(CoordinatedStartStatus::HardwareMismatch);
  }

  if (planStatus == CoordinatedXyPlanner::PlanStatus::Immediate) {
    CoordinatedXyExecutor::Cursor completed{};
    if (CoordinatedXyExecutor::arm(plan, completed) !=
        CoordinatedXyExecutor::ArmStatus::Immediate) {
      return _failCoordinatedResume(CoordinatedStartStatus::InvalidPlan);
    }
    taskENTER_CRITICAL();
    _accumulateCoordinatedSegment();
    _coordinatedPlan = plan;
    _coordinatedCursor = completed;
    ++_coordinatedResumeCount;
    _coordinatedResumeStartRateHz = request.initialMasterRateHz;
    _coordinatedResumeStartArr = 0u;
    _finishCoordinatedHardware(false, true);
    taskEXIT_CRITICAL();
    xEventGroupSetBits(Orchestrator::getDoneEvents(),
                       BIT_STEPPER1_DONE | BIT_STEPPER2_DONE);
    return MotionResumeStatus::Ready;
  }

  if (!_rearmCoordinatedDriversForResume(xParticipates, yParticipates)) {
    return _failCoordinatedResume(CoordinatedStartStatus::HardwareMismatch);
  }
  if (limitBlocksResume(sx, xParticipates, xDirection) ||
      limitBlocksResume(sy, yParticipates, yDirection)) {
    return _failCoordinatedResume(CoordinatedStartStatus::LimitAsserted);
  }

  if (!gantryCycleCounterReady() ||
      plan.targetArr < CoordinatedXyTimerSchedulePolicy::kConditionalGuardTicks) {
    return _failCoordinatedResume(CoordinatedStartStatus::HardwareMismatch);
  }

  CoordinatedXyExecutor::Cursor executorCursor{};
  if (CoordinatedXyExecutor::arm(plan, executorCursor) !=
      CoordinatedXyExecutor::ArmStatus::Ready) {
    return _failCoordinatedResume(CoordinatedStartStatus::InvalidPlan);
  }

  taskENTER_CRITICAL();
  if (_coordinatedCursor.state != CoordinatedXyExecutor::State::Paused ||
      sx->_pos != currentX || sy->_pos != currentY) {
    taskEXIT_CRITICAL();
    return MotionResumeStatus::Deferred;
  }
  _accumulateCoordinatedSegment();
  sx->_prepareCoordinatedAxis(xParticipates, xDirection, targetX);
  sy->_prepareCoordinatedAxis(yParticipates, yDirection, targetY);
  _coordinatedPlan = plan;
  _coordinatedCursor = executorCursor;
  ++_coordinatedResumeCount;
  _coordinatedResumeStartRateHz = request.initialMasterRateHz;
  _coordinatedResumeStartArr = executorCursor.cachedEvent.arr;
  _resetCoordinatedInstrumentation(executorCursor.cachedEvent.arr);

  __HAL_TIM_SET_PRESCALER(_coordinatedMasterTimer, sx->_prescaler);
  _coordinatedProgrammedArr = executorCursor.cachedEvent.arr;
  __HAL_TIM_SET_AUTORELOAD(
      _coordinatedMasterTimer, executorCursor.cachedEvent.arr);
  __HAL_TIM_SET_COUNTER(_coordinatedMasterTimer, 0u);
  __HAL_TIM_CLEAR_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE);
  NVIC_ClearPendingIRQ(TIM2_IRQn);
  const CoordinatedXyExecutor::ControlDisposition startDisposition =
      CoordinatedXyExecutor::start(_coordinatedCursor);
  taskEXIT_CRITICAL();

  if (startDisposition != CoordinatedXyExecutor::ControlDisposition::Deferred ||
      HAL_TIM_Base_Start_IT(_coordinatedMasterTimer) != HAL_OK) {
    return _failCoordinatedResume(CoordinatedStartStatus::HardwareMismatch);
  }
  _coordinatedStartStatus = CoordinatedStartStatus::Started;
  return MotionResumeStatus::Ready;
}

bool Gantry::_cancelCoordinatedTask() {
  bool signalDone = false;
  taskENTER_CRITICAL();
  const bool wasPaused =
      _coordinatedCursor.state == CoordinatedXyExecutor::State::Paused;
  const CoordinatedXyExecutor::ControlDisposition disposition =
      CoordinatedXyExecutor::requestCancel(_coordinatedCursor);
  if (disposition == CoordinatedXyExecutor::ControlDisposition::StopNow) {
    _finishCoordinatedHardware(true);
#if LC_COORDINATED_XY_ISR_INSTRUMENTATION_ENABLE != 0
    CoordinatedXyIsrInstrumentation::finishWithoutSample(
        _coordinatedTiming, gantryCycleNow(), true);
#endif
    signalDone = true;
  } else if (disposition ==
                 CoordinatedXyExecutor::ControlDisposition::Deferred &&
             wasPaused && _coordinatedMasterTimer != nullptr) {
    const uint32_t cleanupArr = _coordinatedCursor.cachedEvent.arr;
    _coordinatedProgrammedArr = cleanupArr;
    __HAL_TIM_SET_AUTORELOAD(_coordinatedMasterTimer, cleanupArr);
    __HAL_TIM_SET_COUNTER(_coordinatedMasterTimer, 0u);
    __HAL_TIM_CLEAR_FLAG(_coordinatedMasterTimer, TIM_FLAG_UPDATE);
    NVIC_ClearPendingIRQ(TIM2_IRQn);
    (void)HAL_TIM_Base_Start_IT(_coordinatedMasterTimer);
  }
  taskEXIT_CRITICAL();
  if (signalDone) {
    xEventGroupSetBits(Orchestrator::getDoneEvents(),
                       BIT_STEPPER1_DONE | BIT_STEPPER2_DONE);
  }
  return disposition == CoordinatedXyExecutor::ControlDisposition::Deferred ||
         disposition == CoordinatedXyExecutor::ControlDisposition::StopNow;
}

void Gantry::pauseXYZMotors() {
  if (_instance != nullptr &&
      CoordinatedXyExecutor::isActive(_instance->_coordinatedCursor)) {
    _instance->_pauseCoordinatedTask();
    if (auto* z = Stepper::stepperZ()) z->pauseMove();
    return;
  }
  for (auto axis : { Stepper::X_AXIS, Stepper::Y_AXIS, Stepper::Z_AXIS }) {
	if (auto s = Stepper::getAxis(axis)) s->pauseMove();
  }
}
MotionResumeStatus Gantry::resumeXYZMotors() {
  if (_instance != nullptr &&
      CoordinatedXyExecutor::isActive(_instance->_coordinatedCursor)) {
    const MotionResumeStatus coordinated =
        _instance->_resumeCoordinatedTask();
    if (coordinated != MotionResumeStatus::Ready) return coordinated;
    if (auto* z = Stepper::stepperZ()) {
      const Stepper::DirectMoveStartStatus status = z->resumeMove();
      if (status != Stepper::DirectMoveStartStatus::Started &&
          status != Stepper::DirectMoveStartStatus::Immediate) {
        return MotionResumeStatus::Failed;
      }
    }
    return MotionResumeStatus::Ready;
  }
  MotionResumeStatus result = MotionResumeStatus::Ready;
  for (auto axis : { Stepper::X_AXIS, Stepper::Y_AXIS, Stepper::Z_AXIS }) {
	if (auto s = Stepper::getAxis(axis)) {
      const Stepper::DirectMoveStartStatus status = s->resumeMove();
      if (status != Stepper::DirectMoveStartStatus::Started &&
          status != Stepper::DirectMoveStartStatus::Immediate) {
        result = MotionResumeStatus::Failed;
      }
    }
  }
  return result;
}
void Gantry::cancelXYZMotors() {
  if (_instance != nullptr &&
      CoordinatedXyExecutor::isActive(_instance->_coordinatedCursor)) {
    (void)_instance->_cancelCoordinatedTask();
    if (auto* z = Stepper::stepperZ()) z->cancelMove();
    return;
  }
  for (auto axis : { Stepper::X_AXIS, Stepper::Y_AXIS, Stepper::Z_AXIS }) {
	if (auto s = Stepper::getAxis(axis)) s->cancelMove();
  }
}

CoordinatedXySnapshot Gantry::coordinatedSnapshot() const {
  CoordinatedXySnapshot snapshot{};
  taskENTER_CRITICAL();
  snapshot.startStatus = _coordinatedStartStatus;
  snapshot.state = _coordinatedCursor.state;
  snapshot.terminalReason = _coordinatedCursor.terminalReason;
  snapshot.requestedXEdges = _coordinatedRequestedXEdges;
  snapshot.requestedYEdges = _coordinatedRequestedYEdges;
  snapshot.emittedXEdges =
      _coordinatedXEdgeOffset + _coordinatedCursor.xActiveEdges;
  snapshot.emittedYEdges =
      _coordinatedYEdgeOffset + _coordinatedCursor.yActiveEdges;
  snapshot.masterEdges = _coordinatedPlan.masterEdges;
  snapshot.resumeCount = _coordinatedResumeCount;
  snapshot.resumeStartRateHz = _coordinatedResumeStartRateHz;
  snapshot.resumeStartArr = _coordinatedResumeStartArr;
  snapshot.resumeStartFailures = _coordinatedResumeStartFailures;
  snapshot.resumeDriverRearmCount = _coordinatedResumeDriverRearmCount;
  snapshot.resumeDriverRearmFailures =
      _coordinatedResumeDriverRearmFailures;
  snapshot.timer2Interrupts =
      _coordinatedTimer2Offset + _coordinatedCursor.timerInterrupts;
  snapshot.timer7Interrupts = _coordinatedTim7Interrupts;
  snapshot.plannedEdgeEvents =
      _coordinatedPlannedOffset + _coordinatedCursor.plannedEdgeEvents;
  snapshot.cleanupEdgeEvents =
      _coordinatedCleanupOffset + _coordinatedCursor.cleanupEdgeEvents;
  snapshot.xCleanupEdges =
      _coordinatedXCleanupOffset + _coordinatedCursor.xCleanupEdges;
  snapshot.yCleanupEdges =
      _coordinatedYCleanupOffset + _coordinatedCursor.yCleanupEdges;
  snapshot.xSpacingViolations = _coordinatedCursor.xSpacingViolations;
  snapshot.ySpacingViolations = _coordinatedCursor.ySpacingViolations;
  snapshot.arrMin = _coordinatedArrMin;
  snapshot.arrMax = _coordinatedArrMax;
  snapshot.pendingUpdateCount = _coordinatedPendingUpdateCount;
  snapshot.timerRearmCount = _coordinatedTimerRearmCount;
  snapshot.timerRearmPendingCount = _coordinatedTimerRearmPendingCount;
  snapshot.timerRearmDelayMaxCycles = _coordinatedTimerRearmDelayMaxCycles;
  snapshot.conditionalDecisionCount = _coordinatedConditionalDecisionCount;
  snapshot.conditionalDecisionMissingCount =
      _coordinatedConditionalDecisionMissingCount;
  snapshot.conditionalNonRearmSlackMinTicks =
      _coordinatedConditionalNonRearmSlackMinTicks;
  snapshot.timerScheduleSaturationFlags =
      _coordinatedTimerScheduleSaturationFlags;
  snapshot.selectedMasterRateHz = _coordinatedPlan.masterRateHz;
#if LC_GANTRY_TIMING
  snapshot.timerHz = _coordinatedPlan.timer.inputClockHz;
#endif
  snapshot.selectedMasterAccelerationEdgesPerSec2 =
      _coordinatedPlan.masterAccelerationEdgesPerSec2;
  snapshot.accelerationEdges = _coordinatedPlan.accelerationEdges;
  snapshot.cruiseEdges = _coordinatedPlan.cruiseEdges;
  snapshot.decelerationEdges = _coordinatedPlan.decelerationEdges;
  snapshot.triangular = _coordinatedPlan.triangular;
  snapshot.timing = CoordinatedXyIsrInstrumentation::makeSnapshot(
      _coordinatedTiming);
  snapshot.maskChecksum = _coordinatedCursor.maskChecksum;
  snapshot.arrChecksum = _coordinatedCursor.arrChecksum;
  snapshot.timerOwned = _coordinatedTimerOwned;
  if (_coordinatedX != nullptr) {
    snapshot.xPosition = _coordinatedX->_pos;
    snapshot.xTarget = _coordinatedX->_targetPos;
    snapshot.xStepLow = _coordinatedX->_coordinatedStepIsLow();
  }
  if (_coordinatedY != nullptr) {
    snapshot.yPosition = _coordinatedY->_pos;
    snapshot.yTarget = _coordinatedY->_targetPos;
    snapshot.yStepLow = _coordinatedY->_coordinatedStepIsLow();
  }
  taskEXIT_CRITICAL();
  snapshot.durationErrorBasisPoints =
      CoordinatedXyIsrInstrumentation::durationErrorBasisPoints(
          snapshot.timing,
          HAL_RCC_GetHCLKFreq(),
          _coordinatedPlan.timer.inputClockHz);
  snapshot.doneBits = static_cast<uint32_t>(
      xEventGroupGetBits(Orchestrator::getDoneEvents()));
  return snapshot;
}

GantryPosition Gantry::getPosition() const {
  return {
    MX_STEPPERX_GetPos(),
    MX_STEPPERY_GetPos(),
    MX_STEPPERZ_GetPos()
  };
}

//----------------------------------------------------------------------
// C API
extern "C" {

void MX_GANTRY_Init(void) {
  // make sure each Stepper is configured first
  static Gantry g;
  g.begin();

  MX_STEPPERX_Init();
  MX_STEPPERY_Init();
  MX_STEPPERZ_Init();
}

void MX_GANTRY_MoveBy(int32_t dx, int32_t dy, int32_t dz, uint32_t feedHz) {
  Gantry::instance()->moveBy(dx, dy, dz, feedHz);
}

void MX_GANTRY_MoveTo(int32_t x, int32_t y, int32_t z, uint32_t feedHz) {
  Gantry::instance()->moveTo(x, y, feedHz);
}

} // extern "C"


