/*
 * Orchestrator.cpp
 *
 *  Created on: Jun 19, 2025
 *      Author: conar
 */
#include "BoardConfig.h"
#include "Orchestrator.h"
#include "MotionLimitDebounceTimer.h"
#include "Diagnostics.h"
#include "OrchestratorCompletionPolicy.h"
#include "OrchestratorDecode.h"
#include "SelfTestCommandPolicy.h"
#include "LEDController.h"    // your LED queue + done-event
#include "Stepper.h"          // MX_STEPPERx_Move(), MX_STEPPERx_Stop(), MX_STEPPERx_IsBusy()
#include "Gripper.h"
#include "Printer.h"
#include "PressureRegulator.h"
#include "PressureRegulatorMath.h"
#include "PressureTargetPolicy.h"
#include "PressureSensor.h"
#include "RegulatorProfileCommandPolicy.h"
#include "ResetReportPolicy.h"
#include "Logger.h"
#include "Gantry.h"
#include "MotionUnitScale.h"
#include "Comm.h"
#include "CommCodec.h"
#include "CrashLog.h"
#include "CrashLogCodec.h"
#include "WatchdogSupervisor.h"
#include "TMC2208Configuration.h"
#include "cmsis_os.h"         // for portMAX_DELAY, pdTRUE, etc.
#include "task.h"
#include <cstdio>
#include <cstring>

#if LC_HAS_IMAGING > 0
  #include "Flash.h"
  #include "Flash.hpp"
  #include "FlashPrintCompletionPolicy.h"
#endif

#if LC_HAS_LED_STRIP > 0
  #include "LEDStrip.h"
#endif

extern "C" uint32_t RTOS_StackOverflowHookFired(void);

Orchestrator* Orchestrator::_instance = nullptr;

namespace {

const char* flashDisarmReasonToken(const char* reason)
{
  return (reason != nullptr && reason[0] != '\0') ? reason : "unknown";
}

}

namespace {
bool s_resetReportSent = false;
namespace RegProfile = RegulatorProfileCommandPolicy;
constexpr uint32_t kRegulatorMotionHoldAbsXyThresholdSteps = 5000u;

RegProfile::RecoveryStaging s_regProfileRecoveryStaging[2]{};
bool s_regProfileBaselineCaptured = false;
PressureRegulator::RuntimeConfigSnapshot s_regProfileBaselinePrint{};
#if (LC_PRESSURE_PORTS > 1)
PressureRegulator::RuntimeConfigSnapshot s_regProfileBaselineRefuel{};
#endif

PressureRegulator* regulatorForRegProfileChannel(uint8_t channel) {
  if (channel == RegProfile::kChannelPrint) {
    return &PressureRegulator::regP();
  }
#if (LC_PRESSURE_PORTS > 1)
  if (channel == RegProfile::kChannelRefuel) {
    return &PressureRegulator::regR();
  }
#endif
  return nullptr;
}

PressureRegulator::RecoveryConfig toRuntimeRecovery(
    const RegProfile::RecoveryConfig& cfg) {
  PressureRegulator::RecoveryConfig runtime{};
  runtime.activeTicks = cfg.activeTicks;
  runtime.baseBoostHz = cfg.baseBoostHz;
  runtime.pulseCoeffHzPerUs = cfg.pulseCoeffHzPerUs;
  runtime.pressureCoeffHzPerRaw = cfg.pressureCoeffHzPerRaw;
  runtime.maxBoostHz = cfg.maxBoostHz;
  runtime.recoveryFloorHz = cfg.recoveryFloorHz;
  runtime.recoveryExitErrorRaw = cfg.recoveryExitErrorRaw;
  runtime.maxExtendTicks = cfg.maxExtendTicks;
  runtime.allowExtendWhileUndershoot = cfg.allowExtendWhileUndershoot;
  runtime.boostOnlyWhenUndershoot = cfg.boostOnlyWhenUndershoot;
  runtime.linearDecay = cfg.linearDecay;
  return runtime;
}

PressureRegulator::SlewConfig toRuntimeSlew(const RegProfile::SlewConfig& cfg) {
  PressureRegulator::SlewConfig runtime{};
  runtime.maxHzDeltaUpPerLoop = cfg.maxHzDeltaUpPerLoop;
  runtime.maxHzDeltaDownPerLoop = cfg.maxHzDeltaDownPerLoop;
  runtime.recoveryBypassSlewTicks = cfg.recoveryBypassSlewTicks;
  return runtime;
}

PressureRegulator::ReadyConfig toRuntimeReady(const RegProfile::ReadyConfig& cfg) {
  PressureRegulator::ReadyConfig runtime{};
  runtime.readyTolRaw = cfg.readyTolRaw;
  runtime.consecutiveSamples = cfg.consecutiveSamples;
  return runtime;
}

void captureRegProfileBaselineIfNeeded() {
  if (s_regProfileBaselineCaptured) {
    return;
  }
  s_regProfileBaselinePrint = PressureRegulator::regP().getRuntimeConfigSnapshot();
#if (LC_PRESSURE_PORTS > 1)
  s_regProfileBaselineRefuel = PressureRegulator::regR().getRuntimeConfigSnapshot();
#endif
  s_regProfileBaselineCaptured = true;
}

void resetRegProfileSessionState() {
  RegProfile::resetRecoveryStaging(s_regProfileRecoveryStaging[0]);
  RegProfile::resetRecoveryStaging(s_regProfileRecoveryStaging[1]);
  s_regProfileBaselineCaptured = false;
}

void logRegProfileReject(const char* commandName, RegProfile::Status status) {
  Logger::instance()->log(
      "[RegProfile] %s rejected: %s\r\n",
      commandName,
      RegProfile::statusName(status));
}

void logRegProfileNoChannel(const char* commandName, uint8_t channel) {
  Logger::instance()->log(
      "[RegProfile] %s rejected: unavailable channel %u\r\n",
      commandName,
      static_cast<unsigned>(channel));
}

#ifndef LC_CRASH_TEST_GRIPPER_OPEN_WDT
#define LC_CRASH_TEST_GRIPPER_OPEN_WDT 0
#endif

void runGripperOpenWatchdogCrashTest() {
  for (;;) {
    /* Intentionally starve orchestrator watchdog check-ins for crash-log validation. */
  }
}

void maybeSendResetReport(uint8_t seq8, uint32_t seq32, bool hostReady) {
  CrashLogSnapshot snap{};
  CrashLog_GetSnapshot(&snap);
#if LC_PERFORMANCE_RECORDER
  PressureProbe::exitBoot(snap.bootCount);
#endif
  if (!ResetReport_ShouldAttemptDelivery(&snap, hostReady, s_resetReportSent)) {
    return;
  }
  const bool sent = Comm::instance()->sendResetReport(
      seq8, seq32, &snap, CrashLog_IsWatchdogRecoveryBoot());
  if (sent) {
    s_resetReportSent = true;
    CrashLog_ClearXyMotionContext();
  }
}
}

static volatile RegulatorMotion::Retained retainedRegulatorFault __attribute__((section(".noinit")));

Orchestrator::Orchestrator()
  : _cmdQueue(nullptr),
    _ackQueue(nullptr),
    _taskHandle(nullptr),
    _doneEvents(nullptr)
{
	_instance = this;
	if (retainedRegulatorFault.load(_regulatorFault.fault)) {
#if LC_PRODUCTION_DIAGNOSTICS
	  _retainedSafe.restored();
#endif
	  _regulatorFault.state = RegulatorMotion::Latch::State::Blocked;
	  _paused = true;
	  _homeFailureLatched = true;
	}
	_currentCmdNum = 0;
	_lastExecutedCmdNum = 0;
	_lastAcceptedCmdNum = 0;
	_lastRetiredCmdNum = 0;
	_nextExpectedCmdNum = 1;
	_pauseAfterSeq32 = 0;
	_trigPort = GPIOE;
	_trigPin = GPIO_PIN_8;
	_flashDelay = 1000;
	_imagingDroplets = 1;
	_imagingFreq = 20;
}

Orchestrator* Orchestrator::instance() {
  return _instance;
}

void Orchestrator::begin() {
  // queue for up to 16 commands
  _cmdQueue    = xQueueCreate(16, sizeof(Command));
  _ackQueue    = xQueueCreate(16, sizeof(AckMessage));
  // event bits to wait on finish
  _doneEvents  = xEventGroupCreate();

  xTaskCreate(
    _taskEntry, "Orch",
    5120,    this,
    tskIDLE_PRIORITY + 2,
    &_taskHandle
  );
}

void Orchestrator::createHomeWorkers() {
  if (_taskHomeX != nullptr) {
    return;
  }
  _argsHomeX.stepper = Stepper::stepperX();
  _argsHomeY.stepper = Stepper::stepperY();
  _argsHomeZ.stepper = Stepper::stepperZ();
  _argsHomeX.doneBit = BIT_HOME_X_DONE;
  _argsHomeY.doneBit = BIT_HOME_Y_DONE;
  _argsHomeZ.doneBit = BIT_HOME_Z_DONE;

  _taskHomeX = xTaskCreateStatic(_homeTaskEntry, "HomeX", HOME_STACK_WORDS,
      &_argsHomeX, tskIDLE_PRIORITY + 3, _stackHomeX, &_tcbHomeX);
  _taskHomeY = xTaskCreateStatic(_homeTaskEntry, "HomeY", HOME_STACK_WORDS,
      &_argsHomeY, tskIDLE_PRIORITY + 3, _stackHomeY, &_tcbHomeY);
  _taskHomeZ = xTaskCreateStatic(_homeTaskEntry, "HomeZ", HOME_STACK_WORDS,
      &_argsHomeZ, tskIDLE_PRIORITY + 3, _stackHomeZ, &_tcbHomeZ);
  CrashLog_RegisterTaskStack(CRASH_TASK_HOME_X, _stackHomeX, sizeof(_stackHomeX));
  CrashLog_RegisterTaskStack(CRASH_TASK_HOME_Y, _stackHomeY, sizeof(_stackHomeY));
  CrashLog_RegisterTaskStack(CRASH_TASK_HOME_Z, _stackHomeZ, sizeof(_stackHomeZ));

  _argsHomeP.reg = PressureRegulator::tryGet(0u);
  _argsHomeP.doneBit = BIT_HOME_P_DONE;
  _taskHomeP = xTaskCreateStatic(_regHomeTaskEntry, "HomePR_P", REG_HOME_STACK_WORDS,
      &_argsHomeP, tskIDLE_PRIORITY + 3, _stackHomeP, &_tcbHomeP);
  CrashLog_RegisterTaskStack(CRASH_TASK_HOME_P, _stackHomeP, sizeof(_stackHomeP));
#if (LC_PRESSURE_PORTS > 1)
  _argsHomeR.reg = PressureRegulator::tryGet(1u);
  _argsHomeR.doneBit = BIT_HOME_R_DONE;
  _taskHomeR = xTaskCreateStatic(_regHomeTaskEntry, "HomePR_R", REG_HOME_STACK_WORDS,
      &_argsHomeR, tskIDLE_PRIORITY + 3, _stackHomeR, &_tcbHomeR);
  CrashLog_RegisterTaskStack(CRASH_TASK_HOME_R, _stackHomeR, sizeof(_stackHomeR));
#endif
}

extern "C" void MX_ORCH_Init()
{
  static Orchestrator orch;
  orch.begin();
}

BaseType_t Orchestrator::enqueueAckFromISR(const AckMessage& ack, BaseType_t* pxHigherPriorityTaskWoken) {
    if (_ackQueue == nullptr) {
        return pdFALSE;
    }
    return xQueueSendFromISR(_ackQueue, &ack, pxHigherPriorityTaskWoken);
}

void Orchestrator::retireAcceptedPendingCommands() {
    if (_lastAcceptedCmdNum > _lastRetiredCmdNum) {
        _lastRetiredCmdNum = _lastAcceptedCmdNum;
    }
    _currentCmdNum = _lastRetiredCmdNum;
}

void Orchestrator::applyPauseAfterWatermark() {
    if (_regulatorFault.blocked() || _vacuumClearRequired || _pauseAfterSeq32 == 0u) {
        return;
    }
    if (_lastRetiredCmdNum < _pauseAfterSeq32) {
        return;
    }

    cancelCurrent();
    if (_cmdQueue) {
        Command dump{};
        while (xQueueReceive(_cmdQueue, &dump, 0) == pdTRUE) { /* discard queued future work */ }
    }
    retireAcceptedPendingCommands();
    _paused = true;
    _pauseRequested = false;
    _pauseAfterSeq32 = 0u;
    _pauseWatermarkReached = true;
}

// Immediate controls have their own path. Do not queue pressure, dispensing
// or diagnostic work behind an unverified home. The normal application Home
// sequence uses Z, XY and both regulators. Home Regulators uses just BOTH.
bool Orchestrator::vacuumAllows(CmdType cmd) const {
  if (_vacuumClearRequired) return false;
  if (!_vacuumHomeRequired) return true;
  return cmd == CMD_HOME_REFUEL || cmd == CMD_HOME_PR_BOTH ||
         cmd == CMD_HOME_Z || cmd == CMD_HOME_XY || cmd == CMD_HOME_PRINT ||
         cmd == CMD_ENABLE_MOTORS || cmd == CMD_DISABLE_MOTORS ||
         cmd == CMD_P_REG_STOP || cmd == CMD_R_REG_STOP ||
         cmd == CMD_STOP_FLASH || cmd == CMD_GRIPPER_OFF;
}

// The required reference is an ordinary home. Unlike vacuumInhibited(),
// the reference requirement itself must not veto its own replacement.
bool Orchestrator::freshHomeStopped() const {
  return _vacuumHomeRequired && _hasInFlightCommand &&
      (_activeOpcode == CMD_HOME_REFUEL || _activeOpcode == CMD_HOME_PR_BOTH ||
       _activeOpcode == CMD_HOME_PRINT) &&
      (_paused || _pauseRequested || _clearRequested || _shutdownRequested ||
       _sessionDrain != SessionDrain::None || _regulatorFault.blocked() ||
       _autonomousHomeFailureRequested);
}

// RX interrupt or fault critical section. Admission publishes active and
// resets the token under the same interrupt mask. Never stop hardware here.
void Orchestrator::signalFreshHomeStop() {
  if (!_vacuumHomeRequired || !_hasInFlightCommand) return;
  if (_argsHomeP.active) _argsHomeP.cancelToken.requested = true;
#if LC_PRESSURE_PORTS > 1
  if (_argsHomeR.active) _argsHomeR.cancelToken.requested = true;
#endif
}

BaseType_t Orchestrator::enqueueFromISR(const Command& cmd, BaseType_t* pxHigherPriorityTaskWoken) {
#if LC_PERFORMANCE_RECORDER
    const bool adjacentHello = _probeHello.observe(
        cmd.cmd == CMD_HELLO && cmd.identityFrame && cmd.hasSeq32 && cmd.seq32 != 0);
#endif
#if LC_PRODUCTION_DIAGNOSTICS
    if (_regulatorFault.blocked() &&
        _retainedSafe.observe(cmd.identityFrame && cmd.cmd == CMD_HELLO && cmd.seq32 != 0,
                              cmd.identityFrame && cmd.cmd == CMD_SELFTEST_START))
        _selfTestAbortRequested = true;
#endif
#if LC_PERFORMANCE_RECORDER && !LC_PRESSURE_QUALIFICATION
    if (DiagnosticControl::request(cmd.cmd)) {
      AckMessage ack{};
      ack.ackCmd = DiagnosticControl::Ack;
      ack.seq8 = cmd.seq8;
      ack.seq32 = cmd.seq32;
      ack.includeSeq32 = ack.includeAckResult = true;
      ack.ackResult = ACK_RESULT_BUSY;
      ack.diagnosticReservation = _diagnostics.reserve(
          cmd.p1, cmd.seq32, cmd.p1 == _regulatorFault.session && diagnosticIdle(),
          cmd.cmd == DiagnosticControl::Reset, cmd.p2 == 1, HAL_GetTick());
      const auto queued = enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
      if (ack.diagnosticReservation && queued != pdPASS) _diagnostics.pending = false;
      return queued;
    }
    _diagnostics.canceled = true; // Any intervening ordinary command takes priority.
#endif
	// special commands — handle immediately

	    switch (cmd.cmd) {
			case CMD_HELLO: {
              // Never overwrite the old command or publish a new session in
              // the receive ISR while the task still owns work. The accepted
              // frontier also covers the dequeue -> executeCommand gap.
              if (_clearRequested || _shutdownRequested || _clearing) return pdFALSE;
              if (_hasInFlightCommand || _lastAcceptedCmdNum != _lastRetiredCmdNum ||
                  (_cmdQueue && uxQueueMessagesWaitingFromISR(_cmdQueue)) ||
                  _sessionDrain == SessionDrain::Unsettled || _pauseRequested ||
                  _resumeRequested || _flashInProgress) {
                _sessionDrain = SessionDrain::Requested;
                _paused = true;
                _resumeRequested = false;
                _clearRequested = true;
                signalFreshHomeStop();
                if (_hasInFlightCommand && _inFlight.cmd == CMD_SELFTEST_START)
                  _selfTestAbortRequested = true;
                return pdFALSE; // no HELLO_ACK until a retry after settlement
              }
              _sessionDrain = SessionDrain::None;
              if (_motionSessionLease.active()) {
                _motionSessionLease.end();
                _selfTestAbortRequested = true;
              }
              if (_pressureSessionLease.active()) {
                _pressureSessionLease.end();
                _selfTestAbortRequested = true;
              }
			  CrashLog_SetBootStage(CRASH_BOOT_STAGE_HELLO_RX);
			  // Timer APIs are not ISR-safe. The orchestrator task applies the
			  // gripper and vacuum session reset on its next pass.
			  _sessionResetRequested = true;
			  // Reset any stale state and request HELLO_ACK
			  discardPressureRegulatorResume();
			  const bool optIn = cmd.hasSeq32 && cmd.p1Len == 4 && cmd.p2Len == 4 &&
			      cmd.p1 == RegulatorMotion::HelloV1 && cmd.p2 != 0;
			  _regulatorClearPending = 0;
			  _regulatorFault.hello(optIn ? cmd.p2 : 0, cmd.p3Len == 4 ? cmd.p3 : 0);
			  if (_regulatorFault.blocked()) {
			    _homeFailureLatched = true;
			    _autonomousHomeFailureRequested = true;
			    retainedRegulatorFault.save(_regulatorFault.fault);
			  }
			  _paused = _vacuumClearRequired || _homeFailureLatched || _gantryMotionFailureLatched ||
                        _dispenseFailureLatched || _regulatorFault.blocked();
			  _pauseRequested = false;
		  _seqEpoch=0; _lastSeq8=0; _currentCmdNum=0; _lastExecutedCmdNum=0;
		  _resumeRequested = false; _clearRequested = false;
		  _shutdownRequested = false;
		  _pauseWatermarkReached = false;
		  _pauseAfterSeq32 = 0u;
		  _lastAcceptedCmdNum = 0u;
          _undispatchedPairs = 0;
		  _lastRetiredCmdNum = 0u;
		  _nextExpectedCmdNum = 1u;
		  _inFlight = cmd;
		  AckMessage ack{};
		  ack.ackCmd = CMD_HELLO_ACK;
		  ack.seq8 = cmd.seq8;
		  ack.seq32 = cmd.hasSeq32 ? cmd.seq32 : 0u;
		  ack.includeSeq32 = cmd.hasSeq32;
		  ack.includeCapabilities = true;
		  ack.capabilities = TRANSPORT_CAPABILITIES | (optIn ? TRANSPORT_CAP_REGULATOR_MOTION : 0u);
#if LC_PRESSURE_PORTS > 1
          if (optIn) ack.capabilities |= TRANSPORT_CAP_DISPENSE_RESULT;
#endif
#if LC_PERFORMANCE_RECORDER
#if !LC_PRESSURE_QUALIFICATION
          _diagnostics.hello(_regulatorFault.session);
          if (optIn) ack.capabilities |= TRANSPORT_CAP_DIAGNOSTICS;
#endif
          ack.adjacentIdentityHello = adjacentHello;
          const auto queued = enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
          if (queued != pdPASS) _probeHello.observe(false);
          return queued;
#else
		  return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
#endif
		}
		case CMD_GOODBYE: {
		  _regulatorClearPending = 0;
		  _regulatorFault.invalidate();
		  _inFlight = cmd;
		  _paused = true;
		  _pauseRequested = true;
		  _shutdownRequested = true;
		  signalFreshHomeStop();
		  AckMessage ack{};
		  ack.ackCmd = CMD_BYE_ACK;
		  ack.seq8 = cmd.seq8;
		  ack.seq32 = cmd.hasSeq32 ? cmd.seq32 : 0u;
		  ack.includeSeq32 = cmd.hasSeq32;
		  return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
		}
        case CMD_PAUSE:
		  _regulatorClearPending = 0;
		  _regulatorFault.invalidate();
		  _paused = true;
		  _pauseRequested = true;
		  if (_vacuumHomeRequired) _resumeRequested = false;
		  signalFreshHomeStop();
		  return pdFALSE;
		case CMD_RESUME:
          if (_sessionDrain != SessionDrain::None) return pdFALSE;
          if (cmd.seq8 == 0x7Cu && (_motionSessionLease.active() ||
              (cmd.hasSeq32 && _motionSessionLease.handles(cmd.seq32)))) {
            if (cmd.hasSeq32 && _motionSessionLease.handles(cmd.seq32)) _motionSessionLease.confirm(HAL_GetTick());
            return pdFALSE;
          }
          if (cmd.seq8 == 0x7Cu && (_pressureSessionLease.active() ||
              (cmd.hasSeq32 && _pressureSessionLease.handles(cmd.seq32)))) {
            if (cmd.hasSeq32 && _pressureSessionLease.handles(cmd.seq32)) _pressureSessionLease.confirm(HAL_GetTick());
            return pdFALSE;
          }
          if (_motionSessionLease.serviceActive() ||
              (cmd.seq8 == 4u && cmd.hasSeq32 && _motionSessionLease.retiredService(cmd.seq32))) {
            if (cmd.seq8 == 4u && cmd.hasSeq32)
              _motionSessionLease.acknowledge(cmd.seq32, HAL_GetTick());
            return pdFALSE;
          }
		  if (!_regulatorFault.blocked() && !_vacuumClearRequired && !_clearRequested &&
		      !_shutdownRequested && !_clearing) _resumeRequested = true;
		  return pdFALSE;
	      case CMD_RECOVER_REGULATORS:
              if (_sessionDrain != SessionDrain::None) return pdFALSE;
	          if (cmd.hasSeq32 && cmd.p1Len == 4 && cmd.p2Len == 4 && cmd.p3Len == 4 &&
	              !_shutdownRequested && !_clearRequested && !_pauseRequested && !_clearing &&
	              !_autonomousHomeFailureRequested && !_gantryMotionFailureLatched && !_dispenseFailureLatched &&
	              _paused && !_hasInFlightCommand && _cmdQueue && !uxQueueMessagesWaitingFromISR(_cmdQueue)) {
	            _regulatorFault.beginRecovery(cmd.p1, cmd.p2, cmd.p3, cmd.seq32);
	          }
	          return pdFALSE;
	      case CMD_CLEAR: {
              if (_sessionDrain != SessionDrain::None) return pdFALSE;
			  _regulatorClearPending = _regulatorFault.blocked() && cmd.hasSeq32 ? cmd.seq32 : 0;
			  _regulatorFault.invalidate();
			  if (!_shutdownRequested) _inFlight = cmd; // BYE_DONE still owns the shutdown sequence.
	    	  _clearRequested = true;
              signalFreshHomeStop();
	    	  AckMessage ack{};
	    	  ack.ackCmd = CMD_CLEAR_ACK;
	    	  ack.seq8 = cmd.seq8;
	    	  ack.seq32 = cmd.hasSeq32 ? cmd.seq32 : 0u;
	    	  ack.includeSeq32 = cmd.hasSeq32;
	          return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	      }
	      case CMD_PAUSE_AFTER_SEQ32: {
              if (_sessionDrain != SessionDrain::None) return pdFALSE;
	    	  AckMessage ack{};
	    	  ack.ackCmd = CMD_QUEUE_ACK;
	    	  ack.seq8 = cmd.seq8;
	    	  ack.seq32 = cmd.hasSeq32 ? cmd.seq32 : 0u;
	    	  ack.includeSeq32 = cmd.hasSeq32;
	    	  ack.includeAckResult = true;
	    	  if (cmd.hasSeq32 && cmd.p1u() >= _lastExecutedCmdNum) {
	    	  	  _pauseAfterSeq32 = cmd.p1u();
	    	  	  _pauseWatermarkReached = false;
	    	  	  ack.ackResult = ACK_RESULT_WATERMARK_SET;
	    	  } else {
	    	  	  ack.ackResult = ACK_RESULT_WATERMARK_REJECTED;
	    	  }
	    	  return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	      }
	      case CMD_SELFTEST_ABORT: {
	        _selfTestAbortRequested = true;
	        return pdFALSE;
	      }
	      default: {
	    	  break;
	      }
	    }

	if (_sessionDrain != SessionDrain::None || !cmd.hasSeq32) {
		return pdFALSE;
	}

	AckMessage ack{};
	ack.ackCmd = CMD_QUEUE_ACK;
	ack.seq8 = cmd.seq8;
	ack.seq32 = cmd.seq32;
	ack.includeSeq32 = true;
	ack.includeAckResult = true;

	if (cmd.seq32 < _nextExpectedCmdNum) {
		ack.ackResult = ACK_RESULT_DUPLICATE;
		return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	}

	if (cmd.seq32 > _nextExpectedCmdNum) {
		ack.ackResult = ACK_RESULT_GAP;
		ack.includeExpectedSeq32 = true;
		ack.expectedSeq32 = _nextExpectedCmdNum;
		return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	}

	// A terminal gantry or dispense failure requires CMD_CLEAR. Keep the
	// expected frontier fixed so no normal command can become accepted while
	// the failure latch is active. Control commands were handled above.
	if (_gantryMotionFailureLatched || _dispenseFailureLatched || _regulatorFault.blocked() ||
	    !vacuumAllows(cmd.cmd) || _shutdownRequested || _clearing || _clearRequested) {
#if LC_PRODUCTION_DIAGNOSTICS
        // ACK this one fixed identity check out of band. No queue insertion,
        // work sequence credit, regulator receipt or ordinary command dispatch.
        if (cmd.cmd == CMD_SELFTEST_START && cmd.identityFrame && cmd.hasRunId &&
            cmd.hasTimeoutMs && cmd.timeoutMs && _regulatorFault.blocked() &&
            _retainedSafe.request(_inFlight.seq32, cmd.runId,
                retainedSafeIdle() && !uxQueueMessagesWaitingFromISR(_cmdQueue))) {
            ack.ackResult = ACK_RESULT_ACCEPTED;
            const auto result = enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
            if (result != pdPASS) _retainedSafe.close();
            return result;
        }
#endif
		ack.ackResult = ACK_RESULT_BUSY;
		return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	}

    // P3 zero is the legacy paired command. A tracked request must name
    // this session, fit the printer counters and use the dual-port board.
    if (cmd.cmd == CMD_DISPENSE && cmd.p3 &&
        (LC_PRESSURE_PORTS < 2 || cmd.p3 != _regulatorFault.session ||
         cmd.p3Len != 4 || cmd.p1Len != 4 || cmd.p2Len != 4 ||
         !cmd.p1 || cmd.p1 > UINT16_MAX || cmd.p2 > UINT16_MAX)) {
        ack.ackResult = ACK_RESULT_BUSY;
        return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
    }

	if (_cmdQueue == nullptr) {
		ack.ackResult = ACK_RESULT_BUSY;
		return enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	}

	const BaseType_t queued = xQueueSendFromISR(_cmdQueue, &cmd, pxHigherPriorityTaskWoken);
	if (queued == pdPASS) {
		_lastAcceptedCmdNum = cmd.seq32;
        _undispatchedPairs = cmd.cmd == CMD_DISPENSE && cmd.p3 ? uint16_t(cmd.p1) : 0;
		_nextExpectedCmdNum = cmd.seq32 + 1u;
		ack.ackResult = ACK_RESULT_ACCEPTED;
	} else {
		ack.ackResult = ACK_RESULT_BUSY;
	}
	(void)enqueueAckFromISR(ack, pxHigherPriorityTaskWoken);
	return queued;
}


void Orchestrator::pauseCurrent() {
  Logger::instance()->log("pauseCurrent\r\n");
  cancelActiveHomesForPause();
  Gantry::instance()->pauseXYZMotors();
  Printer::instance()->pauseDispense();
  if (Printer::instance()->hasReachedPauseBoundary()) {
    pausePressureRegulators();
    _pressurePauseDeferred = false;
  } else {
    _pressurePauseDeferred = true;
  }
  if (!waitForHomesSettled(100u)) {
    latchHomeFailure("cancel_timeout");
  }
}

MotionResumeStatus Orchestrator::resumeCurrent() {
  Logger::instance()->log("resumeCurrent\r\n");
  const MotionResumeStatus motionStatus =
      Gantry::instance()->resumeXYZMotors();
  if (motionStatus != MotionResumeStatus::Ready) return motionStatus;
  Printer::instance()->resumeDispense();
  resumePressureRegulators();
  return MotionResumeStatus::Ready;
}
void Orchestrator::cancelCurrent() {
//  Logger::instance()->log("cancelCurrent\r\n");
  Gantry::instance()->cancelXYZMotors();
  Printer::instance()->cancelDispense();
}

Orchestrator::DirectAxisExecutionResult Orchestrator::executeDirectAxis(
    const Command& cmd,
    Stepper* stepper,
    EventBits_t doneBit,
    bool latchFailure) {
  DirectAxisExecutionResult result{};
  result.snapshot.axis = (cmd.cmd == CMD_MOVE_X || cmd.cmd == CMD_ABS_X)
      ? Stepper::X_AXIS
      : ((cmd.cmd == CMD_MOVE_Y || cmd.cmd == CMD_ABS_Y)
          ? Stepper::Y_AXIS
          : Stepper::Z_AXIS);
  _directMotionContextValid = false;
  _directMotionAxis = result.snapshot.axis;
  if (stepper == nullptr) {
    result.startStatus = Stepper::DirectMoveStartStatus::Unavailable;
    result.snapshot.startStatus = result.startStatus;
    result.snapshot.state = Stepper::DirectMoveState::Faulted;
    result.snapshot.terminalReason =
        Stepper::DirectMoveTerminalReason::StartRejected;
  } else {
    result.startPosition = stepper->getPosition();
    result.targetPosition = result.startPosition;

    const bool absolute =
        cmd.cmd == CMD_ABS_X || cmd.cmd == CMD_ABS_Y || cmd.cmd == CMD_ABS_Z;
    if (absolute) {
      const int64_t requestedWide = cmd.p1b()
          ? static_cast<int64_t>(cmd.p2u())
          : -static_cast<int64_t>(cmd.p2u());
      if (requestedWide >= static_cast<int64_t>(INT32_MIN) &&
          requestedWide <= static_cast<int64_t>(INT32_MAX)) {
        result.targetCanonical = MotionUnitScale::canonicalizeAbsoluteTarget(
            result.startPosition,
            static_cast<int32_t>(requestedWide),
            result.targetPosition);
      }
    } else {
      const int64_t requestedDelta = cmd.p1b()
          ? static_cast<int64_t>(cmd.p2u())
          : -static_cast<int64_t>(cmd.p2u());
      const MotionUnitScale::QuantizedDisplacement quantized =
          MotionUnitScale::quantizeDisplacement(
              result.startPosition, requestedDelta);
      result.targetCanonical = quantized.valid;
      if (quantized.valid) result.targetPosition = quantized.target;
    }

    _directMotionContextValid = true;
    _directMotionAxis = result.snapshot.axis;
    _directMotionStart = result.startPosition;
    _directMotionTarget = result.targetPosition;
    _directMotionRequestedEdges = 0u;

    if (result.targetCanonical) {
      result.startStatus = absolute
          ? stepper->moveTo(cmd.p1b(), cmd.p2u(), cmd.p3u(), 2000u)
          : stepper->move(cmd.p1b(), cmd.p2u(), cmd.p3u(), 2000u);
      result.snapshot = stepper->getLastDirectMoveSnapshot();
      _directMotionRequestedEdges = result.snapshot.requestedEdges;
    } else {
      result.startStatus = absolute
          ? Stepper::DirectMoveStartStatus::PositionOutOfRange
          : Stepper::DirectMoveStartStatus::InvalidRequest;
      result.snapshot.startStatus = result.startStatus;
      result.snapshot.state = Stepper::DirectMoveState::Faulted;
      result.snapshot.terminalReason =
          Stepper::DirectMoveTerminalReason::StartRejected;
      result.snapshot.startPosition = result.startPosition;
      result.snapshot.targetPosition = result.targetPosition;
      result.snapshot.endPosition = result.startPosition;
    }
  }

  const bool startAccepted =
      result.startStatus == Stepper::DirectMoveStartStatus::Started ||
      result.startStatus == Stepper::DirectMoveStartStatus::Immediate;
  if (result.startStatus == Stepper::DirectMoveStartStatus::Started) {
    result.waitCompleted = waitForBit(doneBit);
  } else if (result.startStatus == Stepper::DirectMoveStartStatus::Immediate) {
    result.waitCompleted = true;
  }

  const bool controlInterrupted =
      _paused || _pauseRequested || _clearRequested || _shutdownRequested;
  if (stepper != nullptr) result.snapshot = stepper->getLastDirectMoveSnapshot();
  result.snapshot.startStatus = result.startStatus;
  result.endPosition = stepper != nullptr
      ? stepper->getPosition()
      : result.startPosition;
  result.endpointMatches = result.targetCanonical &&
      result.endPosition == result.targetPosition;
  result.targetsMatch = stepper != nullptr && result.targetCanonical &&
      stepper->getTargetPosition() == result.targetPosition;
  const bool terminalCompleted =
      result.snapshot.state == Stepper::DirectMoveState::Completed &&
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::Completed;
  const bool terminalFailure =
      result.snapshot.state == Stepper::DirectMoveState::LimitAborted ||
      result.snapshot.state == Stepper::DirectMoveState::Faulted ||
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::LimitAborted ||
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::ProfileFault ||
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::StartRejected;
  result.disposition =
      OrchestratorCompletionPolicy::evaluateDirectMoveCompletion({
          startAccepted,
          result.waitCompleted,
          controlInterrupted,
          terminalCompleted,
          terminalFailure,
          result.endpointMatches,
          result.targetsMatch,
      });

  if (latchFailure && result.disposition ==
          OrchestratorCompletionPolicy::DirectMoveDisposition::MotionFailure) {
    latchDirectAxisMotionFailure(
        cmd, result, startAccepted, controlInterrupted, false);
  } else if (result.disposition ==
             OrchestratorCompletionPolicy::DirectMoveDisposition::Completed) {
    _directMotionContextValid = false;
  }
  return result;
}

bool Orchestrator::validateResumedDirectAxis(const Command& cmd) {
  Stepper* stepper = Stepper::getAxis(_directMotionAxis);
  EventBits_t doneBit = BIT_STEPPER3_DONE;
  if (_directMotionAxis == Stepper::X_AXIS) doneBit = BIT_STEPPER1_DONE;
  else if (_directMotionAxis == Stepper::Y_AXIS) doneBit = BIT_STEPPER2_DONE;

  DirectAxisExecutionResult result{};
  result.startPosition = _directMotionStart;
  result.targetPosition = _directMotionTarget;
  result.targetCanonical = _directMotionContextValid && stepper != nullptr;
  result.snapshot = stepper != nullptr
      ? stepper->getLastDirectMoveSnapshot()
      : Stepper::DirectMoveSnapshot{};
  result.startStatus = result.snapshot.startStatus;

  if (result.snapshot.state == Stepper::DirectMoveState::Running) {
    result.waitCompleted = waitForBit(doneBit);
  } else if (result.snapshot.state == Stepper::DirectMoveState::Completed) {
    result.waitCompleted = true;
  }

  const bool startAccepted =
      result.startStatus == Stepper::DirectMoveStartStatus::Started ||
      result.startStatus == Stepper::DirectMoveStartStatus::Immediate;
  const bool controlInterrupted =
      _paused || _pauseRequested || _clearRequested || _shutdownRequested;
  if (stepper != nullptr) result.snapshot = stepper->getLastDirectMoveSnapshot();
  result.endPosition = stepper != nullptr
      ? stepper->getPosition()
      : result.startPosition;
  result.endpointMatches = result.targetCanonical &&
      result.endPosition == result.targetPosition;
  result.targetsMatch = stepper != nullptr && result.targetCanonical &&
      stepper->getTargetPosition() == result.targetPosition;
  const bool terminalCompleted =
      result.snapshot.state == Stepper::DirectMoveState::Completed &&
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::Completed;
  const bool terminalFailure =
      result.snapshot.state == Stepper::DirectMoveState::LimitAborted ||
      result.snapshot.state == Stepper::DirectMoveState::Faulted ||
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::LimitAborted ||
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::ProfileFault ||
      result.snapshot.terminalReason ==
          Stepper::DirectMoveTerminalReason::StartRejected;
  result.disposition =
      OrchestratorCompletionPolicy::evaluateDirectMoveCompletion({
          startAccepted,
          result.waitCompleted,
          controlInterrupted,
          terminalCompleted,
          terminalFailure,
          result.endpointMatches,
          result.targetsMatch,
      });
  if (result.disposition ==
      OrchestratorCompletionPolicy::DirectMoveDisposition::MotionFailure) {
    latchDirectAxisMotionFailure(
        cmd, result, startAccepted, controlInterrupted, true);
    return false;
  }
  if (result.disposition ==
      OrchestratorCompletionPolicy::DirectMoveDisposition::Completed) {
    _directMotionContextValid = false;
    return true;
  }
  return false;
}

Orchestrator::AbsoluteXyExecutionResult Orchestrator::executeAbsoluteXy(
    int32_t targetX,
    int32_t targetY,
    uint32_t feedHz,
    bool latchFailure,
    uint32_t diagnosticTimeoutMs) {
  AbsoluteXyExecutionResult result{};
  const GantryPosition start = Gantry::instance()->getPosition();
  int32_t actualTargetX = start.x;
  int32_t actualTargetY = start.y;
  const bool targetsCanonical =
      MotionUnitScale::canonicalizeAbsoluteTarget(
          start.x, targetX, actualTargetX) &&
      MotionUnitScale::canonicalizeAbsoluteTarget(
          start.y, targetY, actualTargetY);
  const int64_t dxWide = static_cast<int64_t>(actualTargetX) - start.x;
  const int64_t dyWide = static_cast<int64_t>(actualTargetY) - start.y;
  const auto clampDelta = [](int64_t value) -> int32_t {
    if (value < static_cast<int64_t>(INT32_MIN)) return INT32_MIN;
    if (value > static_cast<int64_t>(INT32_MAX)) return INT32_MAX;
    return static_cast<int32_t>(value);
  };

  Printer* printer = Printer::instance();
  const bool printerBusy = printer != nullptr && printer->isBusy();
  result.holdRequested =
      OrchestratorCompletionPolicy::shouldHoldRegulatorsForAbsXy(
          clampDelta(dxWide),
          clampDelta(dyWide),
          kRegulatorMotionHoldAbsXyThresholdSteps,
          printerBusy);
  if (result.holdRequested) {
    result.printHoldAcquired = PressureRegulator::regP().enterMotionHold();
#if (LC_PRESSURE_PORTS > 1)
    result.refuelHoldAcquired = PressureRegulator::regR().enterMotionHold();
#endif
  }

  sampleOrchStack(ORCH_STACK_PHASE_ABS_XY_BEFORE_MOVE);
  result.startStatus = targetsCanonical
      ? Gantry::instance()->moveTo(actualTargetX, actualTargetY, feedHz)
      : CoordinatedStartStatus::PositionOutOfRange;
  sampleOrchStack(ORCH_STACK_PHASE_ABS_XY_AFTER_MOVE);
  const bool startAccepted = coordinatedStartAccepted(result.startStatus);
  if (startAccepted) {
    if (diagnosticTimeoutMs == 0u) {
      result.waitCompleted = waitForBits(BIT_STEPPER1_DONE | BIT_STEPPER2_DONE);
    } else {
      const uint32_t startedMs = HAL_GetTick();
      const EventBits_t completionBits = BIT_STEPPER1_DONE | BIT_STEPPER2_DONE;
      const TickType_t pollTicks = msToAtLeast1Tick(10u);
      while ((HAL_GetTick() - startedMs) < diagnosticTimeoutMs) {
        Watchdog_CheckIn(CRASH_TASK_ORCH);
        drainAckQueue();
        if (_paused || _pauseRequested || _clearRequested || _shutdownRequested ||
            _selfTestAbortRequested || (_motionSessionLease.active() && !motionSessionLive())) {
          break;
        }
        const EventBits_t bits = Gantry::waitForCoordinatedDone(pdTRUE, pollTicks);
        if ((bits & completionBits) == completionBits) {
          result.waitCompleted = true;
          break;
        }
      }
      if (!result.waitCompleted && !_paused && !_pauseRequested &&
          !_clearRequested && !_shutdownRequested) {
        Gantry::cancelXYZMotors();
      }
    }
  }

  const bool controlInterrupted =
      _paused || _pauseRequested || _clearRequested || _shutdownRequested;
  const GantryPosition end = Gantry::instance()->getPosition();
  result.endpointMatches = targetsCanonical &&
      end.x == actualTargetX && end.y == actualTargetY;
  Stepper* stepperX = Stepper::stepperX();
  Stepper* stepperY = Stepper::stepperY();
  result.targetsMatch = stepperX != nullptr && stepperY != nullptr &&
      stepperX->getTargetPosition() == actualTargetX &&
      stepperY->getTargetPosition() == actualTargetY;

  bool terminalCompleted = result.waitCompleted;
  bool terminalFailure = false;
  const CoordinatedXySnapshot snapshot = Gantry::instance()->coordinatedSnapshot();
  result.terminalReason = snapshot.terminalReason;
  terminalCompleted =
      snapshot.state == CoordinatedXyExecutor::State::Completed &&
      snapshot.terminalReason == CoordinatedXyExecutor::TerminalReason::Completed;
  terminalFailure =
      snapshot.state == CoordinatedXyExecutor::State::LimitAborted ||
      snapshot.state == CoordinatedXyExecutor::State::Faulted;

#if (LC_PRESSURE_PORTS > 1)
  if (result.refuelHoldAcquired) {
    PressureRegulator::regR().exitMotionHold();
  }
#endif
  if (result.printHoldAcquired) {
    PressureRegulator::regP().exitMotionHold();
  }

  result.disposition = OrchestratorCompletionPolicy::evaluateAbsXyCompletion({
      startAccepted,
      result.waitCompleted,
      controlInterrupted,
      terminalCompleted,
      terminalFailure,
      result.endpointMatches,
      result.targetsMatch,
  });
  if (latchFailure &&
      result.disposition ==
          OrchestratorCompletionPolicy::AbsXyDisposition::MotionFailure) {
    XyMotionFaultReason reason = XY_MOTION_FAULT_ENDPOINT_MISMATCH;
    if (!startAccepted) {
      reason = XY_MOTION_FAULT_START_REJECTED;
    } else if (result.terminalReason ==
               CoordinatedXyExecutor::TerminalReason::XLimit) {
      reason = XY_MOTION_FAULT_X_LIMIT;
    } else if (result.terminalReason ==
               CoordinatedXyExecutor::TerminalReason::YLimit) {
      reason = XY_MOTION_FAULT_Y_LIMIT;
    } else if (result.terminalReason ==
               CoordinatedXyExecutor::TerminalReason::PlannerFault) {
      reason = XY_MOTION_FAULT_PLANNER;
    }
    latchCoordinatedXyMotionFailure(reason,
                         result,
                         start,
                         actualTargetX,
                         actualTargetY,
                         end,
                         snapshot,
                         targetsCanonical,
                         startAccepted,
                         controlInterrupted);
  }
  return result;
}

OrchestratorCompletionPolicy::AbsXyResumeDisposition
Orchestrator::inspectResumedAbsoluteXy(
    int32_t targetX,
    int32_t targetY,
    AbsoluteXyExecutionResult& result,
    GantryPosition& position,
    CoordinatedXySnapshot& snapshot) {
  position = Gantry::instance()->getPosition();
  int32_t actualTargetX = position.x;
  int32_t actualTargetY = position.y;
  const bool targetsCanonical =
      MotionUnitScale::canonicalizeAbsoluteTarget(
          position.x, targetX, actualTargetX) &&
      MotionUnitScale::canonicalizeAbsoluteTarget(
          position.y, targetY, actualTargetY);
  Stepper* stepperX = Stepper::stepperX();
  Stepper* stepperY = Stepper::stepperY();
  snapshot = Gantry::instance()->coordinatedSnapshot();
  result = AbsoluteXyExecutionResult{};
  result.startStatus = snapshot.startStatus;
  result.terminalReason = snapshot.terminalReason;
  result.endpointMatches = targetsCanonical &&
      position.x == actualTargetX && position.y == actualTargetY;
  result.targetsMatch = stepperX != nullptr && stepperY != nullptr &&
      stepperX->getTargetPosition() == actualTargetX &&
      stepperY->getTargetPosition() == actualTargetY;
  const bool startAccepted =
      snapshot.startStatus == CoordinatedStartStatus::Started ||
      snapshot.startStatus == CoordinatedStartStatus::Immediate;
  const bool terminalCompleted =
      snapshot.state == CoordinatedXyExecutor::State::Completed &&
      snapshot.terminalReason == CoordinatedXyExecutor::TerminalReason::Completed;
  return OrchestratorCompletionPolicy::evaluateAbsXyResume({
      targetsCanonical,
      startAccepted,
      snapshot.state == CoordinatedXyExecutor::State::Armed ||
          snapshot.state == CoordinatedXyExecutor::State::Running ||
          snapshot.state == CoordinatedXyExecutor::State::Paused,
      terminalCompleted,
      result.endpointMatches,
      result.targetsMatch,
  });
}

bool Orchestrator::validateResumedAbsoluteXy(int32_t targetX,
                                             int32_t targetY,
                                             bool waitCompleted) {
  AbsoluteXyExecutionResult result{};
  GantryPosition position{};
  CoordinatedXySnapshot snapshot{};
  const auto disposition = inspectResumedAbsoluteXy(
      targetX, targetY, result, position, snapshot);
  const bool completed = disposition ==
      OrchestratorCompletionPolicy::AbsXyResumeDisposition::CompleteWithoutWait;
  result.waitCompleted = waitCompleted;
  if (!completed) {
    int32_t actualTargetX = position.x;
    int32_t actualTargetY = position.y;
    const bool targetsCanonical =
        MotionUnitScale::canonicalizeAbsoluteTarget(
            position.x, targetX, actualTargetX) &&
        MotionUnitScale::canonicalizeAbsoluteTarget(
            position.y, targetY, actualTargetY);
    const bool startAccepted =
        snapshot.startStatus == CoordinatedStartStatus::Started ||
        snapshot.startStatus == CoordinatedStartStatus::Immediate;
    latchCoordinatedXyMotionFailure(XY_MOTION_FAULT_RESUME_TERMINAL_MISMATCH,
                         result,
                         position,
                         actualTargetX,
                         actualTargetY,
                         position,
                         snapshot,
                         targetsCanonical,
                         startAccepted,
                         false,
                         true);
  }
  return completed;
}

void Orchestrator::latchCoordinatedXyMotionFailure(
    XyMotionFaultReason reason,
    const AbsoluteXyExecutionResult& result,
    const GantryPosition& start,
    int32_t targetX,
    int32_t targetY,
    const GantryPosition& end,
    const CoordinatedXySnapshot& snapshot,
    bool targetsCanonical,
    bool startAccepted,
    bool controlInterrupted,
    bool resumeValidation) {
  XyMotionFaultContext context{};
  XyMotionFaultContext_Init(&context);
  context.valid = 1u;
  context.reason = static_cast<uint8_t>(reason);
  context.startStatus = static_cast<uint8_t>(result.startStatus);
  context.executorState = static_cast<uint8_t>(snapshot.state);
  context.terminalReason = static_cast<uint8_t>(result.terminalReason);
  if (targetsCanonical) context.flags |= XY_MOTION_FAULT_FLAG_TARGETS_CANONICAL;
  if (startAccepted) context.flags |= XY_MOTION_FAULT_FLAG_START_ACCEPTED;
  if (result.waitCompleted) context.flags |= XY_MOTION_FAULT_FLAG_WAIT_COMPLETED;
  if (controlInterrupted) context.flags |= XY_MOTION_FAULT_FLAG_CONTROL_INTERRUPTED;
  if (result.endpointMatches) context.flags |= XY_MOTION_FAULT_FLAG_ENDPOINT_MATCHES;
  if (result.targetsMatch) context.flags |= XY_MOTION_FAULT_FLAG_TARGETS_MATCH;
  if (snapshot.timerOwned) context.flags |= XY_MOTION_FAULT_FLAG_TIMER_OWNED;
  if (resumeValidation) context.flags |= XY_MOTION_FAULT_FLAG_RESUME_VALIDATION;
  context.commandSeq32 = _currentCmdNum;
  context.captureUptimeMs = HAL_GetTick();
  context.startX = start.x;
  context.startY = start.y;
  context.targetX = targetX;
  context.targetY = targetY;
  context.endX = end.x;
  context.endY = end.y;
  context.requestedXEdges = snapshot.requestedXEdges;
  context.requestedYEdges = snapshot.requestedYEdges;
  context.emittedXEdges = snapshot.emittedXEdges;
  context.emittedYEdges = snapshot.emittedYEdges;
  context.doneBits = snapshot.doneBits;
  latchGantryMotionFailure(context);
}

void Orchestrator::latchDirectAxisMotionFailure(
    const Command& cmd,
    const DirectAxisExecutionResult& result,
    bool startAccepted,
    bool controlInterrupted,
    bool resumeValidation) {
  Stepper::Axis axis = _directMotionAxis;
  if (cmd.cmd == CMD_MOVE_X || cmd.cmd == CMD_ABS_X) axis = Stepper::X_AXIS;
  else if (cmd.cmd == CMD_MOVE_Y || cmd.cmd == CMD_ABS_Y) axis = Stepper::Y_AXIS;
  else if (cmd.cmd == CMD_MOVE_Z || cmd.cmd == CMD_ABS_Z) axis = Stepper::Z_AXIS;

  XyMotionFaultReason reason = XY_MOTION_FAULT_ENDPOINT_MISMATCH;
  if (!startAccepted) {
    reason = XY_MOTION_FAULT_START_REJECTED;
  } else if (result.snapshot.terminalReason ==
             Stepper::DirectMoveTerminalReason::LimitAborted) {
    reason = axis == Stepper::X_AXIS
        ? XY_MOTION_FAULT_X_LIMIT
        : (axis == Stepper::Y_AXIS
            ? XY_MOTION_FAULT_Y_LIMIT
            : XY_MOTION_FAULT_Z_LIMIT);
  } else if (result.snapshot.terminalReason ==
             Stepper::DirectMoveTerminalReason::ProfileFault) {
    reason = XY_MOTION_FAULT_PLANNER;
  } else if (resumeValidation) {
    reason = XY_MOTION_FAULT_RESUME_TERMINAL_MISMATCH;
  }

  XyMotionFaultContext context{};
  XyMotionFaultContext_Init(&context);
  context.valid = 1u;
  context.reason = static_cast<uint8_t>(reason);
  context.startStatus = static_cast<uint8_t>(result.startStatus);
  context.executorState = static_cast<uint8_t>(result.snapshot.state);
  switch (result.snapshot.terminalReason) {
    case Stepper::DirectMoveTerminalReason::Completed:
      context.terminalReason = 1u;
      break;
    case Stepper::DirectMoveTerminalReason::Canceled:
      context.terminalReason = 2u;
      break;
    case Stepper::DirectMoveTerminalReason::LimitAborted:
      context.terminalReason = axis == Stepper::X_AXIS
          ? 3u : (axis == Stepper::Y_AXIS ? 4u : 6u);
      break;
    case Stepper::DirectMoveTerminalReason::ProfileFault:
      context.terminalReason = 5u;
      break;
    default:
      context.terminalReason = 0u;
      break;
  }
  if (result.targetCanonical) context.flags |= XY_MOTION_FAULT_FLAG_TARGETS_CANONICAL;
  if (startAccepted) context.flags |= XY_MOTION_FAULT_FLAG_START_ACCEPTED;
  if (result.waitCompleted) context.flags |= XY_MOTION_FAULT_FLAG_WAIT_COMPLETED;
  if (controlInterrupted) context.flags |= XY_MOTION_FAULT_FLAG_CONTROL_INTERRUPTED;
  if (result.endpointMatches) context.flags |= XY_MOTION_FAULT_FLAG_ENDPOINT_MATCHES;
  if (result.targetsMatch) context.flags |= XY_MOTION_FAULT_FLAG_TARGETS_MATCH;
  if (result.snapshot.state == Stepper::DirectMoveState::Running ||
      result.snapshot.state == Stepper::DirectMoveState::Paused) {
    context.flags |= XY_MOTION_FAULT_FLAG_TIMER_OWNED;
  }
  if (resumeValidation) context.flags |= XY_MOTION_FAULT_FLAG_RESUME_VALIDATION;
  context.reserved = static_cast<uint8_t>(cmd.cmd);
  context.commandSeq32 = _currentCmdNum;
  context.captureUptimeMs = HAL_GetTick();
  context.startX = _directMotionContextValid
      ? _directMotionStart : result.startPosition;
  context.targetX = _directMotionContextValid
      ? _directMotionTarget : result.targetPosition;
  context.endX = result.endPosition;
  context.startY = 0;
  context.targetY = 0;
  context.endY = 0;
  context.requestedXEdges = _directMotionContextValid
      ? _directMotionRequestedEdges : result.snapshot.requestedEdges;
  context.emittedXEdges = result.snapshot.emittedEdges;
  context.requestedYEdges = 0u;
  context.emittedYEdges = 0u;
  context.doneBits = xEventGroupGetBits(_doneEvents);
  latchGantryMotionFailure(context);
}

void Orchestrator::latchGantryMotionFailure(
    const XyMotionFaultContext& context) {
  CrashLog_CaptureXyMotionContext(&context);
  _gantryMotionFailureLatched = true;
  _paused = true;
  _pauseRequested = false;
  Gantry::instance()->cancelXYZMotors();
  if (_cmdQueue != nullptr) {
    xQueueReset(_cmdQueue);
  }
  OrchestratorCompletionPolicy::retireFailedAcceptedCommands(
      _lastAcceptedCmdNum, _currentCmdNum, _lastRetiredCmdNum);
  _hasInFlightCommand = false;
  _directMotionContextValid = false;
  _pauseAfterSeq32 = 0u;
  _pauseWatermarkReached = false;
  if (context.reason == XY_MOTION_FAULT_X_LIMIT ||
      context.reason == XY_MOTION_FAULT_Y_LIMIT) {
    const bool xAxis = context.reason == XY_MOTION_FAULT_X_LIMIT;
    const MotionLimitDebounceTimer::ConfirmationSnapshot limit =
        MotionLimitDebounceTimer::lastConfirmation(
            xAxis ? MotionLimitDebounceTimer::Axis::X
                  : MotionLimitDebounceTimer::Axis::Y);
    if (limit.valid) {
      Logger::instance()->log(
          "[LimitDebounce] src=exti_tim5 axis=%c gen=%lu cand=%lu dl=%lu svc=%lu late_us=%lu trans=%lu restart=%lu raw=%u arm_fail=%lu edge_pos=%ld consume_pos=%ld\r\n",
          xAxis ? 'X' : 'Y',
          (unsigned long)limit.moveGeneration,
          (unsigned long)limit.candidateTimerCount,
          (unsigned long)limit.deadlineTimerCount,
          (unsigned long)limit.serviceTimerCount,
          (unsigned long)limit.irqLatenessUs,
          (unsigned long)limit.transitionCount,
          (unsigned long)limit.restartCount,
          (unsigned)limit.rawExpiryAsserted,
          (unsigned long)limit.armFailureCount,
          (long)limit.candidatePosition,
          (long)limit.consumedPosition);
    }
  }
  Logger::instance()->log("[Gantry] motion failure latched reason=%s\r\n",
                          XyMotionFaultContext_ReasonName(context.reason));
}

void Orchestrator::clearGantryMotionFailure() {
  _gantryMotionFailureLatched = false;
  _directMotionContextValid = false;
}

void Orchestrator::pausePressureRegulators() {
  PressureRegulator& printRegulator = PressureRegulator::regP();
  const bool printActive = printRegulator.isActive();
  bool refuelActive = false;
#if (LC_PRESSURE_PORTS > 1)
  PressureRegulator& refuelRegulator = PressureRegulator::regR();
  refuelActive = refuelRegulator.isActive();
#endif

  RegulatorPausePolicy::captureOnce(_regulatorPauseSnapshot, printActive, refuelActive);

  if (printActive) {
    printRegulator.pause();
  }
#if (LC_PRESSURE_PORTS > 1)
  if (refuelActive) {
    refuelRegulator.pause();
  }
#endif
}

void Orchestrator::resumePressureRegulators() {
  const RegulatorPausePolicy::Snapshot snapshot =
      RegulatorPausePolicy::consume(_regulatorPauseSnapshot);
  if (!snapshot.valid) {
    return;
  }

  if (snapshot.printWasActive) {
    PressureRegulator::regP().resumeAfterPause();
  }
#if (LC_PRESSURE_PORTS > 1)
  if (snapshot.refuelWasActive) {
    PressureRegulator::regR().resumeAfterPause();
  }
#endif
}

void Orchestrator::discardPressureRegulatorResume() {
  RegulatorPausePolicy::discard(_regulatorPauseSnapshot);
}

bool Orchestrator::isHomeCommand(CmdType cmd) {
  switch (cmd) {
    case CMD_HOME_X:
    case CMD_HOME_Y:
    case CMD_HOME_Z:
    case CMD_HOME_PRINT:
    case CMD_HOME_REFUEL:
    case CMD_HOME_XY:
    case CMD_HOME_PR_BOTH:
    case CMD_REFUEL_VACUUM_ENTER:
      return true;
    default:
      return false;
  }
}

void Orchestrator::cancelActiveHomesForPause() {
  auto cancelAxis = [](HomeTaskArgs& args) {
    if (!args.active) return;
    args.cancelToken.requested = true;
    if (args.stepper != nullptr) args.stepper->stop();
  };
  cancelAxis(_argsHomeX);
  cancelAxis(_argsHomeY);
  cancelAxis(_argsHomeZ);

  if (_argsHomeP.active) {
    _argsHomeP.cancelToken.requested = true;
    Stepper::stepperP()->stop();
    PressureRegulator::regP().closeValve();
  }
#if (LC_PRESSURE_PORTS > 1)
  if (_argsHomeR.active) {
    _argsHomeR.cancelToken.requested = true;
    Stepper::stepperR()->stop();
    PressureRegulator::regR().closeValve();
  }
#endif

  (void)PressureRegulator::regP().cancelActiveHome();
#if (LC_PRESSURE_PORTS > 1)
  (void)PressureRegulator::regR().cancelActiveHome();
#endif
  HomeInterruptionPolicy::requestCancel(_homeLifecycle);
}

bool Orchestrator::waitForHomesSettled(uint32_t timeoutMs) {
  const uint32_t startMs = HAL_GetTick();
  for (;;) {
    bool active = _argsHomeX.active || _argsHomeY.active || _argsHomeZ.active ||
                  _argsHomeP.active || PressureRegulator::regP().isHoming();
#if (LC_PRESSURE_PORTS > 1)
    active = active || _argsHomeR.active || PressureRegulator::regR().isHoming();
#endif
    if (!active) return true;
    if ((HAL_GetTick() - startMs) >= timeoutMs) return false;
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    vTaskDelay(msToAtLeast1Tick(5u));
  }
}

bool Orchestrator::restartInterruptedAutonomousHomes() {
  auto restart = [](PressureRegulator& reg) {
    if (!reg.hasInterruptedAutonomousHome()) return true;
    const auto outcome = reg.restartInterruptedAutonomousHome();
    return outcome == HomeInterruptionPolicy::Outcome::Succeeded;
  };
  if (!restart(PressureRegulator::regP())) return false;
#if (LC_PRESSURE_PORTS > 1)
  if (!restart(PressureRegulator::regR())) return false;
#endif
  return true;
}

bool Orchestrator::homeCommandSucceeded(CmdType cmd) const {
  using HomeInterruptionPolicy::Outcome;
  switch (cmd) {
    case CMD_HOME_X: return _argsHomeX.outcome == Outcome::Succeeded;
    case CMD_HOME_Y: return _argsHomeY.outcome == Outcome::Succeeded;
    case CMD_HOME_Z: return _argsHomeZ.outcome == Outcome::Succeeded;
    case CMD_HOME_PRINT: return _argsHomeP.outcome == Outcome::Succeeded;
    case CMD_HOME_REFUEL:
#if (LC_PRESSURE_PORTS > 1)
      return _argsHomeR.outcome == Outcome::Succeeded;
#else
      return true;
#endif
    case CMD_HOME_XY: {
      const Outcome outcomes[] = {_argsHomeX.outcome, _argsHomeY.outcome};
      return HomeInterruptionPolicy::allSucceeded(outcomes, 2u);
    }
    case CMD_HOME_PR_BOTH: {
#if (LC_PRESSURE_PORTS > 1)
      const Outcome outcomes[] = {_argsHomeP.outcome, _argsHomeR.outcome};
      return HomeInterruptionPolicy::allSucceeded(outcomes, 2u);
#else
      return _argsHomeP.outcome == Outcome::Succeeded;
#endif
    }
    case CMD_REFUEL_VACUUM_ENTER:
#if (LC_PRESSURE_PORTS > 1)
      return _argsHomeR.outcome == Outcome::Succeeded;
#else
      return true;
#endif
    default: return false;
  }
}

// Called by tasks only. Publish the interlock before waking or canceling
// anyone. A HELLO/CLEAR/BYE may already have overwritten _inFlight.
void Orchestrator::reportRegulatorFault(uint8_t channel, RegulatorMotion::Phase phase,
                                        RegulatorMotion::Reason reason,
                                        const PressureResponse::Evidence* evidence) {
  auto* o = instance();
  if (!o) return;
  taskENTER_CRITICAL();
  const bool active = o->_hasInFlightCommand;
  if (!o->_regulatorFault.blocked() && evidence) o->_pressureFailure = *evidence;
  o->_regulatorFault.trip(channel, phase, reason, active ? o->_activeSequence : 0u,
      active ? o->_activeOpcode : 0u, active ? o->_completedBeforeActive : o->_lastExecutedCmdNum);
  o->_regulatorClearPending = 0;
  retainedRegulatorFault.save(o->_regulatorFault.fault);
  o->_paused = true;
  o->_resumeRequested = false;
  o->_autonomousHomeFailureRequested = true;
  o->signalFreshHomeStop();
  taskEXIT_CRITICAL();
}

void Orchestrator::latchHomeFailure(const char* reason) {
  _homeFailureLatched = true;
  _paused = true;
  _restartingInterruptedHome = false;
  _interruptedCommandHome = false;
  _homeLifecycle.state = HomeInterruptionPolicy::State::FailureLatched;
  if (_regulatorFault.blocked()) _disarmFlashSession("regulator_fault", false);
  cancelActiveHomesForPause();
  Gantry::instance()->cancelXYZMotors();
  Printer::instance()->cancelDispense();
  PressureRegulator::regP().pause();
#if (LC_PRESSURE_PORTS > 1)
  PressureRegulator::regR().pause();
  PressureRegulator::regR().cancelVacuumMode();
#endif
  discardPressureRegulatorResume();
  Logger::instance()->log("[Home] failure latched reason=%s\r\n", reason != nullptr ? reason : "unknown");
}

void Orchestrator::discardInterruptedHomes() {
  PressureRegulator::regP().discardInterruptedHome();
#if (LC_PRESSURE_PORTS > 1)
  PressureRegulator::regR().discardInterruptedHome();
#endif
  _argsHomeX.cancelToken.requested = false;
  _argsHomeY.cancelToken.requested = false;
  _argsHomeZ.cancelToken.requested = false;
  _argsHomeP.cancelToken.requested = false;
#if (LC_PRESSURE_PORTS > 1)
  _argsHomeR.cancelToken.requested = false;
#endif
  _interruptedCommandHome = false;
  _restartingInterruptedHome = false;
  _homeFailureLatched = _regulatorFault.blocked();
  HomeInterruptionPolicy::clear(_homeLifecycle);
}

void Orchestrator::_taskEntry(void* pv) {
  static_cast<Orchestrator*>(pv)->_run();
}

TickType_t Orchestrator::msToAtLeast1Tick(uint32_t ms)
{
  if (ms == 0) return 0;
  TickType_t t = pdMS_TO_TICKS(ms);
  return (t == 0) ? 1 : t;  // ensure tiny waits still delay at least 1 tick
}

bool Orchestrator::pauseAwareDelayTicks(TickType_t& remainingTicks)
{
  const TickType_t quantum = msToAtLeast1Tick(WAIT_QUANTUM_MS);

  while (remainingTicks > 0) {
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    drainAckQueue();
    // Interrupt conditions (match your waitForBit() intent)
    if (_regulatorFault.blocked() || _paused || _pauseRequested || _clearRequested || _shutdownRequested) {
      return false;
    }

    TickType_t step = remainingTicks;
    if (step > quantum) step = quantum;

    vTaskDelay(step);
    drainAckQueue();

    if (remainingTicks >= step) remainingTicks -= step;
    else remainingTicks = 0;
  }
  return true;
}

void Orchestrator::sampleOrchStack(uint8_t phase) {
  // Keep this path cheap: phase/cmd telemetry is emitted from normal status
  // frames, while stack high-water scanning is intentionally disabled.
  _orchStackHwmWords = 0;
  _orchStackPhase = phase;
  _orchStackCmdNum = _currentCmdNum;
}

void Orchestrator::latchDispenseFailure() {
  if (_dispenseFailureLatched) return;
  _dispenseFailureLatched = true;
  _paused = true;
  _pressurePauseDeferred = false;
  cancelCurrent();
  PressureRegulator::regP().pause();
#if (LC_PRESSURE_PORTS > 1)
  PressureRegulator::regR().pause();
  PressureRegulator::regR().cancelVacuumMode();
#endif
  discardPressureRegulatorResume();
  Logger::instance()->log("[Dispense] stopped, result=%u timer_fault=%u\r\n",
      unsigned(Printer::instance()->hostResult()), unsigned(Printer::instance()->timerFaulted()));
}

// Called inside the status counter snapshot. Later work implicitly
// acknowledges the previous receipt. The app holds later TX until proof.
bool Orchestrator::snapshotDispense(DispenseReceipt& out) const {
  if (!_regulatorFault.session || !_lastAcceptedCmdNum) return false;
  if (_undispatchedPairs) {
    // CLEAR or regulator failure while a prior move was still executing.
    // Only this command's pre-dispatch reservation can certify zero starts.
    if (!_regulatorFault.blocked() && _lastRetiredCmdNum != _lastAcceptedCmdNum) return false;
    out = DispenseReceipt::begin(dispenseSession(), _lastAcceptedCmdNum, _undispatchedPairs);
    // Pre-dispatch cancellation remains identical even after regulator recovery.
    out.finish(DispenseReceipt::Cancelled);
    return true;
  }
  out = Printer::instance()->receipt();
  return out.matches(dispenseSession(), _lastAcceptedCmdNum);
}

bool Orchestrator::waitForHostDispense() {
  auto* printer = Printer::instance();
  // A second PAUSE can interrupt RESUME after it consumed the wake bit
  // but before retirement. Recheck the same receipt without a second wait.
  const bool signalled = _trackedWakeConsumed || waitForBit(BIT_PRINTING_DONE);
  if (!signalled) return false; // Pause, clear or shutdown owns the interruption.
  if (_trackedSession) {
    taskENTER_CRITICAL();
    const auto& result = printer->receipt();
    const bool success = result.canRetire(_trackedSession, _activeSequence, _trackedCount) &&
        !dispenseInterrupted(_trackedSession) && !printer->timerFaulted();
    _trackedWakeConsumed = success;
    taskEXIT_CRITICAL();
    if (success) return true;
  } else if (printerCommandSucceeded(signalled, printer->hostResult(), printer->timerFaulted())) return true;
  if (!_clearRequested && !_shutdownRequested && !_regulatorFault.blocked()) latchDispenseFailure();
  return false;
}

bool Orchestrator::waitForBit(EventBits_t bit, uint8_t orchStackPhase) {
  PressureResponse::ReadyWait pressureWait{};
  auto* regulator = bit == BIT_PRESSURE_P_READY ? &PressureRegulator::regP() :
                    bit == BIT_PRESSURE_R_READY ? &PressureRegulator::regR() : nullptr;
  const TickType_t ticks = pdMS_TO_TICKS(50);
  const TickType_t sampleEvery = msToAtLeast1Tick(200u);
  TickType_t lastSample = xTaskGetTickCount();
  if (orchStackPhase != ORCH_STACK_PHASE_UNKNOWN) {
    sampleOrchStack(orchStackPhase);
  }
  while (true) {
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    drainAckQueue();
    // If a PAUSE came in, stop waiting immediately.
//    if (_paused) {
//      return false;
//    }
	if (_regulatorFault.blocked() || _paused || _pauseRequested || _clearRequested || _shutdownRequested) return false;
    // Wait in small chunks
    EventBits_t result = xEventGroupWaitBits(
      _doneEvents,
      bit,
      pdTRUE,  // clear on exit
      pdTRUE,  // wait for all bits (just one here)
      ticks
    );
    drainAckQueue();
    if (orchStackPhase != ORCH_STACK_PHASE_UNKNOWN) {
      const TickType_t now = xTaskGetTickCount();
      if ((now - lastSample) >= sampleEvery) {
        sampleOrchStack(orchStackPhase);
        lastSample = now;
      }
    }
    if (regulator && !regulator->continuePressureWait(pressureWait)) return false;
    if ( (result & bit) != 0 && (!regulator || regulator->isPressureOk())) {
      return !_regulatorFault.blocked();
    }
    // else: timed out, loop again (to check _paused)
  }
}

bool Orchestrator::waitForBits(EventBits_t bits)
{
  const TickType_t ticks = pdMS_TO_TICKS(50);
  while (true) {
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    drainAckQueue();
		// If a PAUSE came in, stop waiting immediately.
		if (_regulatorFault.blocked() || _paused || _pauseRequested || _clearRequested || _shutdownRequested) {
		  return false;
	}
	// Wait in small chunks
    const EventBits_t result = bits == (BIT_STEPPER1_DONE | BIT_STEPPER2_DONE)
        ? Gantry::waitForCoordinatedDone(pdTRUE, ticks)
        : xEventGroupWaitBits(_doneEvents, bits, pdTRUE, pdTRUE, ticks);
    drainAckQueue();
//	if ( (result & bits) != 0 ) {
//	  return true;  // we got the signal, normal completion
//	}
    // require ALL the bits, not any one of them ***
    if ( (result & bits) == bits ) {
      return !_regulatorFault.blocked();
    }
	// else: timed out, loop again (to check _paused)
  }
}

#if LC_PERFORMANCE_RECORDER && !LC_PRESSURE_QUALIFICATION
bool Orchestrator::diagnosticIdle() const {
  return !_paused && !_pauseRequested && !_resumeRequested && !_clearRequested &&
      !_clearing && !_shutdownRequested && !_sessionResetRequested &&
      _sessionDrain == SessionDrain::None && !_hasInFlightCommand &&
      _lastAcceptedCmdNum == _lastRetiredCmdNum && !_regulatorFault.blocked() &&
      !_regulatorClearPending && !_autonomousHomeFailureRequested &&
      !_homeFailureLatched && !_gantryMotionFailureLatched && !_dispenseFailureLatched &&
      !_vacuumHomeRequired && !_vacuumClearRequired && !_flashInProgress &&
      !isFlashSessionArmed() && !isFlashFaultLatched() &&
      !_motionSessionLease.active() && !_pressureSessionLease.active();
}

bool Orchestrator::takeDiagnostic(uint32_t sequence) {
  auto* printer = Printer::instance();
  taskENTER_CRITICAL();
  const bool full = _diagnostics.full;
  const bool reset = _diagnostics.reset;
  bool idle = diagnosticIdle() && printer && !printer->timerFaulted() &&
      printer->idleForSensorDiagnostic() && getCommandDepth() == 0 &&
      !Stepper::stepperX()->isBusy() && !Stepper::stepperY()->isBusy() &&
      !Stepper::stepperZ()->isBusy();
  for (unsigned i = 0; idle && i < LC_PRESSURE_PORTS; ++i) {
    auto* reg = PressureRegulator::tryGet(i);
    idle = reg && !reg->isHoming() && !reg->isVacuumModeActive() &&
           (!(full || reset) || reg->idleForSensorDiagnostic());
  }
  const bool admit = _diagnostics.take(_regulatorFault.session, idle, HAL_GetTick());
  taskEXIT_CRITICAL();
  // Never mask interrupts for a task stack scan or a logger write.
  return admit && PressureProbe::requestSnapshot(sequence, reset, full);
}
#endif

void Orchestrator::drainAckQueue() {
  if (_ackQueue == nullptr) {
    return;
  }
  AckMessage ack{};
  while (xQueueReceive(_ackQueue, &ack, 0) == pdTRUE) {
    if (ack.ackCmd == CMD_HELLO_ACK &&
        (_sessionDrain != SessionDrain::None || !Watchdog_TaskReady())) continue;
#if LC_PERFORMANCE_RECORDER
    if (ack.ackCmd == CMD_HELLO_ACK)
      PressureProbe::begin(ack.includeSeq32 ? ack.seq32 : ack.seq8, ack.adjacentIdentityHello);
#if LC_PERFORMANCE_RECORDER && !LC_PRESSURE_QUALIFICATION
    if (ack.diagnosticReservation && takeDiagnostic(ack.seq32))
      ack.ackResult = ACK_RESULT_ACCEPTED;
#endif
    PressureProbe::latency(true, ack.created);
#endif
    if (ack.ackCmd == CMD_HELLO_ACK) {
      CrashLog_SetBootStage(CRASH_BOOT_STAGE_HELLO_ACK);
      Watchdog_Arm();
      CrashLog_LogBootSummary();
      Comm::instance()->setStatusPaused(false);
    #if LC_HAS_LED_STRIP == 1
      MX_LEDSTRIP_FadeTo(100,500);
    #endif
    } else if (ack.ackCmd == CMD_BYE_ACK || ack.ackCmd == CMD_CLEAR_ACK) {
      Comm::instance()->setStatusPaused(true);
      if (ack.ackCmd == CMD_BYE_ACK) {
        Comm::instance()->resetReceiveState();
      #if LC_HAS_LED_STRIP == 1
        MX_LEDSTRIP_FadeTo(0,500);
      #endif
      }
    }

    Comm::instance()->sendAckWithSeq32(
      ack.ackCmd,
      ack.seq8,
      ack.seq32,
      ack.includeSeq32,
      ack.includeAckResult,
      ack.ackResult,
      ack.includeExpectedSeq32,
      ack.expectedSeq32,
      ack.includeCapabilities,
      ack.capabilities
    );
    if (ack.ackCmd == CMD_CLEAR_ACK) {
      Logger::instance()->log("[Clear] ACK attempted\r\n");
    }
    if (ack.ackCmd == CMD_HELLO_ACK) {
      maybeSendResetReport(ack.seq8, ack.seq32, true);
    }
  }
}

#if LC_PRODUCTION_DIAGNOSTICS
bool Orchestrator::retainedSafeIdle() const {
  return _regulatorFault.state == RegulatorMotion::Latch::State::Blocked &&
      !_regulatorFault.session && !_regulatorFault.currentSession && !_regulatorClearPending &&
      _paused && _homeFailureLatched && !_gantryMotionFailureLatched && !_dispenseFailureLatched &&
      !_shutdownRequested && !_clearRequested && !_clearing && !_pauseRequested &&
      !_resumeRequested && !_selfTestAbortRequested && !_flashTaskHandle && !_flashInProgress &&
      !_hasInFlightCommand && _cmdQueue && _inFlight.cmd == CMD_HELLO && _inFlight.identityFrame &&
      !_lastAcceptedCmdNum && _nextExpectedCmdNum == 1;
}

void Orchestrator::runRetainedSafe() {
  drainAckQueue();
  const bool idle = waitForHomesSettled(0) && !Printer::instance()->timerFaulted() &&
      Printer::instance()->idleForSensorDiagnostic() &&
      PressureRegulator::regP().idleForSensorDiagnostic() && Stepper::stepperP()->regulatorDriveIdle()
#if (LC_PRESSURE_PORTS > 1)
      && PressureRegulator::regR().idleForSensorDiagnostic() && Stepper::stepperR()->regulatorDriveIdle()
#endif
      ;
  DiagnosticsRequest request{};
  taskENTER_CRITICAL();
  // The session HELLO holds the matching run ID. No START options are
  // forwarded. CLEAR, BYE or a new session can revoke this before take().
  const bool admitted = _retainedSafe.take(_inFlight.seq32, idle && retainedSafeIdle() &&
      !_sessionResetRequested && !_autonomousHomeFailureRequested && getCommandDepth() == 0, request);
  taskEXIT_CRITICAL();
  if (!admitted) return;
  Comm::instance()->setStatusPaused(true);
  (void)DiagnosticsRunner::runSelfTest(*this, request);
  _retainedSafe.close();
}
#endif

void Orchestrator::_run() {
  Watchdog_EnableTask(CRASH_TASK_ORCH);
  for (;;) {
	  Watchdog_CheckIn(CRASH_TASK_ORCH);
	  if (_sessionResetRequested) {
	    _sessionResetRequested = false;
#if (LC_PRESSURE_PORTS > 1)
        PressureRegulator::regR().cancelVacuumMode();
#endif
	    MX_GRIPPER_DisableDeferredRefresh();
	  }
	  drainAckQueue();
    auto* printer = Printer::instance();
    if (printer && printer->timerFaulted()) latchDispenseFailure();
	  if (_autonomousHomeFailureRequested) {
	    _autonomousHomeFailureRequested = false;
	    latchHomeFailure(_regulatorFault.blocked() ? "regulator_motion_failed" : "autonomous_home_failed");
	    if (_regulatorFault.blocked()) {
	      const auto& f = _regulatorFault.fault;
	      if (_pressureFailure.failure != PressureResponse::Failure::None)
	        PressureRegulator::logPressureFailure(_pressureFailure, false);
	      Logger::instance()->log("[Regulator] fault port=%u phase=%u reason=%u interrupted=%lu completed=%lu\r\n",
	          unsigned(f.channel), unsigned(f.phase), unsigned(f.reason),
	          (unsigned long)f.interrupted, (unsigned long)f.lastCompleted);
	    }
	  }
	  if (_pauseRequested) {
		    Logger::instance()->log("Run\r\n");
	        _interruptedCommandHome = !_vacuumClearRequired && _hasInFlightCommand && isHomeCommand(_inFlight.cmd);
	        if (_hasInFlightCommand) {
	          _lastPausedCmd = _inFlight;
	        }
	        pauseCurrent();
	        _paused = true;
	        _pauseRequested = false;
	        if (_interruptedCommandHome && !_homeFailureLatched) {
	          HomeInterruptionPolicy::noteOutcome(
	              _homeLifecycle,
	              HomeInterruptionPolicy::Outcome::Canceled,
	              _homeLifecycle.generation);
	        }
	      }

	  if (_vacuumClearRequired || _clearRequested || _shutdownRequested) _resumeRequested = false;
	  if (_resumeRequested) {
		if (_dispenseFailureLatched || _regulatorFault.blocked()) {
		    _resumeRequested = false;
		    continue;
		}
		if (_homeFailureLatched) {
			Logger::instance()->log("[Home] Resume ignored while failure is latched\r\n");
			_resumeRequested = false;
			continue;
		}
		if (_gantryMotionFailureLatched) {
			Logger::instance()->log("[Gantry] Resume ignored while motion failure is latched\r\n");
			_resumeRequested = false;
			continue;
		}
		if (_pauseWatermarkReached) {
			resumePressureRegulators();
			_pauseWatermarkReached = false;
			_pauseAfterSeq32 = 0u;
			_paused = false;
			_resumeRequested = false;
			continue;
		}
		_paused = false;
		if (!restartInterruptedAutonomousHomes()) {
			latchHomeFailure("autonomous_restart_failed");
			_resumeRequested = false;
			continue;
		}
		if (_interruptedCommandHome) {
			_restartingInterruptedHome = true;
			(void)HomeInterruptionPolicy::begin(_homeLifecycle, true);
			const Command restartCommand = _lastPausedCmd;
			executeCommand(restartCommand);
			_restartingInterruptedHome = false;
			// A new Pause cleared the previous Resume. Preserve only its
			// own subsequent Resume until the next pause service pass.
			taskENTER_CRITICAL();
			if (!_vacuumHomeRequired || !_pauseRequested) _resumeRequested = false;
			taskEXIT_CRITICAL();
			if (!_homeFailureLatched && !_pauseRequested && !_clearRequested && !_shutdownRequested &&
			    !_regulatorFault.blocked() &&
			    _lastExecutedCmdNum == _currentCmdNum) {
				_interruptedCommandHome = false;
				resumePressureRegulators();
			}
			continue;
		}
		_pressurePauseDeferred = false;
		const MotionResumeStatus resumeStatus = resumeCurrent();
		if (resumeStatus == MotionResumeStatus::Deferred) {
		  _paused = true;
		  continue;
		}
		_resumeRequested = false;
		_paused = resumeStatus != MotionResumeStatus::Ready;
		bool resumedCommandCompleted = !_hasInFlightCommand;
		if (_hasInFlightCommand) {
		  switch (_lastPausedCmd.cmd) {
			case CMD_MOVE_X:
			case CMD_ABS_X:
			case CMD_MOVE_Y:
			case CMD_ABS_Y:
			case CMD_MOVE_Z:
			case CMD_ABS_Z:
			  resumedCommandCompleted = validateResumedDirectAxis(_lastPausedCmd);
			  break;
			case CMD_ABS_XY:
			  {
			    AbsoluteXyExecutionResult resumeResult{};
			    GantryPosition resumePosition{};
			    CoordinatedXySnapshot resumeSnapshot{};
			    const auto disposition = inspectResumedAbsoluteXy(
			        _lastPausedCmd.p1s(),
			        _lastPausedCmd.p2s(),
			        resumeResult,
			        resumePosition,
			        resumeSnapshot);
			    if (disposition == OrchestratorCompletionPolicy::
			            AbsXyResumeDisposition::CompleteWithoutWait) {
			      resumedCommandCompleted = true;
			    } else if (disposition == OrchestratorCompletionPolicy::
			                   AbsXyResumeDisposition::MotionFailure ||
			               resumeStatus == MotionResumeStatus::Failed) {
			      resumedCommandCompleted = validateResumedAbsoluteXy(
			          _lastPausedCmd.p1s(), _lastPausedCmd.p2s(), false);
			    } else {
			      const bool resumedWaitCompleted =
			          waitForBits(BIT_STEPPER1_DONE | BIT_STEPPER2_DONE);
			      resumedCommandCompleted = resumedWaitCompleted &&
			          validateResumedAbsoluteXy(
			              _lastPausedCmd.p1s(), _lastPausedCmd.p2s(), true);
			    }
			  }
			  break;
			case CMD_DISPENSE:
			case CMD_DISPENSE_PRINT:
			case CMD_DISPENSE_REFUEL:
			  resumedCommandCompleted = waitForHostDispense();
			  break;
			case CMD_GRIPPER_OPEN:
			case CMD_GRIPPER_CLOSE:
			  resumedCommandCompleted = waitForBit(BIT_GRIPPER_DONE);
			  break;
			case CMD_PR_PRINT:
			case CMD_PR_PRINT_REL:
			  resumedCommandCompleted = waitForBit(BIT_PRESSURE_P_READY);
			  break;
			case CMD_PR_REFUEL:
			case CMD_PR_REFUEL_REL:
			  resumedCommandCompleted = waitForBit(BIT_PRESSURE_R_READY);
			  break;
			case CMD_WAIT: {
			  TickType_t rem = _waitRemainingTicks;
			  resumedCommandCompleted = rem == 0 || pauseAwareDelayTicks(rem);
			  _waitRemainingTicks = rem;
			  break;
			}
			// … etc …
			default:
			  resumedCommandCompleted = false;
			  break;
		  }
		}
		if (_hasInFlightCommand && resumedCommandCompleted &&
		    !_pauseRequested && !_clearRequested) {
		  sampleOrchStack(ORCH_STACK_PHASE_CMD_DONE);
		  retireIfRegulatorsHealthy();
		}
	  }
	  if (_clearRequested) {
        const bool sessionDrain = _sessionDrain == SessionDrain::Requested;
        const bool retainedHomeFailure = sessionDrain && _homeFailureLatched;
        // Silence status briefly to reduce traffic during reset (optional)
        Comm::instance()->setStatusPaused(true);
        Logger::instance()->log("[Clear] finalization begin\r\n");
        _pressurePauseDeferred = false;
		MX_GRIPPER_DisableDeferredRefresh();

        cancelActiveHomesForPause();
        cancelCurrent();
#if (LC_PRESSURE_PORTS > 1)
        PressureRegulator::regR().cancelVacuumMode();
#endif
        const bool homesSettled = waitForHomesSettled(100u);
        const bool printerSettled = Printer::instance()->waitUntilIdle(pdMS_TO_TICKS(250u));
        Logger::instance()->log(printerSettled
            ? "[Clear] printer cancelled\r\n"
            : "[Clear] printer cancellation timeout\r\n");
        discardPressureRegulatorResume();
        if (homesSettled) discardInterruptedHomes();
        xQueueReset(_cmdQueue);
        Comm::instance()->resetReceiveState();
        Logger::instance()->log("[Clear] queues reset\r\n");

        retireAcceptedPendingCommands();
        _pauseAfterSeq32 = 0u;
        _pauseWatermarkReached = false;
        _resumeRequested = false;
        _pauseRequested = false;
        _hasInFlightCommand = false;

        xEventGroupClearBits(_doneEvents,
            BIT_LED_DONE|BIT_STEPPER1_DONE|BIT_STEPPER2_DONE|BIT_STEPPER3_DONE|BIT_PRINTING_DONE|BIT_FLASH_PRINT_DONE|BIT_GRIPPER_DONE|
            BIT_HOME_X_DONE|BIT_HOME_Y_DONE|BIT_HOME_Z_DONE|BIT_HOME_P_DONE|BIT_HOME_R_DONE);

        const bool regulatorDrivesIdle = !_regulatorFault.blocked() ||
            (Stepper::stepperP()->regulatorDriveIdle()
#if (LC_PRESSURE_PORTS > 1)
             && Stepper::stepperR()->regulatorDriveIdle()
#endif
            );
        const bool clearSettled = homesSettled && printerSettled && regulatorDrivesIdle &&
            (sessionDrain ? Printer::instance()->idleForSensorDiagnostic() :
                            Printer::instance()->clearTimerFaultIfIdle());
		if (clearSettled && !sessionDrain) {
		  clearGantryMotionFailure();
          _dispenseFailureLatched = false;
		}
        taskENTER_CRITICAL();
        if (!sessionDrain && _clearRequested && !_shutdownRequested)
          _regulatorFault.cleared(clearSettled && !_autonomousHomeFailureRequested, _regulatorClearPending);
        _regulatorClearPending = 0;
        if (!sessionDrain && clearSettled && !_shutdownRequested) _vacuumClearRequired = false;
        _paused = _vacuumClearRequired || sessionDrain || !clearSettled || _regulatorFault.blocked();
        _homeFailureLatched = retainedHomeFailure || !homesSettled || _regulatorFault.blocked();
        if (sessionDrain)
          _sessionDrain = clearSettled && !_flashInProgress ? SessionDrain::Settled : SessionDrain::Unsettled;
        _clearRequested = false;
        taskEXIT_CRITICAL();
        Logger::instance()->log(clearSettled
            ? "--Cleared--\r\n"
            : "[Clear] cancellation timeout left transport paused\r\n");

        // small grace period then resume status
        vTaskDelay(pdMS_TO_TICKS(20));
        Comm::instance()->setStatusPaused(false);
		Logger::instance()->log("[Clear] status restored\r\n");
	  }

	// —— SHUTDOWN: do it after BYE_ACK ——
	if (_shutdownRequested) {
	  // Use the *same* GOODBYE seq so host can match BYE_DONE
	  const uint8_t  seq8   = _inFlight.seq8;
	  const uint32_t seq32  = _inFlight.hasSeq32 ? _inFlight.seq32 : _currentCmdNum;
	  const bool     have32 = _inFlight.hasSeq32;

	  performShutdown(seq8, seq32, have32, true);
	  _shutdownRequested = false;
#if LC_PERFORMANCE_RECORDER
      // BYE_DONE has been sent. Let HELLO interrupt export and never clear
      // a second GOODBYE received while the debug UART is draining.
      PressureProbe::shutdown();
      continue;
#endif
	}

	if (recoveringRegulators()) {
	  recoverRegulators();
	  continue;
	}
	applyPauseAfterWatermark();

	if (_paused || _regulatorFault.blocked()) {
#if LC_PRODUCTION_DIAGNOSTICS
      if (_retainedSafe.pending() && !_sessionResetRequested && !_autonomousHomeFailureRequested) {
        runRetainedSafe();
        continue;
      }
#endif
	  if (_pressurePauseDeferred && Printer::instance()->hasReachedPauseBoundary()) {
	    pausePressureRegulators();
	    _pressurePauseDeferred = false;
	  }
	  vTaskDelay(pdMS_TO_TICKS(50));
	  continue;
	}
	// if a flash cycle is underway, wait until it's done
    if (_flashInProgress) {
      (void)waitForBit(BIT_FLASH_DONE);
      // Check any timer fault or interruption before dispatching more work.
      continue;
    }

    Command cmd;
    TickType_t idleWait = pdMS_TO_TICKS(50);
#if LC_PERFORMANCE_RECORDER && !LC_PRESSURE_QUALIFICATION
    if (PressureProbe::snapshotPending()) {
      PressureProbe::pumpSnapshot();
      idleWait = pdMS_TO_TICKS(5);
    }
#endif
    if (xQueueReceive(_cmdQueue, &cmd, idleWait) == pdPASS){
        // Flush any queue ACKs generated for this command before a long-running
        // handler like CMD_SELFTEST_START enters its execution path.
        drainAckQueue();
        if (printer && printer->timerFaulted()) {
          latchDispenseFailure();
          continue;
        }
        if (_regulatorFault.blocked() || _sessionDrain != SessionDrain::None) continue;
        // We got a real command—execute it
        CrashLog_SetActiveContext(CRASH_TASK_ORCH, static_cast<uint8_t>(cmd.cmd));
#if LC_PERFORMANCE_RECORDER
        PressureProbe::latency(false, cmd.received);
#endif
        executeCommand(cmd);
        CrashLog_ClearActiveContext();
    }
  }
}

// Executed only on a fresh control request following a settled CLEAR. Keep
// normal dispatch and both pressure loops inhibited throughout this attempt.
void Orchestrator::recoverRegulators() {
  using HomeInterruptionPolicy::Outcome;
  auto idle = [&]() {
    return !_hasInFlightCommand && getCommandDepth() == 0 && !_flashInProgress &&
        !_gantryMotionFailureLatched && !_dispenseFailureLatched &&
        !Printer::instance()->timerFaulted() && Printer::instance()->idleForSensorDiagnostic() &&
        waitForHomesSettled(0) && PressureRegulator::regP().idleForSensorDiagnostic() &&
        Stepper::stepperP()->regulatorDriveIdle()
#if (LC_PRESSURE_PORTS > 1)
        && PressureRegulator::regR().idleForSensorDiagnostic() && Stepper::stepperR()->regulatorDriveIdle()
#endif
        ;
  };
  // Passive observation cannot clear the latch or start a worker. Take
  // new samples after the request and again after both vents close.
  auto validateSensors = [&](bool ambient) {
    auto* sensor = PressureSensor::instance();
    if (!sensor || sensor->numPorts() != LC_PRESSURE_PORTS) return false;
    PressureResponse::SensorCheck checks[LC_PRESSURE_PORTS]{};
    const uint32_t start = HAL_GetTick();
    while (recoveringRegulators() && HAL_GetTick() - start < 500u) {
      Watchdog_CheckIn(CRASH_TASK_ORCH);
      drainAckQueue();
      bool valid = true;
      taskENTER_CRITICAL();
      for (unsigned port = 0; port < LC_PRESSURE_PORTS; ++port) {
        const auto sample = sensor->getControlSample(port);
        if (!checks[port].observe(sample, HAL_GetTick(), start, sensor->isSafetyFaultLatched(port), ambient))
          valid = false;
      }
      taskEXIT_CRITICAL();
      if (valid) return recoveringRegulators() && idle();
      vTaskDelay(msToAtLeast1Tick(5u));
    }
    return false;
  };
  const bool allowed = recoveringRegulators() && idle() && validateSensors(false);
  if (allowed) {
    xEventGroupClearBits(_doneEvents, BIT_HOME_P_DONE | BIT_HOME_R_DONE);
    auto start = [&](PressureRegulator& reg, EventBits_t bit) {
      if (recoveringRegulators())
        startRegHomeAsync(&reg, PressureRegulator::kHomeFastHzDefault,
            PressureRegulator::kHomeSlowHzDefault, PressureRegulator::kHomeBackoffDefault, bit, false);
    };
    start(PressureRegulator::regP(), BIT_HOME_P_DONE);
#if (LC_PRESSURE_PORTS > 1)
    start(PressureRegulator::regR(), BIT_HOME_R_DONE);
#endif
    const uint32_t started = HAL_GetTick();
    while (recoveringRegulators() && !waitForHomesSettled(0) && HAL_GetTick() - started < 30000u) {
      Watchdog_CheckIn(CRASH_TASK_ORCH);
      drainAckQueue();
      vTaskDelay(msToAtLeast1Tick(5u));
    }
  }
  const bool settled = allowed && recoveringRegulators() && idle() && validateSensors(true);
  const bool referenced = settled && _argsHomeP.outcome == Outcome::Succeeded &&
      PressureRegulator::regP().verifiedRecoveryReference()
#if (LC_PRESSURE_PORTS > 1)
      && _argsHomeR.outcome == Outcome::Succeeded && PressureRegulator::regR().verifiedRecoveryReference()
#endif
      ;
  taskENTER_CRITICAL();
  const bool recovered = _regulatorFault.finishRecovery(referenced,
      settled && !_shutdownRequested && !_clearRequested && !_pauseRequested && !_autonomousHomeFailureRequested);
  if (recovered) {
    retainedRegulatorFault.marker = 0;
    // A genuine retained fault uses the stronger, verified two-port recovery.
    _vacuumHomeRequired = false;
    _pressureFailure = {};
    _homeFailureLatched = false;
    _paused = false;
    _resumeRequested = false;
    _pressurePauseDeferred = false;
    _pauseAfterSeq32 = 0;
    _pauseWatermarkReached = false;
    HomeInterruptionPolicy::clear(_homeLifecycle);
  }
  taskEXIT_CRITICAL();
  if (!recovered) {
    latchHomeFailure("regulator_recovery_failed");
    (void)waitForHomesSettled(100u);
  }
}

/// factor out all your “case CMD_MOVE_X / CMD_LED / etc” into this:
void Orchestrator::executeCommand(const Command &cmd) {
  bool commandCompleted = true;
  bool canceledVacuumHome = false;
	taskENTER_CRITICAL();
	if (_regulatorFault.blocked() || _sessionDrain != SessionDrain::None ||
	    _clearRequested || _shutdownRequested || !vacuumAllows(cmd.cmd)) {
	  taskEXIT_CRITICAL();
	  return;
	}
	_inFlight = cmd;
	_vacuumTravelStarted = false;
	_hasInFlightCommand = true;
	if (isHomeCommand(cmd.cmd) && !_restartingInterruptedHome) {
	  (void)HomeInterruptionPolicy::begin(_homeLifecycle, false);
	}
	if (cmd.hasSeq32) {
		_currentCmdNum = cmd.seq32;
		_lastSeq8      = cmd.seq8;   // optional: keep for legacy
	} else {
	    if (cmd.seq8 < _lastSeq8 && (_lastSeq8 - cmd.seq8) > 128) { _seqEpoch++; }
	    _lastSeq8 = cmd.seq8;
	    _currentCmdNum = (uint32_t(_seqEpoch) << 8) | uint32_t(cmd.seq8);
	  }
  _activeOpcode = static_cast<uint8_t>(cmd.cmd);
  _activeSequence = _currentCmdNum;
  _trackedSession = cmd.cmd == CMD_DISPENSE ? cmd.p3 : 0;
  _trackedWakeConsumed = false;
  _trackedCount = _trackedSession ? uint16_t(cmd.p1) : 0;
  if (_trackedSession && cmd.seq32 == _lastAcceptedCmdNum) _undispatchedPairs = 0;
  _completedBeforeActive = _lastExecutedCmdNum;
  // Pause in the dequeue gap still needs an owned command for explicit
  // Resume. Clear, shutdown and session drain already won above.
  if (freshHomeStopped()) {
    taskEXIT_CRITICAL();
    return;
  }
  taskEXIT_CRITICAL();
  sampleOrchStack(ORCH_STACK_PHASE_CMD_START);
//  _currentCmdNum = cmd.seq;

  // clear done‐bits
  xEventGroupClearBits(_doneEvents,
      BIT_LED_DONE|BIT_STEPPER1_DONE|BIT_STEPPER2_DONE|BIT_STEPPER3_DONE|BIT_PRINTING_DONE|BIT_FLASH_PRINT_DONE|BIT_GRIPPER_DONE|
	  BIT_PRESSURE_P_READY | BIT_PRESSURE_R_READY);

  switch(cmd.cmd) {
	   case CMD_LED: {
          // queue it to the LED controller
//          BlinkCommand bc { cmd.p1, cmd.p2 };
//          LEDController::instance()->enqueue(bc);
//
//          // block until LEDController signals BIT_LED_DONE
//          waitForBit(BIT_LED_DONE);
          break;
        }
        case CMD_MOVE_X: {
          const DirectAxisExecutionResult result = executeDirectAxis(
              cmd, Stepper::stepperX(), BIT_STEPPER1_DONE);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::DirectMoveDisposition::Completed;
          break;
        }
        case CMD_MOVE_Y: {
          const DirectAxisExecutionResult result = executeDirectAxis(
              cmd, Stepper::stepperY(), BIT_STEPPER2_DONE);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::DirectMoveDisposition::Completed;
          break;
        }
        case CMD_MOVE_Z: {
          const DirectAxisExecutionResult result = executeDirectAxis(
              cmd, Stepper::stepperZ(), BIT_STEPPER3_DONE);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::DirectMoveDisposition::Completed;
          break;
        }
        case CMD_ABS_X: {
          const DirectAxisExecutionResult result = executeDirectAxis(
              cmd, Stepper::stepperX(), BIT_STEPPER1_DONE);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::DirectMoveDisposition::Completed;
          break;
        }
        case CMD_ABS_Y: {
          const DirectAxisExecutionResult result = executeDirectAxis(
              cmd, Stepper::stepperY(), BIT_STEPPER2_DONE);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::DirectMoveDisposition::Completed;
          break;
        }
        case CMD_ABS_Z: {
          Logger::instance()->log("ABS-Z\r\n");
          const DirectAxisExecutionResult result = executeDirectAxis(
              cmd, Stepper::stepperZ(), BIT_STEPPER3_DONE);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::DirectMoveDisposition::Completed;
          break;
        }
	        case CMD_SET_AXIS_MAXSPEED: {
	          const auto intent = OrchestratorDecode::decodeIntent(
	              {static_cast<uint8_t>(cmd.cmd), cmd.p1u(), cmd.p2u(), cmd.p3u()});
	          auto ax = static_cast<Stepper::Axis>(intent.axis);
	          if (auto s = Stepper::getAxis(ax)) s->setMaxSpeedHz(intent.value);
	          break;
	        }
	        case CMD_SET_AXIS_ACCEL: {
	          const auto intent = OrchestratorDecode::decodeIntent(
	              {static_cast<uint8_t>(cmd.cmd), cmd.p1u(), cmd.p2u(), cmd.p3u()});
	          auto ax = static_cast<Stepper::Axis>(intent.axis);
	          if (auto s = Stepper::getAxis(ax)) s->setAccelStepsPerSec2((float)intent.value);
	          break;
	        }
	        case CMD_SET_AXIS_PROFILE: {
	          const auto intent = OrchestratorDecode::decodeIntent(
	              {static_cast<uint8_t>(cmd.cmd), cmd.p1u(), cmd.p2u(), cmd.p3u()});
	          auto ax = static_cast<Stepper::Axis>(intent.axis);
	          auto pf = static_cast<Stepper::AccelProfile>(intent.value);
	          if (auto s = Stepper::getAxis(ax)) s->setAccelProfile(pf);
	          break;
	        }
        case CMD_HOME_X: {
          xEventGroupClearBits(_doneEvents, BIT_HOME_X_DONE);
          startHomeAsync(Stepper::stepperX(), cmd.p1, cmd.p2, cmd.p3, BIT_HOME_X_DONE);
          commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_HOME_X_DONE));
          break;
        }
        case CMD_HOME_Y: {
          xEventGroupClearBits(_doneEvents, BIT_HOME_Y_DONE);
          startHomeAsync(Stepper::stepperY(), cmd.p1, cmd.p2, cmd.p3, BIT_HOME_Y_DONE);
          commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_HOME_Y_DONE));
          break;
        }
        case CMD_HOME_Z: {
          xEventGroupClearBits(_doneEvents, BIT_HOME_Z_DONE);
          startHomeAsync(Stepper::stepperZ(), cmd.p1, cmd.p2, cmd.p3, BIT_HOME_Z_DONE);
          commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_HOME_Z_DONE));
          break;
        }
        case CMD_ENABLE_MOTORS: {
          Stepper::stepperX()->enableMotor();
          Stepper::stepperY()->enableMotor();
          Stepper::stepperZ()->enableMotor();
          Stepper::stepperP()->enableMotor();
		#if (LC_PRESSURE_PORTS > 1)
          Stepper::stepperR()->enableMotor();
		#endif
		  break;
		}
        case CMD_DISABLE_MOTORS: {
          Stepper::stepperX()->disableMotor();
          Stepper::stepperY()->disableMotor();
          Stepper::stepperZ()->disableMotor();
          Stepper::stepperP()->disableMotor();
		#if (LC_PRESSURE_PORTS > 1)
          Stepper::stepperR()->disableMotor();
		#endif
          break;
        }
        case CMD_ABS_XY: {
          const AbsoluteXyExecutionResult result = executeAbsoluteXy(
              cmd.p1s(), cmd.p2s(), cmd.p3u(), true);
          commandCompleted = result.disposition ==
              OrchestratorCompletionPolicy::AbsXyDisposition::Completed;
          break;
        }
        case CMD_GRIPPER_OPEN: {
// #if (LC_CRASH_TEST_GRIPPER_OPEN_WDT != 0)
//           runGripperOpenWatchdogCrashTest();
// #endif
      	  MX_GRIPPER_Open();
      	  commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_GRIPPER_DONE));
  		  break;
  		}
        case CMD_GRIPPER_CLOSE: {
      	  MX_GRIPPER_Close();
      	  commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_GRIPPER_DONE));
  		  break;
  		}
        case CMD_GRIPPER_OFF: {
      	  MX_GRIPPER_ForceOff();
  		  break;
  		}
        case CMD_PRINT:
        case CMD_REFUEL: {
#if (LC_PRESSURE_PORTS == 1)
          if (cmd.cmd == CMD_REFUEL) break;  // Legacy command is a no-op.
#endif
          const bool started = (cmd.cmd == CMD_PRINT) ? Printer::instance()->pulsePrint()
                                                       : Printer::instance()->pulseRefuel();
          if (!started) {
            // A manual one-shot must not fire later on an unrelated recovery.
            Logger::instance()->log("[Pressure] one-shot withheld, cmd=%u\r\n", static_cast<unsigned>(cmd.cmd));
            _lastRetiredCmdNum = _currentCmdNum;
            _hasInFlightCommand = false;
            return;
          }
          break;
        }
        case CMD_DISPENSE: {
          if (cmd.p3) {
            if (!Printer::instance()->enqueueTracked(cmd.p1, cmd.p2, cmd.p3, cmd.seq32)) {
              latchDispenseFailure();
              return;
            }
          } else {
            Printer::instance()->enqueue(cmd.p1, cmd.p2, PulseMode::BOTH, BIT_PRINTING_DONE);
          }
          commandCompleted = waitForHostDispense();
          break;
        }
        case CMD_DISPENSE_PRINT: {
          // param p1 = pulse width in microseconds, p2 = rate in Hz
			Printer::instance()->enqueue(cmd.p1, cmd.p2, PulseMode::PRINT_ONLY, BIT_PRINTING_DONE);
			commandCompleted = waitForHostDispense();
          break;
        }
        case CMD_DISPENSE_REFUEL: {
          // param p1 = pulse width in microseconds, p2 = rate in Hz
			Printer::instance()->enqueue(cmd.p1, cmd.p2, PulseMode::REFUEL_ONLY, BIT_PRINTING_DONE);
			commandCompleted = waitForHostDispense();
          break;
        }
        case CMD_INIT_FLASH: {
          // Starts the flash trigger monitoring task
		#if LC_HAS_IMAGING == 1
            g_flash_init_cmd_count++;
            const bool taskExisted = (_flashTaskHandle != nullptr);
        	if (!_flashTaskHandle) {
        		const BaseType_t taskRc = xTaskCreate(
					_flashTaskEntry,
					"FlashMon",
					512,
					this,
					tskIDLE_PRIORITY+3,     // even higher than Orchestrator
					&_flashTaskHandle
        		);
                if (taskRc != pdPASS || !_flashTaskHandle) {
                    g_flash_init_task_create_fail_count++;
                }
        	}
			if (!_flashAckTmr) {
			_flashAckTmr = xTimerCreate(
				"FlashAck", pdMS_TO_TICKS(kFlashAckMs), pdFALSE, this, _flashAckTimerCb);
                if (!_flashAckTmr) {
                    g_flash_init_timer_create_fail_count++;
                }
			}
			_flashAckLow();
            if (_flashAckTmr) {
              xTimerStop(_flashAckTmr, 0);
            }
            if (_flashTaskHandle && _flashAckTmr) {
                if (!taskExisted) {
                    if (_armFlashSession()) {
                        g_flash_init_ok_count++;
                    }
                } else if (FlashSafety::isSessionArmed(_flashSafety)) {
                    MX_FLASH_ArmOutput();
                    g_flash_init_ok_count++;
                } else if (!FlashSafety::isFaultLatched(_flashSafety)) {
                    if (_armFlashSession()) {
                        g_flash_init_ok_count++;
                    }
                }
            }
		#endif
          break;
        }
        case CMD_STOP_FLASH: {
		#if LC_HAS_IMAGING == 1
          // Ends the flash trigger monitoring task
            _disarmFlashSession("stop", true);
        	if (_flashTaskHandle) {
#if LC_PERFORMANCE_RECORDER
            PressureProbe::retiringFlashTask(_flashTaskHandle);
#endif
        		vTaskDelete(_flashTaskHandle);
        		_flashTaskHandle = nullptr;
        	}
		#endif
          break;
        }
        case CMD_SET_FLASH_DURATION: {
		#if LC_HAS_IMAGING == 1
          const uint16_t safePulseNs = Flash::clampPulseDurationNs(cmd.p1);
          Flash::instance()->setDurationNs(safePulseNs);
		#endif
          break;
        }
        case CMD_SET_FLASH_DELAY: {
		#if LC_HAS_IMAGING == 1
          setFlashDelay(cmd.p1);
		#endif
          break;
        }
        case CMD_SET_IMAGING_DROPLETS: {
		#if LC_HAS_IMAGING == 1
          setImagingDroplets(cmd.p1);
		#endif
          break;
        }
        case CMD_PR_PRINT: {
        	PressureRegulator& reg = PressureRegulator::regP();
        	int32_t  target = (int32_t)cmd.p1u();
        	reg.setTargetSafe(target);
            // ensure we re-wait even if already in band
            xEventGroupClearBits(_doneEvents, BIT_PRESSURE_P_READY);
            if (PressureTargetPolicy::shouldWaitForReadyAfterTargetChange(reg.isActive())) {
              commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_PRESSURE_P_READY));
            }
        	break;
        }
        case CMD_PR_REFUEL: {
			#if (LC_PRESSURE_PORTS > 1)
        	  PressureRegulator& reg = PressureRegulator::regR();
        	  int32_t  target = (int32_t)cmd.p1u();
			  reg.setTargetSafe(target);
			  xEventGroupClearBits(_doneEvents, BIT_PRESSURE_R_READY);
			  if (PressureTargetPolicy::shouldWaitForReadyAfterTargetChange(reg.isActive())) {
			    commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_PRESSURE_R_READY));
			  }
			#else
			  // Legacy: single channel → log message
			  Logger::instance()->log("Legacy has no refuel channel");
			#endif
			break;
		}
        case CMD_PR_PRINT_REL: {
			bool  sign   = cmd.p1b();
			int32_t  delta  = (int32_t)cmd.p2u();
			  if (delta == 0) { Logger::instance()->log("[PReg] REL P delta=0\n"); break; }
			PressureRegulator& reg = PressureRegulator::regP();
			reg.setRelativeTargetSafe(sign, delta);
            // ensure we re-wait even if already in band
            xEventGroupClearBits(_doneEvents, BIT_PRESSURE_P_READY);
            if (PressureTargetPolicy::shouldWaitForReadyAfterTargetChange(reg.isActive())) {
              commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_PRESSURE_P_READY));
            }
			break;
		}
        case CMD_PR_REFUEL_REL: {
			#if (LC_PRESSURE_PORTS > 1)
			bool  sign   = cmd.p1b();
			int32_t  delta  = (int32_t)cmd.p2u();
			  if (delta == 0) { Logger::instance()->log("[PReg] REL R delta=0\n"); break; }
			PressureRegulator& reg = PressureRegulator::regR();
			reg.setRelativeTargetSafe(sign, delta);
			xEventGroupClearBits(_doneEvents, BIT_PRESSURE_R_READY);
			if (PressureTargetPolicy::shouldWaitForReadyAfterTargetChange(reg.isActive())) {
			  commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_PRESSURE_R_READY));
			}
			#else
			Logger::instance()->log("Legacy has no refuel channel");
			#endif
			break;
		}
        case CMD_SET_PW_PRINT: {
			Printer::instance()->setPrintPulse(cmd.p1);
			break;
		}
        case CMD_SET_PW_REFUEL: {
			Printer::instance()->setRefuelPulse(cmd.p1);
			break;
		}
        case CMD_HOME_PRINT: {
          xEventGroupClearBits(_doneEvents, BIT_HOME_P_DONE);
          startRegHomeAsync(&PressureRegulator::regP(), cmd.p1, cmd.p2, cmd.p3, BIT_HOME_P_DONE,
                            !_restartingInterruptedHome && !_vacuumHomeRequired);
          commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_HOME_P_DONE));
          break;
        }
        case CMD_HOME_REFUEL: {
		#if (LC_PRESSURE_PORTS > 1)
		  xEventGroupClearBits(_doneEvents, BIT_HOME_R_DONE);
		  startRegHomeAsync(&PressureRegulator::regR(), cmd.p1, cmd.p2, cmd.p3, BIT_HOME_R_DONE,
		                    !_restartingInterruptedHome && !_vacuumHomeRequired);
		  commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_HOME_R_DONE));
		#else
		  Logger::instance()->log("Legacy has no refuel channel");
		#endif
		  break;
		}
        case CMD_HOME_XY: {
          // p1 = fastHz, p2 = slowHz, p3 = backoffSteps
          uint32_t fastHz = cmd.p1, slowHz = cmd.p2, backoff = cmd.p3;

          // Clear "home done" bits for these axes
          xEventGroupClearBits(_doneEvents, BIT_HOME_X_DONE | BIT_HOME_Y_DONE);

          // Fire both homing tasks in parallel
          startHomeAsync(Stepper::stepperX(), fastHz, slowHz, backoff, BIT_HOME_X_DONE);
          startHomeAsync(Stepper::stepperY(), fastHz, slowHz, backoff, BIT_HOME_Y_DONE);

          // Wait for both to finish
          commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(
              waitForBits(BIT_HOME_X_DONE | BIT_HOME_Y_DONE)
          );
          break;
        }
        case CMD_HOME_PR_BOTH: {
          // p1 = fastHz, p2 = slowHz, p3 = backoffSteps
          uint32_t fastHz   = cmd.p1;
          uint32_t slowHz   = cmd.p2;
          uint32_t backoff  = cmd.p3;

		#if (LC_PRESSURE_PORTS > 1)
		  xEventGroupClearBits(_doneEvents, BIT_HOME_P_DONE | BIT_HOME_R_DONE);
		  startRegHomeAsync(&PressureRegulator::regP(), fastHz, slowHz, backoff, BIT_HOME_P_DONE,
		                    !_restartingInterruptedHome && !_vacuumHomeRequired);
		  startRegHomeAsync(&PressureRegulator::regR(), fastHz, slowHz, backoff, BIT_HOME_R_DONE,
		                    !_restartingInterruptedHome && !_vacuumHomeRequired);
		  commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(
		      waitForBits(BIT_HOME_P_DONE | BIT_HOME_R_DONE)
		  );
		#else
		  xEventGroupClearBits(_doneEvents, BIT_HOME_P_DONE);
		  startRegHomeAsync(&PressureRegulator::regP(), fastHz, slowHz, backoff, BIT_HOME_P_DONE,
		                    !_restartingInterruptedHome);
		  commandCompleted = OrchestratorCompletionPolicy::didInterruptibleWaitComplete(waitForBit(BIT_HOME_P_DONE));
		#endif
          break;
        }
        case CMD_P_VALVE_OPEN: {
        	PressureRegulator::regP().openValve();
			break;
		}
        case CMD_P_VALVE_CLOSE: {
        	PressureRegulator::regP().closeValve();
			break;
		}
        case CMD_R_VALVE_OPEN: {
		#if (LC_PRESSURE_PORTS > 1)
		  PressureRegulator::regR().openValve();
		#else
		  Logger::instance()->log("Legacy has no refuel channel");
		#endif
		  break;
		}
        case CMD_R_VALVE_CLOSE: {
		#if (LC_PRESSURE_PORTS > 1)
		  PressureRegulator::regR().closeValve();
		#else
		  Logger::instance()->log("Legacy has no refuel channel");
		#endif
		  break;
		}
        case CMD_P_REG_START: {
			PressureRegulator::regP().start();
			break;
		}
		case CMD_P_REG_STOP: {
			PressureRegulator::regP().pause();
			break;
		}
		case CMD_R_REG_START: {
		#if (LC_PRESSURE_PORTS > 1)
		  PressureRegulator::regR().start();
		#else
		  Logger::instance()->log("Legacy has no refuel channel");
		#endif
		  break;
		}
		case CMD_R_REG_STOP: {
		#if (LC_PRESSURE_PORTS > 1)
		  PressureRegulator::regR().pause();
		#else
		  Logger::instance()->log("Legacy has no refuel channel");
		#endif
		  break;
		}
		case CMD_RESET_PRINT: {
			commandCompleted = PressureRegulator::regP().resetSyringe(CRASH_TASK_ORCH);
			break;
		}
		case CMD_RESET_REFUEL: {
		#if (LC_PRESSURE_PORTS > 1)
		  commandCompleted = PressureRegulator::regR().resetSyringe(CRASH_TASK_ORCH);
		#else
		  Logger::instance()->log("Legacy has no refuel channel");
		#endif
		  break;
		}
		case CMD_LEDSTRIP_ON: {
			#if LC_HAS_LED_STRIP == 1
			  MX_LEDSTRIP_FadeTo(100,2000);
			#endif
//			MX_LEDSTRIP_FadeTo(100,2000);
			break;
		}
		case CMD_LEDSTRIP_OFF: {
			#if LC_HAS_LED_STRIP == 1
			  MX_LEDSTRIP_FadeTo(0,2000);
			#endif
//			MX_LEDSTRIP_FadeTo(0,500);
			break;
		}
		case CMD_ENABLE_PRINT_PROFILE: {
			  const auto intent = OrchestratorDecode::decodeIntent(
			      {static_cast<uint8_t>(cmd.cmd), cmd.p1u(), cmd.p2u(), cmd.p3u()});
			  MX_GRIPPER_SetRefreshPeriodMs(30000u);
			  if (intent.deferredGripperRefresh) {
			    MX_GRIPPER_EnableDeferredRefresh();
			  } else {
			    MX_GRIPPER_DisableDeferredRefresh();
			    if (!intent.parameterValid) {
			      Logger::instance()->log(
			          "[Gripper] invalid ENABLE_PRINT_PROFILE p1=%lu; refresh disabled\r\n",
			          static_cast<unsigned long>(cmd.p1u()));
			    }
			  }
			  PressureRegulator::regP().setPrintProfile(true);
			#if (LC_PRESSURE_PORTS > 1)
			  PressureRegulator::regR().setPrintProfile(true);
			#endif
			  break;
		    } case CMD_DISABLE_PRINT_PROFILE: {
			  // Stop/clear refresh before pressure-profile teardown so no stale
			  // pending work can cross the profile boundary.
			  MX_GRIPPER_DisableDeferredRefresh();
			  PressureRegulator::regP().setPrintProfile(false);
			#if (LC_PRESSURE_PORTS > 1)
			  PressureRegulator::regR().setPrintProfile(false);
			#endif
			  break;
			} case CMD_SET_GRIPPER_PARAMS: {
				  // p1 = Refresh, p2 = Pulse duration
				  uint32_t refreshPeriod   = cmd.p1;
				  uint32_t pulseDuration   = cmd.p2;
				  MX_GRIPPER_SetRefreshPeriodMs(refreshPeriod);
				  MX_GRIPPER_SetPulseDurationMs(pulseDuration);
				  break;
			} case CMD_REFUEL_VACUUM_ENTER: {
			#if (LC_PRESSURE_PORTS > 1)
				  const int32_t targetRaw = static_cast<int32_t>(cmd.p1u());
				  const uint32_t prepPositionSteps = cmd.p2u();
				  const uint32_t moveHz = cmd.p3u();
				  if (!enterRefuelVacuumModeWithAsyncHome(
				          targetRaw,
				          prepPositionSteps,
				          moveHz, &canceledVacuumHome)) {
				    Logger::instance()->log("[PReg] Refuel vacuum enter failed\r\n");
				    commandCompleted = false;
				  }
			#else
				  Logger::instance()->log("Legacy has no refuel channel");
			#endif
				  break;
			} case CMD_REFUEL_VACUUM_SET_TARGET: {
			#if (LC_PRESSURE_PORTS > 1)
				  const int32_t targetRaw = static_cast<int32_t>(cmd.p1u());
				  if (!PressureRegulator::regR().setVacuumTargetSafe(targetRaw)) {
				    Logger::instance()->log("[PReg] Refuel vacuum target rejected\r\n");
				    commandCompleted = false;
				  }
			#else
				  Logger::instance()->log("Legacy has no refuel channel");
			#endif
				  break;
			} case CMD_REFUEL_VACUUM_EXIT: {
			#if (LC_PRESSURE_PORTS > 1)
				  const int32_t restoreRaw = static_cast<int32_t>(cmd.p1u());
				  if (!PressureRegulator::regR().exitVacuumMode(
				          restoreRaw,
				          CRASH_TASK_ORCH)) {
				    Logger::instance()->log("[PReg] Refuel vacuum exit failed\r\n");
				    commandCompleted = false;
				  }
			#else
				  Logger::instance()->log("Legacy has no refuel channel");
			#endif
				  break;
			} case CMD_SET_REG_RECOVERY_PROFILE: {
				  const uint8_t rawChannel = static_cast<uint8_t>(cmd.p1u() & 0xFFu);
				  if ((rawChannel == RegProfile::kChannelRefuel) &&
				      (regulatorForRegProfileChannel(rawChannel) == nullptr)) {
				    logRegProfileNoChannel("set_recovery", rawChannel);
				    break;
				  }
				  RegProfile::RecoveryStaging& staging =
				      s_regProfileRecoveryStaging[(rawChannel == RegProfile::kChannelRefuel) ? 1u : 0u];
				  const auto result = RegProfile::applyRecoveryChunk(
				      staging,
				      cmd.p1u(),
				      cmd.p2u(),
				      cmd.p3u());
				  if (result.status != RegProfile::Status::Ok) {
				    logRegProfileReject("set_recovery", result.status);
				    break;
				  }
				  if (!result.committed) {
				    break;
				  }
				  PressureRegulator* reg = regulatorForRegProfileChannel(result.channel);
				  if (reg == nullptr) {
				    logRegProfileNoChannel("set_recovery", result.channel);
				    break;
				  }
				  captureRegProfileBaselineIfNeeded();
				  reg->applyRuntimeRecoveryConfig(toRuntimeRecovery(result.config));
				  Logger::instance()->log(
				      "[RegProfile] recovery applied channel=%u\r\n",
				      static_cast<unsigned>(result.channel));
				  break;
			} case CMD_SET_REG_SLEW_PROFILE: {
				  const auto result = RegProfile::decodeSlew(cmd.p1u(), cmd.p2u(), cmd.p3u());
				  if (result.status != RegProfile::Status::Ok) {
				    logRegProfileReject("set_slew", result.status);
				    break;
				  }
				  PressureRegulator* reg = regulatorForRegProfileChannel(result.channel);
				  if (reg == nullptr) {
				    logRegProfileNoChannel("set_slew", result.channel);
				    break;
				  }
				  captureRegProfileBaselineIfNeeded();
				  reg->applyRuntimeSlewConfig(toRuntimeSlew(result.config));
				  Logger::instance()->log(
				      "[RegProfile] slew applied channel=%u\r\n",
				      static_cast<unsigned>(result.channel));
				  break;
			} case CMD_SET_REG_READY_PROFILE: {
				  const auto result = RegProfile::decodeReady(cmd.p1u(), cmd.p2u(), cmd.p3u());
				  if (result.status != RegProfile::Status::Ok) {
				    logRegProfileReject("set_ready", result.status);
				    break;
				  }
				  PressureRegulator* reg = regulatorForRegProfileChannel(result.channel);
				  if (reg == nullptr) {
				    logRegProfileNoChannel("set_ready", result.channel);
				    break;
				  }
				  captureRegProfileBaselineIfNeeded();
				  reg->applyRuntimeReadyConfig(toRuntimeReady(result.config));
				  Logger::instance()->log(
				      "[RegProfile] ready applied channel=%u\r\n",
				      static_cast<unsigned>(result.channel));
				  break;
			} case CMD_RESTORE_REG_PROFILE: {
				  const auto request = RegProfile::decodeRestore(cmd.p1u(), cmd.p2u(), cmd.p3u());
				  if (request.status != RegProfile::Status::Ok) {
				    logRegProfileReject("restore", request.status);
				    break;
				  }
				  if (request.restoreRefuel &&
				      (regulatorForRegProfileChannel(RegProfile::kChannelRefuel) == nullptr)) {
				    logRegProfileNoChannel("restore", RegProfile::kChannelRefuel);
				    break;
				  }
				  if (request.source == RegProfile::RestoreSource::Defaults) {
				    if (request.restorePrint) {
				      PressureRegulator::regP().restoreDefaultRuntimeConfig();
				    }
				#if (LC_PRESSURE_PORTS > 1)
				    if (request.restoreRefuel) {
				      PressureRegulator::regR().restoreDefaultRuntimeConfig();
				    }
				#endif
				    resetRegProfileSessionState();
				    Logger::instance()->log("[RegProfile] defaults restored\r\n");
				    break;
				  }
				  if (s_regProfileBaselineCaptured) {
				    if (request.restorePrint) {
				      PressureRegulator::regP().restoreRuntimeConfigSnapshot(s_regProfileBaselinePrint);
				    }
				#if (LC_PRESSURE_PORTS > 1)
				    if (request.restoreRefuel) {
				      PressureRegulator::regR().restoreRuntimeConfigSnapshot(s_regProfileBaselineRefuel);
				    }
				#endif
				    Logger::instance()->log("[RegProfile] baseline restored\r\n");
				  } else {
				    Logger::instance()->log("[RegProfile] restore baseline no-op\r\n");
				  }
				  resetRegProfileSessionState();
				  break;
			} case CMD_QUERY_REG_PROFILE: {
				  Logger::instance()->log("[RegProfile] query reserved\r\n");
				  break;
			} case CMD_SELFTEST_START: {
				  Comm* comm = Comm::instance();
				  if (!comm || !comm->handle()) {
				    break;
				  }
				  const uint8_t outSeq8 = cmd.seq8;
				  if (cmd.hasSeq32) {
				      comm->sendAckWithSeq32(
				          CMD_QUEUE_ACK,
				          outSeq8,
				          cmd.seq32,
				          true,
				          true,
				          ACK_RESULT_ACCEPTED,
				          false,
				          0u,
				          false,
				          0u
				      );
				  }

				  comm->setStatusPaused(true);
				  _selfTestAbortRequested = false;

				  DiagnosticsRequest request{};
				  request.seq8 = outSeq8;
				  request.runId = SelfTestCommandPolicy::resolveRunId(
				      cmd.hasRunId,
				      cmd.runId,
				      cmd.hasSeq32,
				      cmd.seq32,
				      _currentCmdNum
				  );
				  request.timeoutMs = SelfTestCommandPolicy::resolveTimeoutMs(cmd.hasTimeoutMs, cmd.timeoutMs);
				  request.fullProfile = (cmd.p1Len > 0u) && (cmd.p1u() == 1u);
				  request.runPressureDiagnostics = (cmd.p2Len > 0u) && (cmd.p2u() != 0u);
				  request.exportPressureTrace = request.runPressureDiagnostics;
				  request.selectedPressureTraceTest = (cmd.p3Len >= 2u) ? static_cast<uint16_t>(cmd.p3u() & 0xFFFFu) : 0u;
				  request.selectedDiagnosticId = request.selectedPressureTraceTest;
				  if (request.selectedPressureTraceTest == 2110u) {
				    request.customPressureTrace.enabled = true;
				    request.customPressureTrace.hasChannel = (cmd.traceChannelLen == 1u);
				    request.customPressureTrace.hasPressureMilliPsi = (cmd.tracePressureMilliPsiLen == 2u);
				    request.customPressureTrace.hasPulseUs = (cmd.tracePulseUsLen == 2u);
				    request.customPressureTrace.hasPulseCount = (cmd.tracePulseCountLen == 2u);
				    request.customPressureTrace.hasFrequencyHz = (cmd.traceFrequencyHzLen == 2u);
				    request.customPressureTrace.channel = static_cast<uint8_t>(cmd.traceChannel & 0xFFu);
				    request.customPressureTrace.pressureMilliPsi = static_cast<uint16_t>(cmd.tracePressureMilliPsi & 0xFFFFu);
				    request.customPressureTrace.pulseUs = static_cast<uint16_t>(cmd.tracePulseUs & 0xFFFFu);
				    request.customPressureTrace.pulseCount = static_cast<uint16_t>(cmd.tracePulseCount & 0xFFFFu);
				    request.customPressureTrace.frequencyHz = static_cast<uint16_t>(cmd.traceFrequencyHz & 0xFFFFu);
				  }

				  (void)DiagnosticsRunner::runSelfTest(*this, request);
				  _selfTestAbortRequested = false;
				  break;
								} case CMD_WAIT: {
					  // p1 = wait time (ms)
					  const auto intent = OrchestratorDecode::decodeIntent(
					      {static_cast<uint8_t>(cmd.cmd), cmd.p1u(), cmd.p2u(), cmd.p3u()});
					  uint32_t ms = intent.waitMs;
                            if (ms == 0) {
                              break; // immediate completion
                            }

                    _waitRemainingTicks = msToAtLeast1Tick(ms);

                    TickType_t rem = _waitRemainingTicks;
                    bool completed = pauseAwareDelayTicks(rem);
                    _waitRemainingTicks = rem;
                    commandCompleted = OrchestratorCompletionPolicy::didPauseAwareDelayComplete(
                        completed,
                        static_cast<uint32_t>(_waitRemainingTicks)
                    );
                    break;
                  }
        default:
          // unknown—ignore
      	HAL_GPIO_TogglePin(GPIOA, GPIO_PIN_13);
          break;
      }
  if (!commandCompleted && !canceledVacuumHome &&
      (cmd.cmd == CMD_REFUEL_VACUUM_ENTER || cmd.cmd == CMD_REFUEL_VACUUM_EXIT ||
       cmd.cmd == CMD_REFUEL_VACUUM_SET_TARGET)) {
      // No Resume path exists for partially applied vacuum work. Hold its
      // sequence and the tail for cancellation, never successful retirement.
      // A real fault owns its own retained evidence and recovery sequence.
      taskENTER_CRITICAL();
#if LC_PERFORMANCE_RECORDER
      if (cmd.cmd == CMD_REFUEL_VACUUM_EXIT) {
        const uint8_t stops = _pauseRequested | (_paused << 1) | (_clearRequested << 2) |
                              (_shutdownRequested << 3) | (_sessionResetRequested << 4);
        PressureProbe::exitFailure(stops, _regulatorFault.blocked() ? _regulatorFault.fault.id : 0,
                                   _vacuumTravelStarted);
      }
#endif
      if (!_regulatorFault.blocked()) {
        _vacuumClearRequired = true;
        if (_vacuumTravelStarted) _vacuumHomeRequired = true;
        _paused = true;
      }
      _interruptedCommandHome = false;
      _resumeRequested = false;
      taskEXIT_CRITICAL();
#if LC_PRESSURE_PORTS > 1
      PressureRegulator::regR().cancelVacuumMode();
#endif
      return;
  }
  if (commandCompleted && !_hasInFlightCommand) {
      // A vacuum transition published success with its final state change.
      sampleOrchStack(ORCH_STACK_PHASE_CMD_DONE);
      return;
  }
  // The done event can win a wait just as a stop arrives. Do not convert
  // cooperative cancellation into a home fault or consume the reference.
  if (freshHomeStopped()) return;
  if (commandCompleted && isHomeCommand(cmd.cmd) && !homeCommandSucceeded(cmd.cmd)) {
      latchHomeFailure("home_attempt_failed");
      commandCompleted = false;
  }
  if (!commandCompleted || _regulatorFault.blocked()) {
      return;
  }
  if (isHomeCommand(cmd.cmd)) {
      HomeInterruptionPolicy::noteOutcome(
          _homeLifecycle,
          HomeInterruptionPolicy::Outcome::Succeeded,
          _homeLifecycle.generation);
  }
  sampleOrchStack(ORCH_STACK_PHASE_CMD_DONE);
  retireIfRegulatorsHealthy();
}

// The caller holds the same critical section as the pressure publication.
// A diagnostic using these helpers still owns its enclosing self-test.
void Orchestrator::retireVacuumCommandLocked() {
  auto* o = instance();
  if (!o->_hasInFlightCommand) return;
  switch (o->_activeOpcode) {
    case CMD_REFUEL_VACUUM_ENTER:
      // The worker outcome was verified before vented preparation.
      HomeInterruptionPolicy::noteOutcome(o->_homeLifecycle,
          HomeInterruptionPolicy::Outcome::Succeeded, o->_homeLifecycle.generation);
      break;
    case CMD_REFUEL_VACUUM_EXIT:
    case CMD_REFUEL_VACUUM_SET_TARGET:
      break;
    default: return;
  }
  o->retireIfRegulatorsHealthy();
}

void Orchestrator::retireIfRegulatorsHealthy() {
  taskENTER_CRITICAL();
  if (_trackedSession && (dispenseInterrupted(_trackedSession) || !_trackedWakeConsumed)) {
    taskEXIT_CRITICAL();
    return;
  }
  if (!_regulatorFault.blocked()) {
    if (_vacuumHomeRequired && (_activeOpcode == CMD_HOME_REFUEL || _activeOpcode == CMD_HOME_PR_BOTH)) {
      // Only the normal, outcome-checked command completion can supply the
      // new reference. A stale worker snapshot or an interrupted home cannot.
      if (_paused || _pauseRequested || _clearRequested || _shutdownRequested ||
          _vacuumClearRequired || !homeCommandSucceeded(static_cast<CmdType>(_activeOpcode))) {
        taskEXIT_CRITICAL();
        return;
      }
      _vacuumHomeRequired = false;
    }
    OrchestratorCompletionPolicy::retireCurrentCommand(_currentCmdNum, _lastExecutedCmdNum, _lastRetiredCmdNum);
    _hasInFlightCommand = false;
  }
  taskEXIT_CRITICAL();
}

void Orchestrator::performShutdown(uint8_t byeSeq8, uint32_t byeSeq32, bool have32, bool endSession)
{
//  Logger::instance()->log("Shutdown start\r\n");
  Watchdog_CheckIn(CRASH_TASK_ORCH);

  _clearing = true;

  // 1) Stop anything active
  pauseCurrent();             // pause gantry, printer; clears bits
  cancelCurrent();            // cancel active motion/dispense

  // 2) Stop background tasks/services
  _disarmFlashSession("shutdown", true);
  if (_flashTaskHandle) {
#if LC_PERFORMANCE_RECORDER
    PressureProbe::retiringFlashTask(_flashTaskHandle);
#endif
    vTaskDelete(_flashTaskHandle);
    _flashTaskHandle = nullptr;
  }
//
//  // 3) Pressure regulators and valves safe
  PressureRegulator::regP().pause();
#if LC_PERFORMANCE_RECORDER
  if (endSession) PressureProbe::armShutdown();
#endif
  PressureRegulator::regP().openValve();

#if (LC_PRESSURE_PORTS > 1)
  PressureRegulator::regR().pause();
  PressureRegulator::regR().cancelVacuumMode();
  PressureRegulator::regR().openValve();
#endif
  discardPressureRegulatorResume();

  // 4) Gripper off
  MX_GRIPPER_ForceOff();
//
//  // 5) Disable motors
  Stepper::stepperX()->disableMotor();
  Stepper::stepperY()->disableMotor();
  Stepper::stepperZ()->disableMotor();
  Stepper::stepperP()->disableMotor();
#if (LC_PRESSURE_PORTS > 1)
  Stepper::stepperR()->disableMotor();
#endif
  // 6) Drain queue (no xQueueReset)
  if (_cmdQueue) {
    Command dump;
    while (xQueueReceive(_cmdQueue, &dump, 0) == pdTRUE) { /* discard */ }
  }

  retireAcceptedPendingCommands();
  _hasInFlightCommand = false;
  _interruptedCommandHome = false;
  _resumeRequested = false;
  _pauseAfterSeq32 = 0u;
  _pauseWatermarkReached = false;
  xEventGroupClearBits(_doneEvents,
    BIT_LED_DONE|BIT_STEPPER1_DONE|BIT_STEPPER2_DONE|BIT_STEPPER3_DONE|BIT_PRINTING_DONE|BIT_FLASH_PRINT_DONE|BIT_FLASH_DONE);

  // 7) UI off (asynchronous; don’t block)
//  MX_LEDSTRIP_FadeTo(0, 500);
#if LC_HAS_LED_STRIP
  MX_LEDSTRIP_FadeTo(0,500);
#endif

  // small settle delay for hardware
  Watchdog_CheckIn(CRASH_TASK_ORCH);
  vTaskDelay(pdMS_TO_TICKS(500));
  Watchdog_CheckIn(CRASH_TASK_ORCH);

  PressureRegulator::regP().closeValve();
#if (LC_PRESSURE_PORTS > 1)
  PressureRegulator::regR().closeValve();
#endif//

  _paused = true;     // remain paused until next HELLO
  clearGantryMotionFailure();
  _clearing = false;

  Logger::instance()->log("Shutdown done\r\n");

//   8) Tell host we’re safe. Status is paused, but command bytes still go out.
//  Comm::instance()->sendCommandByte(CMD_BYE_DONE, byeSeq);
  Watchdog_CheckIn(CRASH_TASK_ORCH);
  Comm::instance()->sendAckWithSeq32(CMD_BYE_DONE, byeSeq8, byeSeq32, have32);
}

void Orchestrator::_logHomeTaskStackUsage(const char* taskName,
                                          uint16_t allocWords,
                                          uint16_t hwmWords)
{
  Logger* logger = Logger::instance();
  if (logger == nullptr) {
    return;
  }

  const char* safeTaskName = (taskName != nullptr) ? taskName : "unknown";
  logger->log("[Stack] task=%s alloc_w=%u hwm_w=%u\r\n",
              safeTaskName,
              static_cast<unsigned>(allocWords),
              static_cast<unsigned>(hwmWords));
  if ((hwmWords != 0u) && (hwmWords < HOME_STACK_WARN_WORDS)) {
    logger->log("[StackWarn] task=%s alloc_w=%u hwm_w=%u\r\n",
                safeTaskName,
                static_cast<unsigned>(allocWords),
                static_cast<unsigned>(hwmWords));
  }
}

// ---------- Async homing task ----------
void Orchestrator::_homeTaskEntry(void* ctx)
{
  auto* a = static_cast<HomeTaskArgs*>(ctx);
  Orchestrator* orch = instance();
  const char* taskName = "HomeAx";
  volatile uint16_t* hwmSlot = nullptr;
  if ((orch != nullptr) && (a != nullptr)) {
    if (a->stepper == Stepper::stepperX()) {
      taskName = "HomeX";
      hwmSlot = &orch->_homeXStackHwmWords;
    } else if (a->stepper == Stepper::stepperY()) {
      taskName = "HomeY";
      hwmSlot = &orch->_homeYStackHwmWords;
    } else if (a->stepper == Stepper::stepperZ()) {
      taskName = "HomeZ";
      hwmSlot = &orch->_homeZStackHwmWords;
    }
  }

  for (;;) {
    (void)ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    if (a == nullptr || a->stepper == nullptr) {
      continue;
    }
    a->outcome = a->stepper->home(
        a->fastHz,
        a->slowHz,
        a->backoffSteps,
        &a->cancelToken);

    uint16_t hwmWords = 0u;
#if (INCLUDE_uxTaskGetStackHighWaterMark == 1)
    const UBaseType_t hwm = uxTaskGetStackHighWaterMark(nullptr);
    hwmWords = (hwm > 0xFFFFu) ? 0xFFFFu : static_cast<uint16_t>(hwm);
#endif
    if (hwmSlot != nullptr) {
      *hwmSlot = hwmWords;
    }
    _logHomeTaskStackUsage(taskName, HOME_STACK_WORDS, hwmWords);
    a->active = false;
    xEventGroupSetBits(Orchestrator::getDoneEvents(), a->doneBit);
  }
}

void Orchestrator::startHomeAsync(Stepper* s,
                                  uint32_t fastHz,
                                  uint32_t slowHz,
                                  uint32_t backoffSteps,
                                  EventBits_t doneBit)
{
  createHomeWorkers();
  // Choose a static bank based on which axis we were asked to home
  TaskHandle_t* handle= nullptr;
  HomeTaskArgs* args  = nullptr;
  const char*   name  = "HomeAx";

  if (s == Stepper::stepperX()) {
    handle = &_taskHomeX; args = &_argsHomeX; name = "HomeX";
  } else if (s == Stepper::stepperY()) {
    handle = &_taskHomeY; args = &_argsHomeY; name = "HomeY";
  } else if (s == Stepper::stepperZ()) {
    handle = &_taskHomeZ; args = &_argsHomeZ; name = "HomeZ";
  } else {
    Logger::instance()->log("[Home] No static bank for this axis; refusing blocking fallback\r\n");
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  if (*handle == nullptr) {
    Logger::instance()->log("[Home] Worker unavailable for %s\r\n", name);
    args->outcome = HomeInterruptionPolicy::Outcome::Failed;
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  if (args->active) {
    Logger::instance()->log("[Home] %s already running; ignoring duplicate request\r\n", name);
    args->outcome = HomeInterruptionPolicy::Outcome::Failed;
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  // Populate the (persistent) args
  args->stepper      = s;
  args->fastHz       = fastHz;
  args->slowHz       = slowHz;
  args->backoffSteps = backoffSteps;
  args->doneBit      = doneBit;
  args->cancelToken.requested = false;
  ++args->cancelToken.generation;
  args->outcome = HomeInterruptionPolicy::Outcome::Running;
  args->active = true;
  xTaskNotifyGive(*handle);
}

// ---------------- Regulator async homing ----------------

void Orchestrator::_regHomeTaskEntry(void* ctx)
{
  auto* a = static_cast<RegHomeTaskArgs*>(ctx);
  Orchestrator* orch = instance();
  const char* taskName = "HomePR";
  volatile uint16_t* hwmSlot = nullptr;
  if ((orch != nullptr) && (a != nullptr)) {
    if (a->reg == &PressureRegulator::regP()) {
      taskName = "HomePR_P";
      hwmSlot = &orch->_homePStackHwmWords;
    }
#if (LC_PRESSURE_PORTS > 1)
    else if (a->reg == &PressureRegulator::regR()) {
      taskName = "HomePR_R";
      hwmSlot = &orch->_homeRStackHwmWords;
    }
#endif
  }

  for (;;) {
    (void)ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    if (a == nullptr || a->reg == nullptr) {
      continue;
    }
    a->outcome = a->reg->homeWithValve(
        a->fastHz,
        a->slowHz,
        a->backoffSteps,
        HomeInterruptionPolicy::Origin::Commanded,
        &a->cancelToken,
        a->restoreDispenseOnSuccess);

    uint16_t hwmWords = 0u;
#if (INCLUDE_uxTaskGetStackHighWaterMark == 1)
    const UBaseType_t hwm = uxTaskGetStackHighWaterMark(nullptr);
    hwmWords = (hwm > 0xFFFFu) ? 0xFFFFu : static_cast<uint16_t>(hwm);
#endif
    if (hwmSlot != nullptr) {
      *hwmSlot = hwmWords;
    }
    _logHomeTaskStackUsage(taskName, REG_HOME_STACK_WORDS, hwmWords);
    a->active = false;
    xEventGroupSetBits(Orchestrator::getDoneEvents(), a->doneBit);
  }
}

void Orchestrator::startRegHomeAsync(PressureRegulator* r,
                                     uint32_t fastHz,
                                     uint32_t slowHz,
                                     uint32_t backoffSteps,
                                     EventBits_t doneBit,
                                     bool restoreDispenseOnSuccess,
                                     bool vacuumHome)
{
  TaskHandle_t*    handle = nullptr;
  RegHomeTaskArgs* args   = nullptr;
  const char*      name   = "HomePR";

  if (r == &PressureRegulator::regP()) {
    handle = &_taskHomeP; args = &_argsHomeP; name = "HomePR_P";
  }

#if (LC_PRESSURE_PORTS > 1)
  else if (r == &PressureRegulator::regR()) {
    handle = &_taskHomeR; args = &_argsHomeR; name = "HomePR_R";
  }
#endif

  else {
    Logger::instance()->log("[HomePR] No static bank for this regulator; refusing blocking fallback\r\n");
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  // P may have run or faulted before dispatch reaches R. Skip even lazy
  // creation for a stopped home. The done bit only wakes the waiter.
  if (freshHomeStopped()) {
    if (!args->active) args->outcome = HomeInterruptionPolicy::Outcome::NotStarted;
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  createHomeWorkers();
  if (*handle == nullptr) {
    Logger::instance()->log("[HomePR] Worker unavailable for %s\r\n", name);
    reportRegulatorFault(r == &PressureRegulator::regP() ? 0 : 1,
        RegulatorMotion::Phase::InitialCheck, RegulatorMotion::Reason::StartRejected);
    args->outcome = HomeInterruptionPolicy::Outcome::Failed;
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  if (args->active) {
    Logger::instance()->log("[HomePR] %s already running; ignoring duplicate request\r\n", name);
    reportRegulatorFault(r == &PressureRegulator::regP() ? 0 : 1,
        RegulatorMotion::Phase::InitialCheck, RegulatorMotion::Reason::StartRejected);
    args->outcome = HomeInterruptionPolicy::Outcome::Failed;
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }

  args->reg          = r;
  args->fastHz       = fastHz;
  args->slowHz       = slowHz;
  args->backoffSteps = backoffSteps;
  args->doneBit      = doneBit;
  args->restoreDispenseOnSuccess = restoreDispenseOnSuccess;
  // Admission after worker creation. Once handed off, normal cooperative
  // home cancellation owns this worker through its terminal outcome.
  taskENTER_CRITICAL();
  if ((vacuumHome && vacuumInhibited()) || freshHomeStopped()) {
    args->outcome = HomeInterruptionPolicy::Outcome::NotStarted;
    taskEXIT_CRITICAL();
    xEventGroupSetBits(_doneEvents, doneBit);
    return;
  }
  args->cancelToken.requested = false;
  ++args->cancelToken.generation;
  args->outcome = HomeInterruptionPolicy::Outcome::Running;
  args->active = true;
  taskEXIT_CRITICAL();
  xTaskNotifyGive(*handle);
}

bool Orchestrator::enterRefuelVacuumModeWithAsyncHome(int32_t targetRaw,
                                                      uint32_t prepPositionSteps,
                                                      uint32_t moveHz,
                                                      bool* canceledHome)
{
#if (LC_PRESSURE_PORTS > 1)
  if (vacuumInhibited()) return false;
  if (_argsHomeR.active) {
    Logger::instance()->log("[PReg] Refuel vacuum enter refused: async home already running\r\n");
    return false;
  }

  // The home worker must not resume the old pressure or release the printer
  // between home success and the vented preparation move.
  PressureRegulator::regR().pause();
  xEventGroupClearBits(_doneEvents, BIT_HOME_R_DONE);
  if (vacuumInhibited()) return false;
  startRegHomeAsync(
      &PressureRegulator::regR(),
      PressureRegulator::kHomeFastHzDefault,
      PressureRegulator::kHomeSlowHzDefault,
      PressureRegulator::kHomeBackoffDefault,
      BIT_HOME_R_DONE, false, true);

  const bool homeDone = waitForBit(BIT_HOME_R_DONE);
  if (!homeDone) {
    if (canceledHome && _pauseRequested && !vacuumInterrupted()) {
      cancelActiveHomesForPause();
      if (!waitForHomesSettled(100u)) latchHomeFailure("cancel_timeout");
      else *canceledHome = _argsHomeR.outcome == HomeInterruptionPolicy::Outcome::Canceled;
    }
    Logger::instance()->log("[PReg] Refuel vacuum enter interrupted during async home\r\n");
    return false;
  }
  if (_argsHomeR.outcome != HomeInterruptionPolicy::Outcome::Succeeded) {
    Logger::instance()->log("[PReg] Refuel vacuum enter home failed\r\n");
    return false;
  }

  return PressureRegulator::regR().enterVacuumModeAfterHome(
      targetRaw,
      prepPositionSteps,
      moveHz,
      CRASH_TASK_ORCH);
#else
  Logger::instance()->log("Legacy has no refuel channel");
  return false;
#endif
}


//===========================================================================//
// flash-monitor task
//===========================================================================//
#if LC_HAS_IMAGING == 1
extern TIM_HandleTypeDef htim12;		// Used to time the flash delay accurately down to the microsecond

namespace {
constexpr uint32_t kFlashTriggerReleaseTimeoutMs = 500u;
constexpr uint32_t kFlashAckMinTimeoutMs = 250u;
constexpr uint32_t kFlashAckGraceMs = 250u;
constexpr uint32_t kFlashPrinterQueueTimeoutMs = 5u;
constexpr uint32_t kFlashPrinterGateWaitTimeoutMs = 900u;
}  // namespace


void Orchestrator::setFlashDelay(uint32_t flashDelay) {
	_flashDelay = flashDelay;
}

bool Orchestrator::_isFlashTriggerHigh() const {
  return HAL_GPIO_ReadPin(_trigPort, _trigPin) == GPIO_PIN_SET;
}

void Orchestrator::_clearFlashTaskNotifications() {
  if (!_flashTaskHandle) {
    return;
  }
  (void)xTaskNotifyStateClear(_flashTaskHandle);
}

void Orchestrator::_stopScheduledFlashTimer() {
  HAL_TIM_OC_Stop_IT(&htim12, TIM_CHANNEL_1);
  __HAL_TIM_CLEAR_FLAG(&htim12, TIM_FLAG_CC1|TIM_FLAG_UPDATE);
  __HAL_TIM_SET_COUNTER(&htim12, 0);
}

void Orchestrator::_logFlashArmed() {
  Logger::instance()->log("FLASH_ARMED\r\n");
}

void Orchestrator::_logFlashDisarmed(const char* reason) {
  Logger::instance()->log("FLASH_DISARMED reason=%s\r\n", flashDisarmReasonToken(reason));
}

void Orchestrator::_logFlashFault(FlashSafety::FaultReason reason) {
  Logger::instance()->log("FLASH_FAULT reason=%s\r\n", FlashSafety::faultReasonToken(reason));
}

void Orchestrator::_latchFlashFault(FlashSafety::FaultReason reason, bool deferLog) {
  _stopScheduledFlashTimer();
  FlashCyclePolicy::finish(_flashCycle);
  _flashSafety.sessionArmed = false;
  _flashSafety.awaitingRelease = false;
  _flashSafety.faultLatched = true;
  _flashSafety.faultReason = reason;
  MX_FLASH_SetSafeIdle();
  if (deferLog) {
    _flashFaultLogPending = true;
    return;
  }
  _logFlashFault(reason);
  _logFlashDisarmed("fault");
}

void Orchestrator::_emitPendingFlashFaultLogs() {
  if (!_flashFaultLogPending) {
    return;
  }
  _flashFaultLogPending = false;
  if (_flashSafety.faultLatched) {
    MX_FLASH_SetSafeIdle();
    _logFlashFault(_flashSafety.faultReason);
    _logFlashDisarmed("fault");
  }
}

uint32_t Orchestrator::_flashAckTimeoutMs() const {
  const uint32_t delayMs = (_flashDelay + 999u) / 1000u;
  const uint32_t withGrace = delayMs + kFlashAckGraceMs;
  return (withGrace < kFlashAckMinTimeoutMs) ? kFlashAckMinTimeoutMs : withGrace;
}

bool Orchestrator::_waitForFlashTriggerRelease(uint32_t timeoutMs) {
  const TickType_t timeoutTicks = msToAtLeast1Tick(timeoutMs);
  const TickType_t start = xTaskGetTickCount();
  for (;;) {
    const auto releaseAction = FlashSafety::onReleasePoll(_flashSafety, _isFlashTriggerHigh());
    if (releaseAction == FlashSafety::ReleaseAction::Released) {
      return true;
    }
    if ((xTaskGetTickCount() - start) >= timeoutTicks) {
      return false;
    }
    vTaskDelay(msToAtLeast1Tick(1u));
  }
}

bool Orchestrator::_waitForFlashAckAfter(uint32_t baselineAckCount, uint32_t timeoutMs) {
  if (g_flash_ack_count != baselineAckCount) {
    return true;
  }
  const TickType_t timeoutTicks = msToAtLeast1Tick(timeoutMs);
  const TickType_t start = xTaskGetTickCount();
  while ((xTaskGetTickCount() - start) < timeoutTicks) {
    if (g_flash_ack_count != baselineAckCount) {
      return true;
    }
    vTaskDelay(msToAtLeast1Tick(1u));
  }
  return g_flash_ack_count != baselineAckCount;
}

bool Orchestrator::_waitForFlashPrintDone(uint32_t timeoutMs) {
  const EventBits_t result = xEventGroupWaitBits(
      _doneEvents,
      BIT_FLASH_PRINT_DONE,
      pdTRUE,
      pdTRUE,
      msToAtLeast1Tick(timeoutMs));
  return (result & BIT_FLASH_PRINT_DONE) != 0u;
}

void Orchestrator::_finishFlashMonitorCycle(bool successful) {
  _stopScheduledFlashTimer();
  FlashCyclePolicy::finish(_flashCycle);
  _clearFlashTaskNotifications();
  _flashInProgress = false;
  if (successful) {
    g_flash_task_done_count++;
  }
  xEventGroupSetBits(_doneEvents, BIT_FLASH_DONE);
}

void Orchestrator::_faultFlashMonitorCycle(FlashSafety::FaultReason reason, bool cancelPrinter) {
  if (cancelPrinter) {
    if (auto* printer = Printer::instance()) {
      printer->cancelDispense();
    }
  }
  switch (reason) {
    case FlashSafety::FaultReason::LineStuckHigh:
      g_flash_trigger_release_timeout_count++;
      break;
    case FlashSafety::FaultReason::FlashAckTimeout:
      g_flash_ack_timeout_count++;
      break;
    case FlashSafety::FaultReason::PrintCompletionTimeout:
      g_flash_print_completion_timeout_count++;
      break;
    case FlashSafety::FaultReason::None:
    case FlashSafety::FaultReason::LineHighOnArm:
    case FlashSafety::FaultReason::RetriggerWhileHigh:
    default:
      break;
  }
  _latchFlashFault(reason, false);
  _finishFlashMonitorCycle(false);
}

bool Orchestrator::_armFlashSession() {
  _flashAckLow();
  if (_flashAckTmr) {
    xTimerStop(_flashAckTmr, 0);
  }
  _flashFaultLogPending = false;
  _clearFlashTaskNotifications();
  const auto armAction = FlashSafety::arm(_flashSafety, _isFlashTriggerHigh());
  if (armAction == FlashSafety::ArmAction::FaultLatched) {
    MX_FLASH_SetSafeIdle();
    _logFlashFault(_flashSafety.faultReason);
    _logFlashDisarmed("fault");
    return false;
  }
  MX_FLASH_ArmOutput();
  _logFlashArmed();
  return true;
}

void Orchestrator::_disarmFlashSession(const char* reason, bool clearFault) {
  const bool hadState = FlashSafety::isSessionArmed(_flashSafety) ||
                        FlashSafety::isFaultLatched(_flashSafety) ||
                        _flashSafety.awaitingRelease;
  _stopScheduledFlashTimer();
  FlashCyclePolicy::finish(_flashCycle);
  _flashInProgress = false;
  _flashAckLow();
  if (_flashAckTmr) {
    xTimerStop(_flashAckTmr, 0);
  }
  _clearFlashTaskNotifications();
  _flashFaultLogPending = false;
  MX_FLASH_SetSafeIdle();
  if (hadState) {
    _logFlashDisarmed(reason);
  }
  _flashSafety.sessionArmed = false;
  _flashSafety.awaitingRelease = false;
  if (clearFault) {
    _flashSafety.faultLatched = false;
    _flashSafety.faultReason = FlashSafety::FaultReason::None;
  }
}


// schedule a one-shot callback in N microseconds:
bool Orchestrator::scheduleFlashIn(uint32_t flashCycleId) {
  if (!FlashCyclePolicy::schedule(_flashCycle, flashCycleId)) {
    return false;
  }
  // clear any pending flags
  __HAL_TIM_CLEAR_FLAG(&htim12, TIM_FLAG_CC1|TIM_FLAG_UPDATE);

  // Reset the counter so the delay is "from now"
  __HAL_TIM_SET_COUNTER(&htim12, 0);

  // set compare value = desired delay in µs
  __HAL_TIM_SET_COMPARE(&htim12, TIM_CHANNEL_1, _flashDelay);

  // ARR must be >= CCR+1 so the compare can happen:
  __HAL_TIM_SET_AUTORELOAD(&htim12, _flashDelay + 1);

  // start output-compare with interrupt
  HAL_TIM_OC_Start_IT(&htim12, TIM_CHANNEL_1);
  return true;
}

void Orchestrator::flashNotifyFromISR(uint16_t GPIO_Pin) {
	if (regulatorBlocked()) return;
	if (_instance && GPIO_Pin == _instance->_trigPin && _instance->_flashTaskHandle) {
		g_exti8_count++;
	    const bool lineHigh = _instance->_isFlashTriggerHigh();
	    if (lineHigh && _instance->_flashInProgress &&
	        FlashSafety::isSessionArmed(_instance->_flashSafety) &&
	        !FlashSafety::isFaultLatched(_instance->_flashSafety)) {
	      _instance->g_flash_trigger_ignored_busy_count++;
	      return;
	    }
	    const auto triggerAction = FlashSafety::onTrigger(_instance->_flashSafety, lineHigh);
	    switch (triggerAction) {
          case FlashSafety::TriggerAction::IgnoredDisarmed:
            _instance->g_flash_trigger_ignored_disarmed_count++;
            return;
          case FlashSafety::TriggerAction::IgnoredFaultLatched:
            _instance->g_flash_trigger_ignored_fault_count++;
            return;
          case FlashSafety::TriggerAction::IgnoredBusy:
            _instance->g_flash_trigger_ignored_busy_count++;
            return;
          case FlashSafety::TriggerAction::IgnoredLineLow:
            _instance->g_flash_trigger_ignored_line_low_count++;
            return;
          case FlashSafety::TriggerAction::Accepted:
            _instance->g_flash_trigger_accepted_count++;
            break;
        }

		HAL_GPIO_TogglePin(GPIOA, GPIO_PIN_13);
	    BaseType_t woke = pdFALSE;
	    // Use eSetBits so multiple notifies coalesce into a single event
	    xTaskNotifyFromISR(_instance->_flashTaskHandle, 0x1, eSetBits, &woke);
	    portYIELD_FROM_ISR(woke);

//		BaseType_t woke = pdFALSE;
//		// just poke the FlashTask
//		xTaskNotifyFromISR(
//		  _instance->_flashTaskHandle,
//		  0,            // notification value (unused)
////		      eNoAction,
//		  eIncrement,
//		  &woke
//		);
//		portYIELD_FROM_ISR(woke);
	  }
	}

void Orchestrator::_flashTaskEntry(void* pv) {
  static_cast<Orchestrator*>(pv)->_flashTaskLoop();
}

void Orchestrator::_flashTaskLoop() {
  for (;;) {
    // wait for the EXTI ISR to notify us
//    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
//    xTaskNotifyStateClear(NULL);

	// Wait for a (coalesced) notification
	uint32_t note = 0;
	xTaskNotifyWait(/*ulBitsToClearOnEntry*/0, /*ulBitsToClearOnExit*/0xFFFFFFFFu, &note, portMAX_DELAY);
    g_flash_task_wake_count++;
    _emitPendingFlashFaultLogs();
    if (regulatorBlocked() || !FlashSafety::isSessionArmed(_flashSafety) || FlashSafety::isFaultLatched(_flashSafety)) {
      continue;
    }


    _flashInProgress = true;
    xEventGroupClearBits(_doneEvents, BIT_FLASH_DONE);
    const uint32_t ackBaseline = g_flash_ack_count;
    const uint32_t flashCycleId = FlashCyclePolicy::beginCycle(_flashCycle);

    // Do not schedule flash or actuate valves until the trigger pulse is known low.
    if (!_waitForFlashTriggerRelease(kFlashTriggerReleaseTimeoutMs)) {
      _faultFlashMonitorCycle(FlashSafety::FaultReason::LineStuckHigh, false);
      continue;
    }

    _emitPendingFlashFaultLogs();

    const bool waitForPrintCompletion = (_imagingDroplets != 0u);
    if (!waitForPrintCompletion) {
        if (!Orchestrator::instance()->scheduleFlashIn(flashCycleId)) {
            _finishFlashMonitorCycle(false);
            continue;
        }
    }
    else {
        xEventGroupClearBits(_doneEvents, BIT_FLASH_PRINT_DONE);
        const bool queued = Printer::instance()->enqueueWithTimeout(
            _imagingDroplets,
            _imagingFreq,
            PulseMode::BOTH,
            msToAtLeast1Tick(kFlashPrinterQueueTimeoutMs),
            BIT_FLASH_PRINT_DONE,
            true,
            flashCycleId,
            msToAtLeast1Tick(kFlashPrinterGateWaitTimeoutMs));
        if (!queued) {
          _finishFlashMonitorCycle(false);
          continue;
        }
    }

//    Logger::instance()->log("-FLASH COMP-\r\n");

    if (waitForPrintCompletion) {
      const uint32_t printTimeoutMs = FlashPrintCompletionPolicy::timeoutMs(
          _imagingDroplets,
          _imagingFreq,
          Gripper::DISPENSE_COOLDOWN_MS);
      if (!_waitForFlashPrintDone(printTimeoutMs)) {
        _faultFlashMonitorCycle(FlashSafety::FaultReason::PrintCompletionTimeout, true);
        continue;
      }
      auto* printer = Printer::instance();
      const PrinterDispenseResult result = printer ? printer->getLastDispenseResult() : PrinterDispenseResult::Cancelled;
      const uint32_t resultCycleId = printer ? printer->getLastDispenseResultCycleId() : 0u;
      if (resultCycleId != flashCycleId || printerDispenseResultIsRecoverableNoAck(result)) {
        _finishFlashMonitorCycle(false);
        continue;
      }
    }

    if (!_waitForFlashAckAfter(ackBaseline, _flashAckTimeoutMs())) {
      _faultFlashMonitorCycle(FlashSafety::FaultReason::FlashAckTimeout, false);
      continue;
    }

    _finishFlashMonitorCycle(true);
  }
}

void Orchestrator::_flashAckHigh() {
  HAL_GPIO_WritePin(_flashAckPort, _flashAckPin, GPIO_PIN_SET);
}

void Orchestrator::_flashAckLow() {
  HAL_GPIO_WritePin(_flashAckPort, _flashAckPin, GPIO_PIN_RESET);
}

void Orchestrator::_flashAckTimerCb(TimerHandle_t tmr) {
  auto* self = static_cast<Orchestrator*>(pvTimerGetTimerID(tmr));
  self->_flashAckLow();
}

bool Orchestrator::shouldFireScheduledFlashFromISR() {
  return FlashCyclePolicy::consumeScheduledFire(_flashCycle);
}

bool Orchestrator::noteFlashAckFromISR() {
  if (!FlashCyclePolicy::noteAck(_flashCycle)) {
    return false;
  }
  g_flash_ack_count++;
  return true;
}

extern "C" void MX_FLASH_TriggerCallback(uint16_t GPIO_Pin) {
//	HAL_GPIO_TogglePin(GPIOA, GPIO_PIN_13);
	Orchestrator::instance()->flashNotifyFromISR(GPIO_Pin);
}

extern "C" void MX_FLASH_Acknowledge() {
//	HAL_GPIO_TogglePin(GPIOA, GPIO_PIN_13);
    // Immediately raise the "flash fired" GPIO so the Pi can edge-trigger
    auto* orch = Orchestrator::instance();
    if (!orch->noteFlashAckFromISR()) {
      return;
    }
    orch->_flashAckHigh();

    // Drop it low in ~2 ms via a FreeRTOS software timer
    BaseType_t hpw = pdFALSE;
    if (orch->_flashAckTmr) {
      xTimerStartFromISR(orch->_flashAckTmr, &hpw);
    }
    portYIELD_FROM_ISR(hpw);
}
extern "C" uint8_t MX_FLASH_ShouldFireScheduled() {
    auto* orch = Orchestrator::instance();
    return (orch && orch->shouldFireScheduledFlashFromISR()) ? 1u : 0u;
}
#else

// Safe stubs so the project links even if callbacks remain referenced somewhere.
extern "C" void MX_FLASH_TriggerCallback(uint16_t GPIO_Pin) { (void)GPIO_Pin; }
extern "C" void MX_FLASH_Acknowledge() {}
extern "C" uint8_t MX_FLASH_ShouldFireScheduled() { return 0u; }

//void Orchestrator::scheduleFlashIn() {}
//void Orchestrator::flashNotifyFromISR(uint16_t GPIO_Pin) { (void)GPIO_Pin; }

#endif
