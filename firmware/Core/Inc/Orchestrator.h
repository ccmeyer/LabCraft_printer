#ifndef ORCHESTRATOR_H
#define ORCHESTRATOR_H

#include "stm32f4xx_hal.h"
#include "FreeRTOS.h"
#include "queue.h"
#include "task.h"
#include "event_groups.h"
#include "semphr.h"
#include "Stepper.h"
#include "PressureRegulator.h"
#include "PressureCadence.h"
#include "PressureProbe.h"
#include "BoardConfig.h"
#include "FlashSafety.h"
#include "FlashCyclePolicy.h"
#include "PrinterCompletionBits.h"
#include "DispenseReceipt.h"
#include "RegulatorPausePolicy.h"
#include "RegulatorMotionPolicy.h"
#include "DiagnosticProfile.h"
#include "DiagnosticControl.h"
#if LC_PRODUCTION_DIAGNOSTICS
#include "SelfTestCommandPolicy.h"
#endif
#include "HomeInterruptionPolicy.h"
#include "Gantry.h"
#include "OrchestratorCompletionPolicy.h"
#include "XyMotionFaultContext.h"

#include <cstdint>
#include <cstring>

class DiagnosticsRunner;

// bit-flags for waiting on completion
#define BIT_LED_DONE      (1u << 0)
#define BIT_STEPPER1_DONE (1u << 1)
#define BIT_STEPPER2_DONE (1u << 2)
#define BIT_STEPPER3_DONE (1u << 3)
#define BIT_STEPPER4_DONE (1u << 4)
#define BIT_STEPPER5_DONE (1u << 5)
#define BIT_PRINTING_DONE PRINTER_COMPLETION_HOST_DONE_BIT
#define BIT_GRIPPER_DONE  (1u << 7)
#define BIT_FLASH_DONE    (1u << 8)
#define BIT_FLASH_PRINT_DONE PRINTER_COMPLETION_FLASH_DONE_BIT
#define BIT_PRESSURE_P_READY    (1u << 9)   // Print regulator
#define BIT_PRESSURE_R_READY    (1u << 10)  // Refuel regulator
#define BIT_HOME_X_DONE   (1u << 11)
#define BIT_HOME_Y_DONE   (1u << 12)
#define BIT_HOME_Z_DONE   (1u << 13)  // optional if you want async Z too
#define BIT_HOME_P_DONE   (1u << 14)
#define BIT_HOME_R_DONE   (1u << 15)



class Orchestrator {
  friend class DiagnosticsRunner;

public:
  bool pressureSessionLive() const {
    taskENTER_CRITICAL();
    const bool live = _pressureSessionLease.live(HAL_GetTick()) && !_selfTestAbortRequested &&
                      !_shutdownRequested && !_pauseRequested && !_clearRequested && !_regulatorFault.blocked();
    taskEXIT_CRITICAL();
    return live;
  }
  // the two command types we currently support
  enum CmdType : uint8_t {
    CMD_LED   = 0x01,  // flash LED
    CMD_MOVE_X  = 0x02,  // move one axis
    CMD_MOVE_Y  = 0x03,  // move one axis
    CMD_MOVE_Z  = 0x04,  // move one axis

	CMD_HOME_X  = 0x05,  // Home one axis
	CMD_HOME_Y  = 0x06,  // Home one axis
	CMD_HOME_Z  = 0x07,  // Home one axis

	CMD_ENABLE_MOTORS = 0x08,
	CMD_DISABLE_MOTORS = 0x09,

	CMD_ABS_X = 0x0A,
	CMD_ABS_Y = 0x0B,
	CMD_ABS_Z = 0x0C,

	CMD_REL_XY = 0x0D,
	CMD_ABS_XY = 0x0E,

	CMD_GRIPPER_OPEN = 0X10,	// Open Gripper
	CMD_GRIPPER_CLOSE = 0X11,	// Close Gripper
	CMD_GRIPPER_OFF = 0X12,	// Stop Gripper

	CMD_PRINT = 0x20,
	CMD_REFUEL = 0x21,
	CMD_DISPENSE = 0x22,
	CMD_DISPENSE_PRINT = 0x23,
	CMD_DISPENSE_REFUEL = 0x24,

	CMD_LEDSTRIP_ON = 0x30,
	CMD_LEDSTRIP_OFF = 0x31,

	CMD_SET_AXIS_MAXSPEED = 0x40,   // p1=axis (0..4), p2=max Hz
	CMD_SET_AXIS_ACCEL    = 0x41,   // p1=axis (0..4), p2=accel (steps/s^2)
	CMD_SET_AXIS_PROFILE  = 0x42,   // p1=axis (0..4), p2=profile (0,1,2)

	CMD_HOME_XY = 0x43,
	CMD_HOME_PR_BOTH = 0x44,
	CMD_RECOVER_REGULATORS = 0x45,

	CMD_WAIT = 0x50,	// p1=wait time (ms)

	CMD_ENABLE_PRINT_PROFILE = 0x60,
	CMD_DISABLE_PRINT_PROFILE = 0x61,
	CMD_SET_GRIPPER_PARAMS = 0x62,
	CMD_REFUEL_VACUUM_ENTER = 0x65,
	CMD_REFUEL_VACUUM_SET_TARGET = 0x66,
	CMD_REFUEL_VACUUM_EXIT = 0x67,
	CMD_SET_REG_RECOVERY_PROFILE = 0x68,
	CMD_SET_REG_SLEW_PROFILE = 0x69,
	CMD_SET_REG_READY_PROFILE = 0x6A,
	CMD_RESTORE_REG_PROFILE = 0x6B,
	CMD_QUERY_REG_PROFILE = 0x6C,

	CMD_INIT_FLASH = 0xC0,
	CMD_STOP_FLASH = 0xC1,
	CMD_SET_FLASH_DURATION = 0xC2,
	CMD_SET_FLASH_DELAY = 0xC3,
	CMD_SET_IMAGING_DROPLETS = 0xC4,


	CMD_SET_PW_PRINT = 0xD0,
	CMD_SET_PW_REFUEL = 0xD1,

	CMD_PR_PRINT = 0xE0,
	CMD_PR_REFUEL = 0xE1,

	CMD_HOME_PRINT = 0xE2,
	CMD_HOME_REFUEL = 0xE3,
	CMD_P_VALVE_OPEN = 0xE4,
	CMD_P_VALVE_CLOSE = 0xE5,
	CMD_R_VALVE_OPEN = 0xE6,
	CMD_R_VALVE_CLOSE = 0xE7,
	CMD_P_REG_START = 0xE8,
	CMD_P_REG_STOP = 0xE9,
	CMD_R_REG_START = 0xEA,
	CMD_R_REG_STOP = 0xEB,

	CMD_PR_PRINT_REL = 0xEC,
	CMD_PR_REFUEL_REL = 0xED,

	CMD_RESET_PRINT = 0xEE,
	CMD_RESET_REFUEL = 0xEF,

	CMD_PAUSE = 0xF0,
    CMD_RESUME = 0xF1,
		CMD_CLEAR = 0xF2,
		CMD_HELLO       = 0xF3,
		CMD_HELLO_ACK   = 0xF4,
		CMD_GOODBYE     = 0xF5,
		CMD_BYE_ACK     = 0xF6,
		CMD_CLEAR_ACK	= 0xF7,
		CMD_BYE_DONE	= 0xF8,
		CMD_RESET_REPORT = 0xF9,

		CMD_SELFTEST_START  = 0xFA,
		CMD_SELFTEST_RESULT = 0xFB,
		CMD_SELFTEST_DONE   = 0xFC,
		CMD_SELFTEST_ABORT  = 0xFD,
		CMD_QUEUE_ACK       = 0xFE,
		CMD_PAUSE_AFTER_SEQ32 = 0xFF
	  };

  // complete packet, decoded from Comm
  struct Command {
    CmdType  cmd;
    uint8_t  seq8;
#if LC_PRODUCTION_DIAGNOSTICS
    bool identityFrame = false;
#endif
    uint32_t  seq32;     // full sequence
    bool      hasSeq32;  // parsed TLV present
    uint32_t  runId = 0;
    bool      hasRunId = false;
    uint32_t  timeoutMs = 0;
    bool      hasTimeoutMs = false;

    uint32_t p1 = 0, p2 = 0, p3 = 0;   // raw 32-bit storage
    uint8_t  p1Len = 0, p2Len = 0, p3Len = 0; // TLV value lengths (0,1,2,4)
    uint32_t traceChannel = 0;
    uint32_t tracePressureMilliPsi = 0;
    uint32_t tracePulseUs = 0;
    uint32_t tracePulseCount = 0;
    uint32_t traceFrequencyHz = 0;
    uint8_t traceChannelLen = 0;
    uint8_t tracePressureMilliPsiLen = 0;
    uint8_t tracePulseUsLen = 0;
    uint8_t tracePulseCountLen = 0;
    uint8_t traceFrequencyHzLen = 0;
#if LC_PERFORMANCE_RECORDER
    PressurePerformance::Stamp received{}; // Internal only, never serialized.
#endif

    // Integer views (unsigned and signed)
    inline uint32_t p1u() const { return p1; }
    inline uint32_t p2u() const { return p2; }
    inline uint32_t p3u() const { return p3; }
    inline int32_t  p1s() const { return int32_t(p1); }
    inline int32_t  p2s() const { return int32_t(p2); }
    inline int32_t  p3s() const { return int32_t(p3); }

    // Boolean flag view (for sign bit you send as 0/1)
    inline bool  p1b() const { return p1 != 0; }
  };

  struct AbsoluteXyExecutionResult {
    CoordinatedStartStatus startStatus = CoordinatedStartStatus::Disabled;
    CoordinatedXyExecutor::TerminalReason terminalReason =
        CoordinatedXyExecutor::TerminalReason::None;
    OrchestratorCompletionPolicy::AbsXyDisposition disposition =
        OrchestratorCompletionPolicy::AbsXyDisposition::MotionFailure;
    bool waitCompleted = false;
    bool endpointMatches = false;
    bool targetsMatch = false;
    bool holdRequested = false;
    bool printHoldAcquired = false;
    bool refuelHoldAcquired = false;
  };

  struct DirectAxisExecutionResult {
    Stepper::DirectMoveStartStatus startStatus =
        Stepper::DirectMoveStartStatus::Unavailable;
    Stepper::DirectMoveSnapshot snapshot{};
    OrchestratorCompletionPolicy::DirectMoveDisposition disposition =
        OrchestratorCompletionPolicy::DirectMoveDisposition::MotionFailure;
    int32_t startPosition = 0;
    int32_t targetPosition = 0;
    int32_t endPosition = 0;
    bool targetCanonical = false;
    bool waitCompleted = false;
    bool endpointMatches = false;
    bool targetsMatch = false;
  };

  Orchestrator();

  static Orchestrator* instance();
  void begin();
//  void waitForBit(uint32_t targetBit);

  // called from ISR to push a new command
  BaseType_t enqueueFromISR(const Command& cmd, BaseType_t* pxHigherPriorityTaskWoken);

  /// allow LEDController to set the DONE bit
  static EventGroupHandle_t getDoneEvents() {
    return instance()->_doneEvents;
  }

  static UBaseType_t getCommandDepth() {
	  return uxQueueMessagesWaiting(instance()->_cmdQueue);
  }

  static uint32_t getLastCmdNum() {
	  return instance()->_lastExecutedCmdNum;
  }

  static uint32_t getLastAcceptedCmdNum() {
      return instance()->_lastAcceptedCmdNum;
  }

  static uint32_t getLastRetiredCmdNum() {
      return instance()->_lastRetiredCmdNum;
  }

  static uint32_t getPauseAfterSeq32() {
      return instance()->_pauseAfterSeq32;
  }

  static bool getPauseWatermarkReached() {
      return instance()->_pauseWatermarkReached;
  }

  static bool isTransportPaused() {
      return instance()->_paused || regulatorBlocked();
  }

  static void notifyAutonomousHomeFailure() {
      if (instance() != nullptr) instance()->_autonomousHomeFailureRequested = true;
  }
  static bool regulatorBlocked() {
    return instance() && instance()->_regulatorFault.blocked();
  }
  static bool vacuumInterrupted() {
    const auto* o = instance();
    return !o || o->_clearRequested || o->_shutdownRequested || o->_sessionResetRequested ||
           (o->_activeOpcode == CMD_SELFTEST_START && o->_hasInFlightCommand && o->_selfTestAbortRequested) ||
           o->_regulatorFault.blocked();
  }
  // Admission only. Ordinary Pause must not change the sensor envelope.
  static bool vacuumInhibited() {
    const auto* o = instance();
    return vacuumInterrupted() || o->_pauseRequested || o->_paused || o->_autonomousHomeFailureRequested ||
           o->_vacuumClearRequired || o->_vacuumHomeRequired;
  }
  static void noteVacuumTravel() { instance()->_vacuumTravelStarted = true; }
  static bool ownsExitLocked(uint32_t session, uint32_t sequence, bool factory, bool armed = false) {
    const auto* o = instance();
    const auto opcode = factory ? CMD_SELFTEST_START : CMD_REFUEL_VACUUM_EXIT;
    return o && !vacuumInterrupted() && !o->_autonomousHomeFailureRequested &&
           !o->_vacuumClearRequired && !o->_vacuumHomeRequired &&
           (armed || (!o->_pauseRequested && !o->_paused)) && o->_sessionDrain == SessionDrain::None &&
           !o->_trackedSession && o->_hasInFlightCommand && o->_activeOpcode == opcode && o->_inFlight.cmd == opcode &&
           o->_currentCmdNum == sequence && o->_activeSequence == sequence &&
           (o->_inFlight.hasSeq32 ? o->_inFlight.seq32 == sequence : o->_inFlight.seq8 == uint8_t(sequence)) &&
           o->dispenseSession() == session;
  }
  static void serviceExitAcks() { instance()->drainAckQueue(); }
  static void retireVacuumCommandLocked();
  static bool recoveringRegulators() {
    return instance() && instance()->_regulatorFault.state == RegulatorMotion::Latch::State::Recovering;
  }
  uint32_t dispenseSession() const { return _regulatorFault.session; }
  bool dispenseInterrupted(uint32_t owner) const {
    return owner != dispenseSession() || _clearRequested || _shutdownRequested;
  }
  bool snapshotDispense(DispenseReceipt& out) const;
  bool packRegulatorStatus(uint8_t (&out)[RegulatorMotion::WireBytes]) const {
    return _regulatorFault.pack(out);
  }
  static void reportRegulatorFault(uint8_t channel, RegulatorMotion::Phase phase,
                                   RegulatorMotion::Reason reason,
                                   const PressureResponse::Evidence* evidence = nullptr);

  static uint32_t getCurrentCmdNum() {
	  return instance()->_currentCmdNum;
  }

  static uint16_t getOrchStackHwmWords() { return instance()->_orchStackHwmWords; }
  static uint8_t getOrchStackPhase() { return instance()->_orchStackPhase; }
  static uint32_t getOrchStackCmdNum() { return instance()->_orchStackCmdNum; }

  static constexpr uint8_t ORCH_STACK_PHASE_UNKNOWN = 0;
  static constexpr uint8_t ORCH_STACK_PHASE_CMD_START = 1;
  static constexpr uint8_t ORCH_STACK_PHASE_ABS_XY_BEFORE_MOVE = 2;
  static constexpr uint8_t ORCH_STACK_PHASE_ABS_XY_AFTER_MOVE = 3;
  static constexpr uint8_t ORCH_STACK_PHASE_ABS_XY_WAIT_X = 4;
  static constexpr uint8_t ORCH_STACK_PHASE_ABS_XY_WAIT_Y = 5;
  static constexpr uint8_t ORCH_STACK_PHASE_CMD_DONE = 6;

  bool waitForBit(EventBits_t bit, uint8_t orchStackPhase = ORCH_STACK_PHASE_UNKNOWN);
  bool waitForHostDispense();
  void latchDispenseFailure();
  bool waitForBits(EventBits_t bits);
  void executeCommand(const Command &cmd);

  // Capture last command to reset the blocking condition
  Command _inFlight{};
  Command _lastPausedCmd;
  uint32_t _currentCmdNum;
  uint32_t _lastExecutedCmdNum;
  uint32_t _lastAcceptedCmdNum;
  uint32_t _lastRetiredCmdNum;
  uint32_t _nextExpectedCmdNum;
  uint32_t _pauseAfterSeq32;
  volatile bool _pauseWatermarkReached = false;

  // epoch/seq tracking
  uint16_t  _seqEpoch             = 0;
  uint8_t   _lastSeq8             = 0;

  volatile bool _pauseRequested  = false;
  volatile bool _vacuumClearRequired = false;
  volatile bool _vacuumHomeRequired = false;
  bool _vacuumTravelStarted = false;
  bool vacuumAllows(CmdType cmd) const;
  bool freshHomeStopped() const;
  void signalFreshHomeStop();
  bool _pressurePauseDeferred = false;
  volatile bool _resumeRequested = false;
  volatile bool _clearRequested  = false;
  // Only the task may drain a previous owner. A retry may establish the
  // new session after the drain, without clearing any failure latches.
  enum class SessionDrain : uint8_t { None, Requested, Unsettled, Settled };
  volatile SessionDrain _sessionDrain = SessionDrain::None;
	  volatile bool _acknowledgeRequested = false;
	  volatile bool _shutdownRequested = false;
	  volatile bool _selfTestAbortRequested = false;
  PressureSessionLease _pressureSessionLease;
  ServiceMotionLease _motionSessionLease;
  bool motionSessionLive() const {
    taskENTER_CRITICAL();
    const bool live = _motionSessionLease.live(HAL_GetTick()) && !_selfTestAbortRequested &&
                      !_paused && !_pauseRequested && !_shutdownRequested && !_clearRequested;
    taskEXIT_CRITICAL();
    return live;
  }
	  volatile bool _sessionResetRequested = false;



  volatile bool _paused = false;
  volatile bool _clearing = false;
  volatile bool _autonomousHomeFailureRequested = false;
  RegulatorMotion::Latch _regulatorFault{};
  PressureResponse::Evidence _pressureFailure{};
  volatile uint32_t _regulatorClearPending = 0;
  void recoverRegulators();
  uint8_t _activeOpcode = 0;
#if LC_PERFORMANCE_RECORDER
  PressurePerformance::HelloSequence _probeHello{};
#endif
#if LC_PRODUCTION_DIAGNOSTICS
  SelfTestCommandPolicy::RetainedSafe _retainedSafe;
  bool retainedSafeIdle() const;
  void runRetainedSafe();
#endif
  uint32_t _activeSequence = 0;
  uint32_t _trackedSession = 0;
  uint16_t _trackedCount = 0;
  bool _trackedWakeConsumed = false;
  volatile uint16_t _undispatchedPairs = 0;
  uint32_t _completedBeforeActive = 0;
  volatile bool _hasInFlightCommand = false;
  bool _interruptedCommandHome = false;
  bool _restartingInterruptedHome = false;
  volatile bool _homeFailureLatched = false;
  volatile bool _gantryMotionFailureLatched = false;
  volatile bool _dispenseFailureLatched = false;
  bool _directMotionContextValid = false;
  Stepper::Axis _directMotionAxis = Stepper::X_AXIS;
  int32_t _directMotionStart = 0;
  int32_t _directMotionTarget = 0;
  uint32_t _directMotionRequestedEdges = 0u;
  HomeInterruptionPolicy::Lifecycle _homeLifecycle{};
  RegulatorPausePolicy::Snapshot _regulatorPauseSnapshot{};

#if LC_PERFORMANCE_RECORDER && !LC_PRESSURE_QUALIFICATION
  DiagnosticControl::Slot _diagnostics;
  bool diagnosticIdle() const;
  bool takeDiagnostic(uint32_t sequence);
#endif
  struct AckMessage {
      uint8_t ackCmd = 0;
      uint8_t seq8 = 0;
#if LC_PERFORMANCE_RECORDER
#if !LC_PRESSURE_QUALIFICATION
      bool diagnosticReservation = false;
#endif
      bool adjacentIdentityHello = false; // Internal only, occupies alignment padding.
#endif
      uint32_t seq32 = 0;
      bool includeSeq32 = false;
      bool includeAckResult = false;
      uint8_t ackResult = 0;
      bool includeExpectedSeq32 = false;
      uint32_t expectedSeq32 = 0;
      bool includeCapabilities = false;
      uint32_t capabilities = 0;
#if LC_PERFORMANCE_RECORDER
      PressurePerformance::Stamp created = PressureProbe::now();
#endif
  };

  void clearQueue();
  void pauseCurrent();
  MotionResumeStatus resumeCurrent();
  void cancelCurrent();
  void pausePressureRegulators();
  void resumePressureRegulators();
  void discardPressureRegulatorResume();
  static bool isHomeCommand(CmdType cmd);
  void createHomeWorkers();
  void cancelActiveHomesForPause();
  bool waitForHomesSettled(uint32_t timeoutMs);
  bool restartInterruptedAutonomousHomes();
  bool homeCommandSucceeded(CmdType cmd) const;
  void latchHomeFailure(const char* reason);
  void retireIfRegulatorsHealthy();
  void discardInterruptedHomes();

  void performShutdown(uint8_t byeSeq8, uint32_t byeSeq32, bool have32, bool endSession);

#if (LC_HAS_IMAGING > 0)

  void flashNotifyFromISR(uint16_t GPIO_Pin);
  void setFlashDelay(uint32_t flashDelay);
  void setImagingDroplets(uint16_t imagingDroplets) { _imagingDroplets = imagingDroplets; }
  bool scheduleFlashIn(uint32_t flashCycleId);

  static uint32_t getFlashDelay()       { return instance()->_flashDelay; }
  static uint32_t getExtCount()         { return instance()->g_exti8_count; }
  static uint32_t getFlashAckCount()    { return instance()->g_flash_ack_count; }
  static uint32_t getFlashTaskWakeCount(){ return instance()->g_flash_task_wake_count; }
  static uint32_t getFlashTaskDoneCount(){ return instance()->g_flash_task_done_count; }
  static uint32_t getFlashInitCmdCount() { return instance()->g_flash_init_cmd_count; }
  static uint32_t getFlashInitOkCount() { return instance()->g_flash_init_ok_count; }
  static uint32_t getFlashInitTaskCreateFailCount() { return instance()->g_flash_init_task_create_fail_count; }
  static uint32_t getFlashInitTimerCreateFailCount() { return instance()->g_flash_init_timer_create_fail_count; }
  static uint32_t getFlashTriggerAcceptedCount() { return instance()->g_flash_trigger_accepted_count; }
  static uint32_t getFlashTriggerIgnoredDisarmedCount() { return instance()->g_flash_trigger_ignored_disarmed_count; }
  static uint32_t getFlashTriggerIgnoredFaultCount() { return instance()->g_flash_trigger_ignored_fault_count; }
  static uint32_t getFlashTriggerIgnoredBusyCount() { return instance()->g_flash_trigger_ignored_busy_count; }
  static uint32_t getFlashTriggerIgnoredLineLowCount() { return instance()->g_flash_trigger_ignored_line_low_count; }
  static uint32_t getFlashTriggerReleaseTimeoutCount() { return instance()->g_flash_trigger_release_timeout_count; }
  static uint32_t getFlashAckTimeoutCount() { return instance()->g_flash_ack_timeout_count; }
  static uint32_t getFlashPrintCompletionTimeoutCount() { return instance()->g_flash_print_completion_timeout_count; }
  static uint16_t getImagingDroplets()  { return instance()->_imagingDroplets; }
  static bool isFlashSessionArmed()     { return FlashSafety::isSessionArmed(instance()->_flashSafety); }
  static bool isFlashFaultLatched()     { return FlashSafety::isFaultLatched(instance()->_flashSafety); }
  static const char* getFlashFaultReason() { return FlashSafety::faultReasonToken(instance()->_flashSafety.faultReason); }
  bool shouldFireScheduledFlashFromISR();
  bool noteFlashAckFromISR();

#else

  // ---- Legacy stubs: compile-safe, return zeros ----
  void flashNotifyFromISR(uint16_t) {}
  void setFlashDelay(uint32_t) {}
  void setImagingDroplets(uint16_t) {}
  bool scheduleFlashIn(uint32_t) { return false; }

  static uint32_t getFlashDelay()       { return 0; }
  static uint32_t getExtCount()         { return 0; }
  static uint32_t getFlashAckCount()    { return 0; }
  static uint32_t getFlashTaskWakeCount(){ return 0; }
  static uint32_t getFlashTaskDoneCount(){ return 0; }
  static uint32_t getFlashInitCmdCount() { return 0; }
  static uint32_t getFlashInitOkCount() { return 0; }
  static uint32_t getFlashInitTaskCreateFailCount() { return 0; }
  static uint32_t getFlashInitTimerCreateFailCount() { return 0; }
  static uint32_t getFlashTriggerAcceptedCount() { return 0; }
  static uint32_t getFlashTriggerIgnoredDisarmedCount() { return 0; }
  static uint32_t getFlashTriggerIgnoredFaultCount() { return 0; }
  static uint32_t getFlashTriggerIgnoredBusyCount() { return 0; }
  static uint32_t getFlashTriggerIgnoredLineLowCount() { return 0; }
  static uint32_t getFlashTriggerReleaseTimeoutCount() { return 0; }
  static uint32_t getFlashAckTimeoutCount() { return 0; }
  static uint32_t getFlashPrintCompletionTimeoutCount() { return 0; }
  static uint16_t getImagingDroplets()  { return 0; }
  static bool isFlashSessionArmed()     { return false; }
  static bool isFlashFaultLatched()     { return false; }
  static const char* getFlashFaultReason() { return "none"; }
  bool shouldFireScheduledFlashFromISR() { return false; }
  bool noteFlashAckFromISR() { return false; }

#endif

  TimerHandle_t    _flashAckTmr = nullptr;   // FreeRTOS software timer to clear the strobe
  void         _flashAckHigh();
  void         _flashAckLow();

  void startHomeAsync(Stepper* s,
                      uint32_t fastHz,
                      uint32_t slowHz,
                      uint32_t backoffSteps,
                      EventBits_t doneBit);

  void startRegHomeAsync(PressureRegulator* r,
                         uint32_t fastHz,
                         uint32_t slowHz,
                         uint32_t backoffSteps,
                         EventBits_t doneBit,
                         bool restoreDispenseOnSuccess = true,
                         bool vacuumHome = false);

  bool enterRefuelVacuumModeWithAsyncHome(int32_t targetRaw,
                                          uint32_t prepPositionSteps,
                                          uint32_t moveHz,
                                          bool* canceledHome = nullptr);

private:
  static Orchestrator* 	_instance;

  static void            _taskEntry(void* pv);
  void                   _run();
  BaseType_t             enqueueAckFromISR(const AckMessage& ack, BaseType_t* pxHigherPriorityTaskWoken);
  void                   drainAckQueue();
  void                   retireAcceptedPendingCommands();
  void                   applyPauseAfterWatermark();
  AbsoluteXyExecutionResult executeAbsoluteXy(int32_t targetX,
                                               int32_t targetY,
                                               uint32_t feedHz,
                                               bool latchFailure,
                                               uint32_t diagnosticTimeoutMs = 0u);
  DirectAxisExecutionResult executeDirectAxis(const Command& cmd,
                                              Stepper* stepper,
                                              EventBits_t doneBit,
                                              bool latchFailure = true);
  bool validateResumedDirectAxis(const Command& cmd);
  OrchestratorCompletionPolicy::AbsXyResumeDisposition inspectResumedAbsoluteXy(
      int32_t targetX,
      int32_t targetY,
      AbsoluteXyExecutionResult& result,
      GantryPosition& position,
      CoordinatedXySnapshot& snapshot);
  bool validateResumedAbsoluteXy(int32_t targetX,
                                 int32_t targetY,
                                 bool waitCompleted);
  void latchCoordinatedXyMotionFailure(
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
      bool resumeValidation = false);
  void latchDirectAxisMotionFailure(const Command& cmd,
                                    const DirectAxisExecutionResult& result,
                                    bool startAccepted,
                                    bool controlInterrupted,
                                    bool resumeValidation = false);
  void latchGantryMotionFailure(const XyMotionFaultContext& context);
  void clearGantryMotionFailure();

  QueueHandle_t          _cmdQueue;
  QueueHandle_t          _ackQueue;
  TaskHandle_t           _taskHandle;
  EventGroupHandle_t     _doneEvents;

  // --- CMD_WAIT support (pause-aware, resume-able) ---
  TickType_t _waitRemainingTicks = 0;

  static constexpr uint32_t WAIT_QUANTUM_MS = 20;

  bool pauseAwareDelayTicks(TickType_t& remainingTicks);
  static TickType_t msToAtLeast1Tick(uint32_t ms);
  void sampleOrchStack(uint8_t phase);

  TaskHandle_t   _flashTaskHandle = nullptr;
  // flash-monitor task entry
  static void      _flashTaskEntry(void* pv);
  // flash-monitor task loop
  void             _flashTaskLoop();

  GPIO_TypeDef*      _trigPort;
  uint16_t           _trigPin;
  uint32_t			 _flashDelay;
  uint16_t			 _imagingDroplets;
  uint16_t			 _imagingFreq;
  volatile uint16_t _orchStackHwmWords = 0;
  volatile uint8_t _orchStackPhase = ORCH_STACK_PHASE_UNKNOWN;
  volatile uint32_t _orchStackCmdNum = 0;

  static constexpr uint32_t kFlashAckMs = 5; // how long to hold the "flash fired" pin high

  // GPIO that reports "flash fired" to the Pi
  GPIO_TypeDef*    _flashAckPort = GPIOE;
  uint16_t         _flashAckPin  = GPIO_PIN_12;
  FlashSafety::State _flashSafety{};
  FlashCyclePolicy::State _flashCycle{};
  volatile bool _flashFaultLogPending = false;
  volatile uint32_t g_exti8_count = 0;
  volatile uint32_t g_flash_ack_count = 0;
  volatile uint32_t g_flash_task_wake_count = 0;
  volatile uint32_t g_flash_task_done_count = 0;
  volatile uint32_t g_flash_init_cmd_count = 0;
  volatile uint32_t g_flash_init_ok_count = 0;
  volatile uint32_t g_flash_init_task_create_fail_count = 0;
  volatile uint32_t g_flash_init_timer_create_fail_count = 0;
  volatile uint32_t g_flash_trigger_accepted_count = 0;
  volatile uint32_t g_flash_trigger_ignored_disarmed_count = 0;
  volatile uint32_t g_flash_trigger_ignored_fault_count = 0;
  volatile uint32_t g_flash_trigger_ignored_busy_count = 0;
  volatile uint32_t g_flash_trigger_ignored_line_low_count = 0;
  volatile uint32_t g_flash_trigger_release_timeout_count = 0;
  volatile uint32_t g_flash_ack_timeout_count = 0;
  volatile uint32_t g_flash_print_completion_timeout_count = 0;

  bool _isFlashTriggerHigh() const;
  void _stopScheduledFlashTimer();
  void _clearFlashTaskNotifications();
  bool _armFlashSession();
  void _disarmFlashSession(const char* reason, bool clearFault);
  void _latchFlashFault(FlashSafety::FaultReason reason, bool deferLog);
  void _emitPendingFlashFaultLogs();
  uint32_t _flashAckTimeoutMs() const;
  bool _waitForFlashTriggerRelease(uint32_t timeoutMs);
  bool _waitForFlashAckAfter(uint32_t baselineAckCount, uint32_t timeoutMs);
  bool _waitForFlashPrintDone(uint32_t timeoutMs);
  void _finishFlashMonitorCycle(bool successful);
  void _faultFlashMonitorCycle(FlashSafety::FaultReason reason, bool cancelPrinter);
  void _logFlashArmed();
  void _logFlashDisarmed(const char* reason);
  void _logFlashFault(FlashSafety::FaultReason reason);

  static void _flashAckTimerCb(TimerHandle_t);

  volatile bool _flashInProgress = false;


  static void _homeTaskEntry(void* ctx);
  struct HomeTaskArgs {
    Stepper*   stepper;
    uint32_t   fastHz;
    uint32_t   slowHz;
    uint32_t   backoffSteps;
    EventBits_t doneBit;
    volatile bool active = false;
    volatile HomeInterruptionPolicy::Outcome outcome = HomeInterruptionPolicy::Outcome::NotStarted;
    HomeInterruptionPolicy::CancellationToken cancelToken{};
  };

  static void _regHomeTaskEntry(void* ctx);
  struct RegHomeTaskArgs {
    PressureRegulator* reg;
    uint32_t           fastHz;
    uint32_t           slowHz;
    uint32_t           backoffSteps;
    EventBits_t        doneBit;
    bool               restoreDispenseOnSuccess = true;
    volatile bool      active = false;
    volatile HomeInterruptionPolicy::Outcome outcome = HomeInterruptionPolicy::Outcome::NotStarted;
    HomeInterruptionPolicy::CancellationToken cancelToken{};
  };

  // ---- Static stacks/TCBs for homing tasks (no heap allocation) ----
  static constexpr uint16_t HOME_STACK_WORDS      = 768;  // 3072 bytes
  static constexpr uint16_t REG_HOME_STACK_WORDS  = 768;  // ~3072 bytes
  static constexpr uint16_t HOME_STACK_WARN_WORDS = 128;  // minimum acceptable free headroom

  static void _logHomeTaskStackUsage(const char* taskName,
                                     uint16_t allocWords,
                                     uint16_t hwmWords);

  // X & Y home tasks
  StaticTask_t  _tcbHomeX{};
  StaticTask_t  _tcbHomeY{};
  StaticTask_t  _tcbHomeZ{};
  StackType_t   _stackHomeX[HOME_STACK_WORDS];
  StackType_t   _stackHomeY[HOME_STACK_WORDS];
  StackType_t   _stackHomeZ[HOME_STACK_WORDS];
  TaskHandle_t  _taskHomeX = nullptr;
  TaskHandle_t  _taskHomeY = nullptr;
  TaskHandle_t  _taskHomeZ = nullptr;
  HomeTaskArgs  _argsHomeX{};
  HomeTaskArgs  _argsHomeY{};
  HomeTaskArgs  _argsHomeZ{};
  volatile uint16_t _homeXStackHwmWords = 0u;
  volatile uint16_t _homeYStackHwmWords = 0u;
  volatile uint16_t _homeZStackHwmWords = 0u;

  // P regulator home task
  StaticTask_t     _tcbHomeP{};
  StackType_t      _stackHomeP[REG_HOME_STACK_WORDS];
  TaskHandle_t     _taskHomeP = nullptr;
  RegHomeTaskArgs  _argsHomeP{};
  volatile uint16_t _homePStackHwmWords = 0u;

#if (LC_PRESSURE_PORTS > 1)
  // R regulator home task (only on dual-channel machines)
  StaticTask_t     _tcbHomeR{};
  StackType_t      _stackHomeR[REG_HOME_STACK_WORDS];
  TaskHandle_t     _taskHomeR = nullptr;
  RegHomeTaskArgs  _argsHomeR{};
  volatile uint16_t _homeRStackHwmWords = 0u;
#endif
};

#endif // ORCHESTRATOR_H
