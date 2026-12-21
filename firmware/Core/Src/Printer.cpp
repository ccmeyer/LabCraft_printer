/*
 * Printer.cpp
 *
 *  Created on: Jun 20, 2025
 *      Author: conar
 */
#include "Printer.h"
#include "Orchestrator.h"
#include "PressureRegulator.h"
#include "PressureQualification.h"
#include "PressureLimitTrial.h"
#include "stm32f4xx_hal.h"
#include "FreeRTOS.h"
#include "queue.h"
#include "task.h"
#include "Gripper.h"

// CubeMX-generated timer handles
extern TIM_HandleTypeDef htim9; // APB2, TIM9
#if (LC_PRESSURE_PORTS > 1)
// Only needed on dual-channel builds
extern TIM_HandleTypeDef htim4; // APB1, TIM4

#endif

// singleton pointer
static Printer* _printerInstance = nullptr;

namespace {

constexpr uint32_t kTimer16MaxTicks = 65535u;

uint32_t alternateForTimer(TIM_HandleTypeDef* htim) {
  if (htim == nullptr) return 0u;
  if (htim->Instance == TIM4) return GPIO_AF2_TIM4;
  if (htim->Instance == TIM9) return GPIO_AF3_TIM9;
  return 0u;
}

void restoreValvePinAlternate(TIM_HandleTypeDef* htim, GPIO_TypeDef* port, uint16_t pin) {
  if (htim == nullptr || port == nullptr || pin == 0u) return;
  const uint32_t alternate = alternateForTimer(htim);
  if (alternate == 0u) return;
  GPIO_InitTypeDef gpio{};
  gpio.Pin = pin;
  gpio.Mode = GPIO_MODE_AF_PP;
  gpio.Pull = GPIO_PULLDOWN;
  gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
  gpio.Alternate = alternate;
  HAL_GPIO_Init(port, &gpio);
}

bool configureValveTimerLongPulse(TIM_HandleTypeDef* htim,
                                  uint32_t channel,
                                  GPIO_TypeDef* port,
                                  uint16_t pin,
                                  uint32_t normalPrescaler,
                                  uint32_t pulseMs,
                                  uint32_t tickUs) {
  if (htim == nullptr || port == nullptr || pin == 0u) {
    return false;
  }
  if (pulseMs == 0u || tickUs == 0u) {
    return false;
  }
  const uint64_t pulseTicks = ((static_cast<uint64_t>(pulseMs) * 1000ULL) + tickUs - 1ULL) /
                              static_cast<uint64_t>(tickUs);
  const uint64_t periodTicks = pulseTicks * 2ULL;
  if (pulseTicks == 0ULL || periodTicks == 0ULL || periodTicks > (static_cast<uint64_t>(kTimer16MaxTicks) + 1ULL)) {
    return false;
  }
  const uint64_t prescalerTicks = (static_cast<uint64_t>(normalPrescaler) + 1ULL) *
                                  static_cast<uint64_t>(tickUs);
  if (prescalerTicks == 0ULL || prescalerTicks > (static_cast<uint64_t>(kTimer16MaxTicks) + 1ULL)) {
    return false;
  }

  restoreValvePinAlternate(htim, port, pin);
  HAL_TIM_OnePulse_Stop(htim, channel);
  HAL_TIM_PWM_Stop(htim, channel);
  __HAL_TIM_DISABLE(htim);

  htim->Init.Prescaler = static_cast<uint32_t>(prescalerTicks - 1ULL);
  htim->Init.Period = static_cast<uint32_t>(periodTicks - 1ULL);
  htim->Init.CounterMode = TIM_COUNTERMODE_UP;
  htim->Init.ClockDivision = TIM_CLOCKDIVISION_DIV1;
  htim->Init.RepetitionCounter = 0;
  if (HAL_TIM_Base_Init(htim) != HAL_OK) {
    return false;
  }
  if (HAL_TIM_OnePulse_Init(htim, TIM_OPMODE_SINGLE) != HAL_OK) {
    return false;
  }

  TIM_OC_InitTypeDef sConfigOC = {0};
  sConfigOC.OCMode = TIM_OCMODE_PWM1;
  sConfigOC.Pulse = static_cast<uint32_t>(pulseTicks);
  sConfigOC.OCPolarity = TIM_OCPOLARITY_LOW;
  sConfigOC.OCFastMode = TIM_OCFAST_DISABLE;
  if (HAL_TIM_PWM_ConfigChannel(htim, &sConfigOC, channel) != HAL_OK) {
    return false;
  }

  __HAL_TIM_SET_COUNTER(htim, 0);
  return true;
}

bool startValveTimer(TIM_HandleTypeDef* htim, uint32_t channel) {
  if (!htim || (htim->Instance->CR1 & (TIM_CR1_CEN | TIM_CR1_OPM)) != TIM_CR1_OPM) {
    return false;
  }
  // Latch the preloaded compare after programming the new width, including
  // the first shot. Clear the software update before watching for rollover.
  htim->Instance->EGR = TIM_EGR_UG;
  __HAL_TIM_DISABLE_IT(htim, TIM_IT_CC1);
  __HAL_TIM_CLEAR_FLAG(htim, TIM_FLAG_CC1);
  __HAL_TIM_CLEAR_FLAG(htim, TIM_FLAG_UPDATE);
  __HAL_TIM_SET_COUNTER(htim, 0);
  if (htim->Instance->SR & TIM_SR_UIF) return false;
  // OPM was set by OnePulse_Init. PWM_Start enables the counter in software.
  return HAL_TIM_PWM_Start(htim, channel) == HAL_OK;
}

bool pulseClockRunning() {
  // Read only. Motion debounce owns this free-running 1 MHz timer.
  return (TIM5->CR1 & TIM_CR1_CEN) && TIM5->PSC == 89u && TIM5->ARR == UINT32_MAX;
}

#if LC_PRESSURE_QUALIFICATION == 1
// Keep the control sample off the cadence path's stack. A plain freshness
// rejection provides no independent readiness information, so log Mixed.
bool appPressureFresh(uint8_t port) {
  const auto* sensor = PressureSensor::instance();
  const bool fresh = sensor && sensor->getControlSample(port).freshAt(HAL_GetTick());
  if (!fresh) PressureProbe::missedFreshness(port);
  return fresh;
}
#endif

bool freshPressure(uint8_t port, PressureCadencePulse* row = nullptr) {
#if LC_PRESSURE_QUALIFICATION == 1
  if (!row) return appPressureFresh(port);
#else
  const auto* sensor = PressureSensor::instance();
  if (!row) return sensor && sensor->getControlSample(port).freshAt(HAL_GetTick());
#endif
  PressureAdmission sample{};
  const auto* reg = PressureRegulator::tryGet(port);
  if (!reg) return false;
  reg->isPressureOk(&sample);
  if (!sample.fresh) {
    row->observe(sample, false);
#if LC_PRESSURE_QUALIFICATION == 1
    PressureProbe::poll(port, sample, false);
#endif
  }
  return sample.fresh;
}

}  // namespace

bool Printer::valveTimersIdle() const {
  if (!_htimPrint || (_htimPrint->Instance->CR1 & TIM_CR1_CEN)) return false;
#if (LC_PRESSURE_PORTS > 1)
  return _htimRefuel && !(_htimRefuel->Instance->CR1 & TIM_CR1_CEN);
#else
  return true;
#endif
}

bool Printer::clearTimerFaultIfIdle() {
  taskENTER_CRITICAL();
  const bool cleared = !_commandActive && !_preparingValve &&
      !_diagnosticLongPulseActive && valveTimersIdle();
  if (cleared) _timerFailed = false;
  taskEXIT_CRITICAL();
  return cleared;
}

bool Printer::startPressurePulses(bool print, bool refuel, bool requireReady, PressureCadencePulse* row) {
  PressureAdmission sample{};
#if LC_PRESSURE_QUALIFICATION == 1
  uint32_t startTick = 0;
#endif
  auto eligible = [&](uint8_t port) {
    const auto* regulator = PressureRegulator::tryGet(port);
    if (!requireReady) return regulator && regulator->pressurePathAvailable() && freshPressure(port);
#if LC_PRESSURE_QUALIFICATION == 1
    // Observe the same decision. A synthetic cadence row here would also
    // change the lease checks and the valve admission path for app commands.
    const bool ok = regulator && regulator->isPressureOk(&sample);
#else
    const bool ok = regulator && regulator->isPressureOk(row ? &sample : nullptr);
#endif
    if (row) row->observe(sample, ok);
    return ok;
  };
  auto start = [this, requireReady](uint8_t port) {
    const bool ok = port == 0u ? startValveTimer(_htimPrint, _printChannel)
                               : startValveTimer(_htimRefuel, _refuelChannel);
    if (requireReady && !ok) _timerFailed = true;
    return ok;
  };
  taskENTER_CRITICAL();
  LC_PROBE_START();
  bool allowStart = !Orchestrator::regulatorBlocked() &&
      (!_trackedActive || !Orchestrator::instance()->dispenseInterrupted(_progress.session)) && !_timerFailed && valveTimersIdle() && (!requireReady ||
      (!PrinterControlPolicy::isCommandCancelled(_control, _activeGeneration) &&
       !(_pauseBeforePulse && _control.pauseRequested)));
  if (row) {
#if LC_STAGED_LIMIT
    if (limitTrial().active()) {
      auto* selected = PressureRegulator::tryGet(row->port);
      auto* drive = row->port ? Stepper::stepperR() : Stepper::stepperP();
      allowStart = allowStart && selected && drive && !selected->isValveOpen() &&
                   !(GPIOG->IDR & (GPIO_PIN_13 | GPIO_PIN_14)) &&
                   limitTrial().admit(row->port, drive->getPosition());
    }
#endif
#if LC_REDUCED_HOME
    allowStart = allowStart && reducedInterlocks(row->port, true) &&
        reducedHome().admit(reducedObservation(row->port));
#else
    const auto* sensor = PressureSensor::instance();
    allowStart = allowStart && Orchestrator::instance()->pressureSessionLive() && sensor && sensor->numPorts() == 2 && !sensor->isSafetyFaultLatched(0) &&
                 !sensor->isSafetyFaultLatched(1);
#endif
  }
  const bool started = allowStart && startEligiblePressurePulses(print, refuel, eligible, start);
  if (started && requireReady) {
    _pairedClock.started(TIM5->CNT);
#if LC_PRESSURE_QUALIFICATION == 1
    startTick = HAL_GetTick();
    if (row) row->timerStarted(sample, startTick, _pairedClock.lastUs);
#else
    if (row) row->timerStarted(sample, HAL_GetTick(), _pairedClock.lastUs);
#endif
  }
#if LC_PRESSURE_QUALIFICATION
  if (row && started) {
    // Observe the same port immediately after the timer starts. No logging in this section.
    row->position = (print ? Stepper::stepperP() : Stepper::stepperR())->getPosition();
    row->vent = PressureRegulator::tryGet(row->port)->isValveOpen();
#if LC_STAGED_LIMIT
    if (limitTrial().active())
      limitTrial().pulse(row->position, row->start, row->startUs, row->startAge);
#endif
#if LC_REDUCED_HOME
    reducedHome().started(row->port, row->position);
#endif
  }
#endif
  LC_PROBE_END(Admission);
#if LC_PRESSURE_QUALIFICATION == 1
  if (started && requireReady) PressureProbe::pulse(print ? 0 : 1, _pairedClock.lastUs);
#endif
  taskEXIT_CRITICAL();
#if LC_PRESSURE_QUALIFICATION == 1
  // Account for the final check after leaving the timer critical section.
  if (started && requireReady)
    PressureProbe::started(print ? 0 : 1, sample, startTick, _pairedClock.lastUs);
  else if (requireReady && allowStart)
    PressureProbe::poll(print ? 0 : 1, sample, false);
#endif
  return started;
}

Printer* Printer::instance() {
  return _printerInstance;
}

Printer::Printer() = default;

bool Printer::beginCadenceTrace() {
  if (!idleForSensorDiagnostic() || _cadence.active) return false;
  _cadence.size = 0;
  _cadence.overflow = false;
  _cadence.active = true;
  return true;
}

const PressureCadence& Printer::endCadenceTrace() {
  _cadence.active = false;
  return _cadence;
}

void Printer::begin(
    TIM_HandleTypeDef* refuelTimer,
	uint32_t		   refuelChannel,
    GPIO_TypeDef*      refuelPort, uint16_t refuelPin,
    TIM_HandleTypeDef* printTimer,
	uint32_t		   printChannel,
    GPIO_TypeDef*      printPort,  uint16_t printPin,
    uint32_t           printPulseUs,
    uint32_t           refuelPulseUs
) {
  _printerInstance = this;

  _htimRefuel = refuelTimer;
  _refuelChannel = refuelChannel;
  _refuelPort = refuelPort;  _refuelPin = refuelPin;
  _htimPrint  = printTimer;
  _printChannel = printChannel;
  _printPort  = printPort;   _printPin  = printPin;
  _printPulseUs  = printPulseUs;
  _refuelPulseUs = refuelPulseUs;
  _normalPrintPrescaler = _htimPrint ? _htimPrint->Init.Prescaler : 0u;
  _normalRefuelPrescaler = _htimRefuel ? _htimRefuel->Init.Prescaler : 0u;

  // Create queue and task
  _queue = xQueueCreate(8, sizeof(DispenseCommand));
  // The nested valve-admission path alone can reserve 800 bytes. Budget
  // context saves and future call depth without drawing on the RTOS heap.
  static StackType_t printerStack[384];
  static StaticTask_t printerTask;
  _taskHandle = xTaskCreateStatic(taskEntry, "PRNT", 384, this,
                                  tskIDLE_PRIORITY + 1, printerStack, &printerTask);
}

bool Printer::configureTimerPrint() {
	if (!_htimPrint) return false;
    restoreValvePinAlternate(_htimPrint, _printPort, _printPin);

    TIM_OC_InitTypeDef sConfigOC = {0};

    // 1) Update base timer parameters
    _htimPrint->Init.Prescaler         = _normalPrintPrescaler;
    _htimPrint->Init.Period            = (_printPulseUs*2) - 1;  // Set the period (time for one pulse)
    _htimPrint->Init.CounterMode       = TIM_COUNTERMODE_UP;
    _htimPrint->Init.ClockDivision     = TIM_CLOCKDIVISION_DIV1;
    _htimPrint->Init.RepetitionCounter = 0;
    if (HAL_TIM_Base_Init(_htimPrint) != HAL_OK) return false;

    // 2) Re-enable one-pulse mode on EVERY reconfigure
    if (HAL_TIM_OnePulse_Init(_htimPrint, TIM_OPMODE_SINGLE) != HAL_OK) return false;

    // 3) Set up PWM1 compare value
    sConfigOC.OCMode     = TIM_OCMODE_PWM1;
    sConfigOC.Pulse      = _printPulseUs;         // CCR
    sConfigOC.OCPolarity = TIM_OCPOLARITY_LOW;
    sConfigOC.OCFastMode = TIM_OCFAST_DISABLE;
    return HAL_TIM_PWM_ConfigChannel(_htimPrint, &sConfigOC, _printChannel) == HAL_OK;
}

bool Printer::configureTimerRefuel() {
#if (LC_PRESSURE_PORTS > 1)
  if (!_htimRefuel) return false;
  restoreValvePinAlternate(_htimRefuel, _refuelPort, _refuelPin);

  TIM_OC_InitTypeDef sConfigOC = {0};

  _htimRefuel->Init.Period            = (_refuelPulseUs * 2) - 1;
  _htimRefuel->Init.Prescaler         = _normalRefuelPrescaler;
  _htimRefuel->Init.CounterMode       = TIM_COUNTERMODE_UP;
  _htimRefuel->Init.ClockDivision     = TIM_CLOCKDIVISION_DIV1;
  _htimRefuel->Init.RepetitionCounter = 0;
  if (HAL_TIM_Base_Init(_htimRefuel) != HAL_OK) return false;

  if (HAL_TIM_OnePulse_Init(_htimRefuel, TIM_OPMODE_SINGLE) != HAL_OK) return false;

  sConfigOC.OCMode     = TIM_OCMODE_PWM1;
  sConfigOC.Pulse      = _refuelPulseUs;
  sConfigOC.OCPolarity = TIM_OCPOLARITY_LOW;
  sConfigOC.OCFastMode = TIM_OCFAST_DISABLE;
  return HAL_TIM_PWM_ConfigChannel(_htimRefuel, &sConfigOC, _refuelChannel) == HAL_OK;
#else
  return false;
#endif
}

void Printer::enqueue(
    uint16_t count,
    uint16_t rateHz,
    PulseMode mode,
    uint32_t completionBit,
    bool flashOnLast,
    uint32_t flashCycleId,
    TickType_t gateWaitTimeoutTicks) {
  (void)enqueueWithTimeout(
      count,
      rateHz,
      mode,
      portMAX_DELAY,
      completionBit,
      flashOnLast,
      flashCycleId,
      gateWaitTimeoutTicks);
}

bool Printer::enqueueWithTimeout(
    uint16_t count,
    uint16_t rateHz,
    PulseMode mode,
    TickType_t timeoutTicks,
    uint32_t completionBit,
    bool flashOnLast,
    uint32_t flashCycleId,
    TickType_t gateWaitTimeoutTicks) {
  if (_queue == nullptr) {
    return false;
  }
  DispenseCommand cmd{
      count,
      rateHz,
      mode,
      false,
      completionBit,
      flashOnLast,
      flashCycleId,
      gateWaitTimeoutTicks,
      PrinterControlPolicy::captureCommandGeneration(_control)};
  if (xQueueSend(_queue, &cmd, 0) == pdTRUE) {
    return true;
  }
  if (timeoutTicks == 0) {
    return false;
  }
  const TickType_t start = xTaskGetTickCount();
  while ((xTaskGetTickCount() - start) < timeoutTicks) {
    vTaskDelay(1);
    if (xQueueSend(_queue, &cmd, 0) == pdTRUE) {
      return true;
    }
  }
  return false;
}

bool Printer::enqueueTracked(uint16_t count, uint16_t rateHz, uint32_t session, uint32_t sequence) {
  taskENTER_CRITICAL();
  if (!_queue || _trackedQueued || _trackedActive ||
      session != Orchestrator::instance()->dispenseSession()) {
    taskEXIT_CRITICAL();
    return false;
  }
  _progress = DispenseReceipt::begin(session, sequence, count);
  DispenseCommand cmd{count, rateHz, PulseMode::BOTH, true, BIT_PRINTING_DONE,
      false, 0, portMAX_DELAY, PrinterControlPolicy::captureCommandGeneration(_control)};
  _trackedQueued = xQueueSend(_queue, &cmd, 0) == pdTRUE;
  const bool queued = _trackedQueued;
  if (!queued) {
    _progress.finish(DispenseReceipt::Rejected);
    _receipt = _progress;
  }
  taskEXIT_CRITICAL();
  return queued;
}

void Printer::setDiagnosticReadyTimeout(bool enabled, uint32_t timeoutMs) {
  _diagReadyTimeoutEnabled = enabled;
  _diagReadyTimeoutTicks = enabled ? pdMS_TO_TICKS(timeoutMs) : 0;
  if (_diagReadyTimeoutEnabled && _diagReadyTimeoutTicks == 0) {
    _diagReadyTimeoutTicks = 1;
  }
}

bool Printer::isBusy() const {
  return _remaining > 0;
}

uint32_t Printer::getTotalDispensed() const {
  return _totalDispensed;
}

uint32_t Printer::getRemaining() const {
  return _remaining;
}

void Printer::recordDispenseResult(PrinterDispenseResult result, const DispenseCommand& cmd) {
  if (cmd.tracked) {
    taskENTER_CRITICAL();
    auto reason = DispenseReceipt::Cancelled;
    if (result == PrinterDispenseResult::TimerFailed) reason = DispenseReceipt::Timer;
    else if (Orchestrator::regulatorBlocked()) reason = DispenseReceipt::Regulator;
    else if (result == PrinterDispenseResult::GateTimeout) reason = DispenseReceipt::Gate;
    else if (result == PrinterDispenseResult::Completed &&
             !Orchestrator::instance()->dispenseInterrupted(_progress.session) &&
             !PrinterControlPolicy::isCommandCancelled(_control, cmd.controlGeneration))
      reason = DispenseReceipt::Complete;
    _progress.finish(reason);
    _receipt = _progress;
    _trackedActive = false;
    taskEXIT_CRITICAL();
  }
  // Camera work has its own event bit and must not overwrite a pending host verdict.
  if (cmd.completionBit == BIT_PRINTING_DONE) _hostResult = result;
  _lastDispenseResult = result;
  _lastDispenseResultCycleId = cmd.flashCycleId;
}

void Printer::taskEntry(void* pv) {
  static_cast<Printer*>(pv)->taskLoop();
  vTaskDelete(nullptr);
}

void Printer::taskLoop() {
  DispenseCommand cmd;
  for (;;) {
    if (xQueueReceive(_queue, &cmd, portMAX_DELAY) == pdTRUE) {

      if (cmd.tracked) {
        taskENTER_CRITICAL();
        // CLEAR can win between xQueueReceive and the task taking ownership.
        if (PrinterControlPolicy::isCommandCancelled(_control, cmd.controlGeneration)) {
          taskEXIT_CRITICAL();
          continue;
        }
        _trackedQueued = false;
        _trackedActive = true;
        _commandActive = true;
        taskEXIT_CRITICAL();
      } else {
        _commandActive = true;
      }
      _activeGeneration = cmd.controlGeneration;
      _remaining = cmd.count;
      bool internalCancelRequested = false;
      PrinterDispenseResult commandResult = PrinterDispenseResult::Completed;
      auto commandCancelled = [&]() {
        return Orchestrator::regulatorBlocked() || _timerFailed || internalCancelRequested ||
               (cmd.tracked && Orchestrator::instance()->dispenseInterrupted(_progress.session)) ||
               PrinterControlPolicy::isCommandCancelled(_control, cmd.controlGeneration);
      };
      auto waitAtDropletBoundary = [&]() {
        while (PrinterControlPolicy::shouldPauseAtDropletBoundary(
            _control, cmd.controlGeneration, _remaining)) {
          PrinterControlPolicy::acknowledgePause(_control, true);
#if LC_STAGED_LIMIT
          if (limitTrial().phase == PressureLimitTrial::Returning) limitTrial().paused = true;
#endif
#if LC_REDUCED_HOME
          taskENTER_CRITICAL();
          if (reducedHome().phase == ReducedHomeTrial::Phase::Homing) reducedHome().paused = true;
          taskEXIT_CRITICAL();
#endif
          (void)ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        }
        PrinterControlPolicy::acknowledgePause(_control, false);
        return _remaining > 0 && !commandCancelled();
      };

      // Apply per-command frequency if provided
      if (cmd.rateHz > 0) {
        _dispenseHz = cmd.rateHz;
      }

      // --- wait for any in-flight gripper refresh to finish and
      //             then hold the vacuum window for the entire job.
      bool printingHoldsGate = false;
      const TickType_t gateWaitStart = xTaskGetTickCount();
      TickType_t gatePollTicks = pdMS_TO_TICKS(10u);
      if (gatePollTicks == 0u) gatePollTicks = 1u;
      for (;;) {
        if (!waitAtDropletBoundary()) {
          break;
        }
        TickType_t waitTicks = gatePollTicks;
        if (cmd.gateWaitTimeoutTicks != portMAX_DELAY) {
          const TickType_t elapsed = xTaskGetTickCount() - gateWaitStart;
          if (elapsed >= cmd.gateWaitTimeoutTicks) {
            waitTicks = 0u;
          } else {
            const TickType_t remainingWait = cmd.gateWaitTimeoutTicks - elapsed;
            if (waitTicks > remainingWait) waitTicks = remainingWait;
          }
        }
        if (Gripper::instance().lockVacuumGate(waitTicks)) {
          printingHoldsGate = true;
          break;
        }
        if (cmd.gateWaitTimeoutTicks != portMAX_DELAY &&
            (xTaskGetTickCount() - gateWaitStart) >= cmd.gateWaitTimeoutTicks) {
          break;
        }
      }
      if (!printingHoldsGate) {
        recordDispenseResult(commandCancelled()
            ? PrinterDispenseResult::Cancelled
            : PrinterDispenseResult::GateTimeout,
            cmd);
        _remaining = 0;
        if (cmd.completionBit != 0u) {
          xEventGroupSetBits(Orchestrator::getDoneEvents(), cmd.completionBit);
        }
        _commandActive = false;
        continue;
      }

      // A gripper pulse perturbs droplet volume briefly. Hold the vacuum gate
      // while waiting so no other gripper action can move the cooldown anchor,
      // but remain responsive to pause/cancel notifications.
      while (!commandCancelled()) {
        if (!waitAtDropletBoundary()) {
          break;
        }
        const uint32_t cooldownMs =
            Gripper::instance().remainingDispenseCooldownMs();
        if (cooldownMs == 0u) {
          break;
        }
        TickType_t waitTicks = pdMS_TO_TICKS(cooldownMs);
        if (waitTicks == 0u) waitTicks = 1u;
        if (waitTicks > gatePollTicks) waitTicks = gatePollTicks;
        (void)ulTaskNotifyTake(pdTRUE, waitTicks);
      }
      if (commandCancelled()) {
        Gripper::instance().unlockVacuumGate();
        recordDispenseResult(PrinterDispenseResult::Cancelled, cmd);
        _remaining = 0;
        if (cmd.completionBit != 0u) {
          xEventGroupSetBits(Orchestrator::getDoneEvents(), cmd.completionBit);
        }
        PrinterControlPolicy::acknowledgePause(_control, false);
        _commandActive = false;
        continue;
      }

      const uint32_t rateHz = (_dispenseHz == 0u) ? 1u : _dispenseHz;
      TickType_t periodTicks = pdMS_TO_TICKS(1000u / rateHz);
      if (periodTicks == 0) periodTicks = 1;
      const bool paired = cmd.mode == PulseMode::BOTH && LC_PRESSURE_PORTS > 1;
#if LC_PRESSURE_QUALIFICATION == 1
      PressureProbe::newTrain(paired && rateHz == 20u && cmd.count == (_cadence.active ? 10u : 200u)
                              ? cmd.count : 0u);
#endif
      const uint32_t spacingUs = paired ? PairedPulseClock::intervalUs(rateHz) :
#if LC_STAGED_LIMIT
          limitTrial().active() ? 50000u :
#endif
          0u;
      TickType_t nextPhaseTick = xTaskGetTickCount();
      const TickType_t readyPollTicks = pdMS_TO_TICKS(2);

      auto delayUntil = [&](TickType_t targetTick, bool honorPause) {
        for (;;) {
          if (commandCancelled()) {
            return false;
          }
          if (honorPause && _control.pauseRequested) {
            return false;
          }
          const TickType_t now = xTaskGetTickCount();
          if (static_cast<int32_t>(targetTick - now) <= 0) {
            return true;
          }
          (void)ulTaskNotifyTake(pdTRUE, targetTick - now);
        }
      };
      // Wait outside the critical section. A stuck valve or a stopped
      // microsecond clock cannot keep the command alive indefinitely.
      auto waitForWindow = [&](uint32_t intervalUs, bool prepareRefuel, bool finishing = false) {
        const TickType_t begin = xTaskGetTickCount();
        // Once armed, drain the one-shot even on cancel. Never admit a new start here.
        while (finishing || !commandCancelled()) {
          const uint32_t left = _pairedClock.remaining(TIM5->CNT, intervalUs, prepareRefuel);
          const auto state = PairedPulseClock::check(
#if LC_STAGED_LIMIT
              !spacingUs || pulseClockRunning(),
#else
              !paired || pulseClockRunning(),
#endif
              valveTimersIdle(), left, xTaskGetTickCount() - begin, intervalUs);
          if (state == PairedPulseClock::Window::Ready) return true;
          if (state == PairedPulseClock::Window::Fault) {
            _timerFailed = true;
            break;
          }
          (void)ulTaskNotifyTake(pdTRUE, left >= 1000u ? left / 1000u : 1u);
        }
        internalCancelRequested = true;
        return false;
      };
      // A quiet-period notification is not an electrical completion. Require
      // rollover and stopped counters before another HAL init or command done.
      auto finishQueuedPulse = [&](TIM_HandleTypeDef* timer) {
        if (!waitForWindow(0u, false, true)) return false;
        const bool done = (timer->Instance->SR & TIM_SR_UIF) != 0u;
        if (_cadence.active && _cadence.size) _cadence.rows[_cadence.size - 1].completed = done;
#if LC_PRESSURE_QUALIFICATION == 1
        PressureProbe::finished(timer == _htimPrint ? 0u : 1u, done);
#endif
#if LC_STAGED_LIMIT
        taskENTER_CRITICAL();
        if (limitTrial().active()) limitTrial().finish(done);
        taskEXIT_CRITICAL();
#endif
#if LC_REDUCED_HOME
        taskENTER_CRITICAL();
        if (_cadence.active) reducedHome().finished(done);
        taskEXIT_CRITICAL();
#endif
        if (!done) {
          _timerFailed = true;
          internalCancelRequested = true;
        }
        return done;
      };

      // Retry only the half-cycle that has not fired, including after a pause
      // or a lost reading during the refuel quiet delay.
      auto startQueuedPulse = [&](PressureRegulator& reg, bool print, PressureRegulator::DisturbanceEvent& event) {
        _pauseBeforePulse = print || cmd.mode == PulseMode::REFUEL_ONLY;
        if (!waitForWindow(spacingUs, !print)) return false;
        TickType_t waitStart = xTaskGetTickCount();
        PressureResponse::ReadyWait pressureWait{};
        PressureCadencePulse* row = nullptr;
#if LC_STAGED_LIMIT
        PressureCadencePulse single{};
        if (limitTrial().active()) {
          single.port = print ? 0 : 1;
          row = &single;
        }
#endif
        if (_cadence.active) {
          static_assert(configTICK_RATE_HZ == 1000, "Cadence timestamps require millisecond RTOS ticks");
          // Report the firing deadline, even when refuel preparation starts early.
          const uint32_t due = _cadence.size
              ? _cadence.rows[_cadence.size - 1].start + spacingUs / 1000u : HAL_GetTick();
          row = _cadence.next(print ? 0u : 1u, due);
          if (!row) {
            internalCancelRequested = true;
            return false;
          }
        }
        const bool honorPause = _pauseBeforePulse;
        while (!commandCancelled()) {
          if (honorPause && _control.pauseRequested) {
            if (!waitAtDropletBoundary()) return false;
            waitStart = xTaskGetTickCount();
            pressureWait = {};
          }
          PressureAdmission sample{};
#if LC_PRESSURE_QUALIFICATION == 1
          const bool ready = reg.isPressureOk(&sample);
          PressureProbe::poll(print ? 0 : 1, sample, ready);
#else
          const bool ready = reg.isPressureOk(row ? &sample : nullptr);
#endif
          if (row) row->observe(sample, ready);
          if (ready && reg.beginDispenseQuiet(0)) {
            if (!print) vTaskDelay(pdMS_TO_TICKS(PairedPulseClock::RefuelPrepUs / 1000u));
            // Recheck the actual microsecond deadline after the RTOS quiet delay.
            if (!waitForWindow(spacingUs, false)) {
              reg.endDispenseQuiet(2);
              return false;
            }
            if (!commandCancelled() && !(honorPause && _control.pauseRequested)) {
              event.type = print ? PressureRegulator::PulseType::Print : PressureRegulator::PulseType::Refuel;
              event.pulseWidthUs = static_cast<uint16_t>(print ? _printPulseUs : _refuelPulseUs);
              event.pressureAtTrigger = PressureSensor::instance()->getLatestRaw(print ? 0u : 1u);
              event.tickMs = HAL_GetTick();
              if (print ? pulsePrint(true, row) : pulseRefuel(true, row)) {
                if (cmd.tracked) _progress.started(print);
                reg.notifyPulseStart(event);
                return true;
              }
            }
            reg.endDispenseQuiet(2);
            if (_timerFailed) {
              internalCancelRequested = true;
              return false;
            }
          }
          if (!reg.continuePressureWait(pressureWait)) return false;
          if (_diagReadyTimeoutEnabled && (xTaskGetTickCount() - waitStart >= _diagReadyTimeoutTicks)) {
            if (row) row->timedOut = true;
            internalCancelRequested = true;
            return false;
          }
          vTaskDelay(readyPollTicks);
        }
        return false;
      };

      while (_remaining > 0 && !commandCancelled()) {
        if (!waitAtDropletBoundary()) {
          break;
        }
        if (!paired && !delayUntil(nextPhaseTick, true)) {
          if (commandCancelled()) {
            break;
          }
          continue;
        }

    	// ---------- PRINT PULSE ----------
        if (cmd.mode != PulseMode::REFUEL_ONLY) {
            PressureRegulator::DisturbanceEvent disturbance{};
            if (!startQueuedPulse(PressureRegulator::regP(), true, disturbance)) break;

            #if LC_HAS_IMAGING == 1
			  // If this was the final print pulse, schedule flash now
			  if (cmd.flashOnLast && _remaining == 1) {
				if (!Orchestrator::instance()->scheduleFlashIn(cmd.flashCycleId)) {
                  commandResult = PrinterDispenseResult::FlashScheduleFailed;
                }
			  }
			#else
			  // No flash support: just clear the flag so it doesn't linger
			  (void)cmd.flashOnLast;
			#endif
            PressureRegulator::regP().endDispenseQuiet(2);
            disturbance.tickMs = HAL_GetTick();
            disturbance.pressureAtTrigger = PressureSensor::instance()->getLatestRaw(0u);
            PressureRegulator::regP().beginPulseRecovery(disturbance);
            if (!finishQueuedPulse(_htimPrint)) break;
            if (cmd.tracked) _progress.verified(true);
            PressureRegulator::regP().recordCompletedPulse(disturbance);
            if (commandResult == PrinterDispenseResult::FlashScheduleFailed) {
              break;
            }
        }
		if (commandCancelled()) {
			break;
		}

		// ---------- REFUEL PULSE ----------
		if (cmd.mode != PulseMode::PRINT_ONLY) {
		#if (LC_PRESSURE_PORTS > 1)
          PressureRegulator::DisturbanceEvent disturbance{};
          if (!startQueuedPulse(PressureRegulator::regR(), false, disturbance)) break;
          PressureRegulator::regR().endDispenseQuiet(2);
          disturbance.tickMs = HAL_GetTick();
          disturbance.pressureAtTrigger = PressureSensor::instance()->getLatestRaw(1u);
          PressureRegulator::regR().beginPulseRecovery(disturbance);
          if (!finishQueuedPulse(_htimRefuel)) break;
          if (cmd.tracked) _progress.verified(false);
          PressureRegulator::regR().recordCompletedPulse(disturbance);
		#else
          // Legacy: no refuel channel exists. Treat as no-op so host never hangs.
          (void)0;
		#endif
        }
        if (!paired) {
          nextPhaseTick += periodTicks;
          const TickType_t now = xTaskGetTickCount();
          if (static_cast<int32_t>(now - nextPhaseTick) > 0) nextPhaseTick = now + periodTicks;
        }

        if (commandCancelled()) break;

        _totalDispensed++;
        _remaining--;
#if LC_STAGED_LIMIT
        if (limitTrial().phase == PressureLimitTrial::Finished) _remaining = 0;
#endif
      }
      if (_timerFailed) {
        // A failed start or missing rollover cannot leave a valve driven.
        if (_htimPrint) (void)HAL_TIM_PWM_Stop(_htimPrint, _printChannel);
        if (_htimRefuel) (void)HAL_TIM_PWM_Stop(_htimRefuel, _refuelChannel);
        commandResult = PrinterDispenseResult::TimerFailed;
      } else if (commandResult == PrinterDispenseResult::Completed &&
                 (commandCancelled() || _remaining || (cmd.tracked && !_progress.full()))) {
        commandResult = PrinterDispenseResult::Cancelled;
      }
      if (commandResult != PrinterDispenseResult::Completed) {
        _remaining = 0;
      }

      // Only a successful production dispense may consume pending refresh.
      // The pulse starts before completion is signalled, allowing array motion
      // to continue while the pump/cooldown window protects the next dispense.
      const bool gateTransferredToGripper =
          printerDispenseResultCanClaimDeferredRefresh(commandResult) &&
          Gripper::instance().claimPendingRefreshAfterDispenseWithGateHeld();
      if (!gateTransferredToGripper) {
        Gripper::instance().unlockVacuumGate();
      }
      recordDispenseResult(commandResult, cmd);

      if (cmd.completionBit != 0u) {
        xEventGroupSetBits(Orchestrator::getDoneEvents(), cmd.completionBit);
      }
      PrinterControlPolicy::acknowledgePause(_control, false);
      _commandActive = false;
    }
  }
}

void Printer::pauseDispense() {
  taskENTER_CRITICAL();
  PrinterControlPolicy::requestPause(_control, _commandActive || _trackedQueued);
  taskEXIT_CRITICAL();
  if (_taskHandle) {
    xTaskNotifyGive(_taskHandle);
  }
}

void Printer::resumeDispense() {
  if (Orchestrator::regulatorBlocked()) return;
  PrinterControlPolicy::requestResume(_control);
  notifyDispenseTask();
}

void Printer::notifyDispenseTask() {
  if (_taskHandle) {
    xTaskNotifyGive(_taskHandle);
  }
}

void Printer::cancelDispense() {
  taskENTER_CRITICAL();
  PrinterControlPolicy::requestCancel(_control);
  if (_trackedQueued) {
    _progress.finish(Orchestrator::regulatorBlocked() ? DispenseReceipt::Regulator : DispenseReceipt::Cancelled);
    _receipt = _progress;
    _trackedQueued = false;
  }
  taskEXIT_CRITICAL();

  if (_queue) xQueueReset(_queue);

  if (_taskHandle) {
    xTaskNotifyGive(_taskHandle);
  }
}

bool Printer::waitUntilIdle(TickType_t timeoutTicks) const {
  const TickType_t start = xTaskGetTickCount();
  while (_commandActive) {
    if ((xTaskGetTickCount() - start) >= timeoutTicks) {
      return false;
    }
    vTaskDelay(1);
  }
  return true;
}

bool Printer::hasReachedPauseBoundary() const {
  return !_commandActive || _control.pauseAcknowledged;
}

bool Printer::beginDiagnosticLongPulse(PulseMode mode, uint32_t pulseMs, uint32_t tickUs) {
  if (_timerFailed || _commandActive || _preparingValve) return false;
  if (_diagnosticLongPulseActive) endDiagnosticLongPulse();
  if (!valveTimersIdle()) return false;

  _diagnosticPulsePrint = false;
  _diagnosticPulseRefuel = false;

  const bool pulsePrint = mode != PulseMode::REFUEL_ONLY;
  const bool pulseRefuel = LC_PRESSURE_PORTS > 1 && mode != PulseMode::PRINT_ONLY;
  if ((!pulsePrint && !pulseRefuel) ||
      (pulsePrint && !freshPressure(0u)) || (pulseRefuel && !freshPressure(1u))) {
    return false;
  }

  if (pulsePrint) {
    if (!configureValveTimerLongPulse(_htimPrint,
                                      _printChannel,
                                      _printPort,
                                      _printPin,
                                      _normalPrintPrescaler,
                                      pulseMs,
                                      tickUs)) {
      endDiagnosticLongPulse();
      return false;
    }
    _diagnosticPulsePrint = true;
  }

  if (pulseRefuel) {
#if (LC_PRESSURE_PORTS > 1)
    if (!configureValveTimerLongPulse(_htimRefuel,
                                      _refuelChannel,
                                      _refuelPort,
                                      _refuelPin,
                                      _normalRefuelPrescaler,
                                      pulseMs,
                                      tickUs)) {
      endDiagnosticLongPulse();
      return false;
    }
    _diagnosticPulseRefuel = true;
#endif
  }

  if (!startPressurePulses(_diagnosticPulsePrint, _diagnosticPulseRefuel, false)) {
    endDiagnosticLongPulse();
    return false;
  }

  _diagnosticLongPulseActive = _diagnosticPulsePrint || _diagnosticPulseRefuel;
  return _diagnosticLongPulseActive;
}

void Printer::endDiagnosticLongPulse() {
  if (_diagnosticPulsePrint) {
    HAL_TIM_OnePulse_Stop(_htimPrint, _printChannel);
    HAL_TIM_PWM_Stop(_htimPrint, _printChannel);
    configureTimerPrint();
  }

#if (LC_PRESSURE_PORTS > 1)
  if (_diagnosticPulseRefuel) {
    HAL_TIM_OnePulse_Stop(_htimRefuel, _refuelChannel);
    HAL_TIM_PWM_Stop(_htimRefuel, _refuelChannel);
    configureTimerRefuel();
  }
#endif

  _diagnosticPulsePrint = false;
  _diagnosticPulseRefuel = false;
  _diagnosticLongPulseActive = false;
}

bool Printer::pulseNormal(bool print, bool requireReady, PressureCadencePulse* row) {
  if (!freshPressure(print ? 0u : 1u, row)) return false;
  // Reserve both channels before any HAL init, which itself resets a timer.
  taskENTER_CRITICAL();
  const bool reserved = !_timerFailed && !_preparingValve && !_diagnosticLongPulseActive &&
                        (requireReady || !_commandActive) && valveTimersIdle();
  if (reserved) _preparingValve = true;
  taskEXIT_CRITICAL();
  if (!reserved) return false;
  const bool configured = print ? configureTimerPrint() : configureTimerRefuel();
  if (!configured && requireReady) _timerFailed = true;
  const bool started = configured && startPressurePulses(print, !print, requireReady, row);
  taskENTER_CRITICAL();
  _preparingValve = false;
  taskEXIT_CRITICAL();
  return started;
}

bool Printer::pulsePrint(bool requireReady, PressureCadencePulse* row) {
  return pulseNormal(true, requireReady, row);
}

bool Printer::pulseRefuel(bool requireReady, PressureCadencePulse* row) {
#if (LC_PRESSURE_PORTS > 1)
  return pulseNormal(false, requireReady, row);
#else
  return false;
#endif
}

void Printer::onCompareMatch(TIM_HandleTypeDef* htim) {
  // If you don't actually use this path anymore (one-pulse PWM used instead),
  // keep it as a harmless stub so callbacks never break the build.
  (void)htim;
}

// C API wrappers
extern "C" {

void MX_PRINTER_Init(uint32_t printPulseUs, uint32_t refuelPulseUs) {
  static Printer printer;

#if (LC_PRESSURE_PORTS > 1)
  // Current board wiring (edit if your BoardConfig routes these differently)
  printer.begin(&htim4, TIM_CHANNEL_1, GPIOD, GPIO_PIN_12,
                &htim9, TIM_CHANNEL_1, GPIOE, GPIO_PIN_5,
                printPulseUs, refuelPulseUs);
#else
  // Legacy: no refuel valve. Pass nullptr/0 for refuel hardware.
  printer.begin(nullptr, 0, nullptr, 0,
                &htim9, TIM_CHANNEL_1, GPIOE, GPIO_PIN_5,
                printPulseUs, refuelPulseUs);
#endif
}

void MX_PRINTER_Enqueue(uint16_t count, uint16_t rateHz) {
  Printer::instance()->enqueue(count, rateHz, PulseMode::BOTH);
}

void MX_PRINTER_Enqueue_Print(uint16_t count, uint16_t rateHz) {
  Printer::instance()->enqueue(count, rateHz, PulseMode::PRINT_ONLY);
}

void MX_PRINTER_Enqueue_Refuel(uint16_t count, uint16_t rateHz) {
  Printer::instance()->enqueue(count, rateHz, PulseMode::REFUEL_ONLY);
}

uint32_t MX_PRINTER_GetTotal(void) {
  return Printer::instance()->getTotalDispensed();
}

uint32_t MX_PRINTER_GetRemaining(void) {
  return Printer::instance()->getRemaining();
}

void MX_PRINTER_COMPARE_MATCH(TIM_HandleTypeDef* htim){
	Printer::instance()->onCompareMatch(htim);
}

}

