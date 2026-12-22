/*
 * PressureRegulator.h
 *
 *  Created on: Jun 21, 2025
 *      Author: conar
 */

#ifndef INC_PRESSUREREGULATOR_H_
#define INC_PRESSUREREGULATOR_H_
#include "CrashLog.h"
#include "Stepper.h"
#include "PressureSensor.h"
#include "PressureResponsePolicy.h"
#include "PressureTargetPolicy.h"
#include "PressureCadence.h"
#include "PressureTraceRecorder.h"
#include "PressureRegulatorWatchdogPolicy.h"
#include "FreeRTOS.h"
#include "task.h"
#include <cmath>
#include "BoardConfig.h"

class PressureRegulator {
public:
  static constexpr uint32_t kSetpointSlewRawPerSec = 1748u ;
  static constexpr uint32_t kSetpointSlewSpeedCapHz = 16000u;
  static constexpr uint32_t kTransitionTravelWarnAbsSteps = 80000u;
  static constexpr uint32_t kTransitionTravelWarnDeltaSteps = 50000u;
  static constexpr uint32_t kHomeFastHzDefault   = 30000;
  static constexpr uint32_t kHomeSlowHzDefault   = 3000;
  static constexpr uint32_t kHomeBackoffDefault  = 400;

  enum class PulseType : uint8_t {
    Print = 0,
    Refuel = 1
  };

  struct DisturbanceEvent {
    PulseType type = PulseType::Print;
    uint16_t pulseWidthUs = 0;
    uint16_t dropletCount = 1;
    uint16_t pressureAtTrigger = 0;
    uint32_t tickMs = 0;
  };

  struct RecoveryConfig {
    uint16_t activeTicks = 4;
    uint16_t baseBoostHz = 1500;
    uint16_t pulseCoeffHzPerUs = 1;
    uint16_t pressureCoeffHzPerRaw = 1;
    uint16_t maxBoostHz = 8000;
    uint16_t recoveryFloorHz = 0;
    uint16_t recoveryExitErrorRaw = 3;
    uint16_t maxExtendTicks = 0;
    bool allowExtendWhileUndershoot = false;
    bool boostOnlyWhenUndershoot = true;
    bool linearDecay = true;
  };

  struct SlewConfig {
    uint32_t maxHzDeltaUpPerLoop = 2000;
    uint32_t maxHzDeltaDownPerLoop = 2000;
    uint8_t recoveryBypassSlewTicks = 0;
  };

  struct ReadyConfig {
    uint16_t readyTolRaw = 4;
    uint8_t consecutiveSamples = 1;
  };

  /// Configure the regulator loop.
  /// @param stepper       Reference to the Stepper driving this chamber
  /// @param htim          The same TIM_HandleTypeDef* you gave that Stepper
  /// @param targetPressure  Pressure units you want to hold
  /// @param minRateHz     Minimum stepping rate (Hz) in the “coast” region
  /// @param maxRateHz     Maximum stepping rate (Hz) when far off target
  /// @param tolerance     ±range around target in pressure units
  void begin(
    Stepper&            stepper,
    TIM_HandleTypeDef*  htim,
	uint8_t				sensorPort,
	int32_t             targetPressure,
    uint32_t            minRateHz,
    uint32_t            maxRateHz,
	int32_t             tolerance,
    GPIO_TypeDef*       valvePort,
    uint16_t            valvePin,
	uint32_t            doneBit
  );
  /// Start the regulation loop (timer + task)
  void start(bool clearSafetyFault = true, bool transportResume = false);
  void resumeAfterPause();

  /// Pause regulation (timer + task)
  void pause();

  /// Change the target on the fly
  void setTarget(int32_t p);
  void setRelativeTarget(bool sign, int32_t p);
  void setTargetSafe(int32_t requested);
  void setRelativeTargetSafe(bool sign, int32_t delta);
  bool enterVacuumMode(int32_t targetRaw,
                       uint32_t prepPositionSteps,
                       uint32_t moveHz,
                       CrashTaskId callerWatchdogTaskId = CRASH_TASK_NONE);
  bool enterVacuumModeAfterHome(int32_t targetRaw,
                                uint32_t prepPositionSteps,
                                uint32_t moveHz,
                                CrashTaskId callerWatchdogTaskId = CRASH_TASK_NONE);
  bool setVacuumTargetSafe(int32_t requested);
  bool exitVacuumMode(int32_t restoreTargetRaw,
                      CrashTaskId callerWatchdogTaskId = CRASH_TASK_NONE,
                      bool factoryCleanup = false);
  bool isVacuumModeActive() const { return _vacuumMode; }
  bool exitSampleEligible(uint16_t raw) const;  // sensor publication lock
  static bool vacuumArmInhibitedLocked();
  void cancelVacuumMode();
  uint32_t getCurrentArr() const { return _currentArr; }
  uint32_t getTarget() const { return _target; }
  struct TraceTarget { int32_t raw; bool waiting; };
  TraceTarget traceTarget() const { return {_target, _startup.waiting}; }
  void restoreTraceTarget(TraceTarget saved);
  uint32_t getControlTarget() const;
  bool isTargetRamping() const;
  bool enterMotionHold();
  void exitMotionHold();
  bool isMotionHoldActive() const { return _motionHoldActive; }

  bool isActive() const { return _active; }
#if defined(LC_PRESSURE_QUALIFICATION) && LC_PRESSURE_QUALIFICATION == 1
  bool ownsProbeTask(TaskHandle_t handle) const { return handle == _taskHandle; }
#endif
  bool idleForSensorDiagnostic() const { return !_active && !_homing && !_resetting && !_stepping; }

  /// Perform homing sequence with valve open/close around stepper home.
  HomeInterruptionPolicy::Outcome homeWithValve(
      uint32_t fastHz,
      uint32_t slowHz,
      uint32_t backoffSteps,
      HomeInterruptionPolicy::Origin origin = HomeInterruptionPolicy::Origin::Commanded,
      HomeInterruptionPolicy::CancellationToken* cancelToken = nullptr,
      bool restoreDispenseOnSuccess = true);
  HomeInterruptionPolicy::Outcome homeWithValveFast(
      HomeInterruptionPolicy::Origin origin = HomeInterruptionPolicy::Origin::Commanded,
      HomeInterruptionPolicy::CancellationToken* cancelToken = nullptr,
      bool restoreDispenseOnSuccess = true);
  bool cancelActiveHome();
  bool isHoming() const { return _homing; }
  bool verifiedRecoveryReference() const;
  bool hasInterruptedAutonomousHome() const;
  HomeInterruptionPolicy::Outcome restartInterruptedAutonomousHome();
  void discardInterruptedHome();
  void requestSafetyHome();

  bool resetSyringe(CrashTaskId callerWatchdogTaskId = CRASH_TASK_NONE, bool vacuumExit = false);

  void openValve();
  void closeValve();
  PressureResponse::Vent ventCommand() const { return _vent; } // caller holds critical section
  static void logPressureFailure(const PressureResponse::Evidence& evidence, bool diagnostic);
  bool pressurePathAvailable() const;
  bool continuePressureWait(PressureResponse::ReadyWait& wait);
  bool isValveOpen() const {
    return (_valvePort != nullptr) &&
           (_valvePin != 0u) &&
           (HAL_GPIO_ReadPin(_valvePort, _valvePin) == GPIO_PIN_SET);
  }

  // after both have been begun you can call these:
  static PressureRegulator& regP() { return *get(0); }
#if (LC_PRESSURE_PORTS > 1)
  static PressureRegulator& regR() { return *get(1); }
#else
  // Legacy build: keep symbol for compile-compat, but alias to P.
  // If you prefer "hard fail", remove this and update call sites instead.
  static PressureRegulator& regR() { return *get(0); }
#endif
  static PressureRegulator* tryGet(uint8_t sensorPort);

  bool isPressureOk(PressureAdmission* observation = nullptr) const;
  void setRecoveryConfig(const RecoveryConfig& cfg) { _recoveryCfg = cfg; }
  RecoveryConfig getRecoveryConfig() const { return _recoveryCfg; }
  void setReadyConfig(const ReadyConfig& cfg) {
    applyRuntimeReadyConfig(cfg);
  }
  ReadyConfig getReadyConfig() const { return _readyCfg; }
  void notifyPulseStart(const DisturbanceEvent& ev);
  void beginPulseRecovery(const DisturbanceEvent& ev);
  void recordCompletedPulse(const DisturbanceEvent& ev);
  void notifyPulseEnd(const DisturbanceEvent& ev);
  bool isRecoveryActive() const { return _recoveryActive; }
  uint32_t getCurrentRecoveryBoostHz() const { return _recoveryCurrentBoostHz; }
  RegulatorTelemetrySnapshot getTelemetrySnapshot() const;
  void setSlewConfig(const SlewConfig& cfg) { _slewCfg = cfg; }
  SlewConfig getSlewConfig() const { return _slewCfg; }

  struct RuntimeConfigSnapshot {
    RecoveryConfig recovery{};
    ReadyConfig ready{};
    SlewConfig activeSlew{};
    SlewConfig trackSlew{};
    SlewConfig printSlew{};
    bool printProfileEnabled = false;
  };

  RuntimeConfigSnapshot getRuntimeConfigSnapshot() const;
  void restoreRuntimeConfigSnapshot(const RuntimeConfigSnapshot& snapshot);
  void restoreDefaultRuntimeConfig();
  void applyRuntimeRecoveryConfig(const RecoveryConfig& cfg);
  void applyRuntimeSlewConfig(const SlewConfig& cfg);
  void applyRuntimeReadyConfig(const ReadyConfig& cfg);

  // Call ~1–2 ms before opening the droplet valve
  bool beginDispenseQuiet(uint32_t pre_ms = 2);
  // Call immediately after closing the droplet valve
  void endDispenseQuiet(uint32_t post_ms = 3);

  // Switch to the gentler PID while printing arrays
  void setPrintProfile(bool enabled);

  // Attach the "inner end" limit switch (near syringe end)
  // activeHigh=false for the common NO-to-GND wiring with pull-up
  void attachInnerLimitSwitch(GPIO_TypeDef* port,
                              uint16_t      pin,
                              TickType_t    debounceMs = pdMS_TO_TICKS(15),
                              bool          activeHigh  = true);

  // static router from EXTI to the right instance
  static void handleInnerLimitFromIsr(uint16_t pin);

private:
  bool canStart(bool clearSafetyFault);
  void prepareStart(bool transportResume);
  void wakeAfterStart();
  bool commitVacuumTarget(int32_t target, bool vacuum, bool restart);
  bool exitPermittedLocked(PressureSensor& sensor, bool armed = false) const;
  Stepper::DirectMoveStartStatus startControlMove(bool dir, uint32_t hz, bool approach);
  bool waitForAmbient(PressureSensor& sensor, CrashTaskId caller);
  bool exitEndpoint() const;
  enum class VentedMove : uint8_t { Reset, VacuumPrep, VacuumExit };
  RegulatorMotion::Reason moveAndVerify(int32_t target, uint32_t rate, CrashTaskId caller,
                                       VentedMove kind, bool& canceled);
  void motionFailed(RegulatorMotion::Phase phase, RegulatorMotion::Reason reason);
  RegulatorMotion::Progress _driveProgress{};
  PressureResponse::Vent _vent{};
  PressureResponse::Monitor _response{};
  void pressureFailed(const PressureResponse::Evidence& evidence);
  using WatchdogHold = PressureRegulatorWatchdogPolicy::Hold;

  Stepper*           _stepper    = nullptr;
  TIM_HandleTypeDef* _htim       = nullptr;
  int32_t            _target     = 0;
  uint32_t           _minHz      = 0;
  uint32_t           _maxHz      = 0;
  int32_t            _tol        = 0;
  TaskHandle_t       _taskHandle = nullptr;

  int32_t _minTarget   = 1638;        // raw sensor units
  int32_t _vacuumMinTarget = 764;     // -1 psi with current sensor conversion
  int32_t _maxTarget   = 6007;    // raw sensor units (14-bit)
  int32_t _maxCmdStep  = 3000;      // max change allowed per setTargetSafe() call
  int32_t _maxRelStep  = 880;      // max |delta| allowed per relative change

  uint32_t             _doneBit   = 0;

  volatile bool		 _active	 = false;
  PressureTargetPolicy::Startup _startup{};
  uint8_t			 _sensorPort = 0;

  uint32_t			 _printTol	 = 0;
  bool 				 _pressureOk = false;

  PressureResponse::QuietWindow _quiet{};

  // valve control
  GPIO_TypeDef*      _valvePort  = nullptr;
  uint16_t           _valvePin   = 0;
  bool               _homing     = false;
  HomeInterruptionPolicy::Origin _homeOrigin = HomeInterruptionPolicy::Origin::None;
  HomeInterruptionPolicy::Origin _interruptedHomeOrigin = HomeInterruptionPolicy::Origin::None;
  HomeInterruptionPolicy::CancellationToken _localHomeCancelToken{};
  HomeInterruptionPolicy::CancellationToken* _activeHomeCancelToken = nullptr;
  bool				 _resetting	 = false;
  bool               _vacuumMode = false;
  volatile bool      _motionHoldActive = false;
  volatile uint8_t   _watchdogHoldMask =
      PressureRegulatorWatchdogPolicy::holdBit(WatchdogHold::Inactive);
  uint32_t			 _stepLimit	 = 100000;
  uint32_t			 _resetPos	 = 500;

  int32_t activeMinTarget() const { return _vacuumMode ? _vacuumMinTarget : _minTarget; }
  CrashTaskId _watchdogTaskId() const;
  void _synchronizeWatchdogParticipation();
  void _checkInWatchdogIfEligible();
  void _holdWatchdog(WatchdogHold reason);
  void _releaseWatchdog(WatchdogHold reason, bool checkIn);
  bool _canEnterMotionHold() const;
  uint16_t _buildTelemetryFlags() const;
  void _recordTelemetryEvent(RegulatorTelemetryEvent event);

  // control state
  bool     _stepping    = false;
  uint32_t _lastRateHz  = 0;
  bool     _lastDir     = false;
  uint32_t _currentArr = 0;
  volatile uint8_t _lastTelemetryEvent = REG_TEL_EVENT_NONE;
  volatile uint32_t _lastTelemetryEventTickMs = 0;

//  bool 	   wasNegative = false;

  static constexpr uint32_t MAX_STEPS = 10000000;  // “infinite” for our purposes

  static constexpr uint8_t TARGET_RAMP_FRACTIONAL_BITS = 8u;

  int32_t  _controlTargetFixed = 0;
  uint32_t _targetRampLastTickMs = 0;
  bool     _targetRampInitialized = false;
  bool     _targetTransitionMonitorActive = false;
  bool     _targetTransitionTravelLogged = false;
  int32_t  _targetTransitionStartPosition = 0;

  // registry machinery:
#if (LC_PRESSURE_PORTS > 1)
  	static constexpr int MAX_REGS = 2;
#else
    static constexpr int MAX_REGS = 1;
#endif
	static PressureRegulator* _registry[MAX_REGS];
	static int                _regCount;
	static PressureRegulator* get(int i) {
	    // Safe fallback: return first registered regulator if index is invalid
	    if (_regCount <= 0) return nullptr;
	    if (i < 0 || i >= _regCount) return _registry[0];
	    if (_registry[i] == nullptr) return _registry[0];
	    return _registry[i];
	}
	// integer PID (fixed point)
	static constexpr uint32_t GAIN = 1024;      // 10-bit fraction
	static constexpr float    DT   = 0.005f;    // 5 ms
	// Pre-scaled integer gains:
	// KP_S = KP * GAIN
	// KI_S = (KI * DT) * GAIN   (integral accumulates raw error per tick)
	// KD_S = (KD / DT) * GAIN   (derivative is error delta per tick)
	static constexpr int32_t  KP_S = int32_t(30.0f   * GAIN);                 // 30720
	static constexpr int32_t  KI_S = int32_t(1.2f*DT * GAIN + 0.5f);          // 2
	static constexpr int32_t  KD_S = int32_t((0.015f/DT) * GAIN + 0.5f);      // 3072

  int32_t  _lastError = 0;
//	int64_t  _integral  = 0;   // scaled by 1 (since KI_S already has DT)


	  // Runtime-tunable PID gains (start with your existing constants)
	  int32_t _KPc = KP_S, _KIc = KI_S, _KDc = KD_S;
	  // Softer profile for printing (reduce aggressiveness)
	  int32_t _KP_print = KP_S/2, _KI_print = 0, _KD_print = KD_S/2;
	  int32_t _KP_track = KP_S,   _KI_track = KI_S, _KD_track = KD_S;

	  int64_t  _integral  = 0;     // scaled by 1
	  int64_t  _I_contrib = 0;     // tracks _KIc * _integral across gain changes
  RecoveryConfig _recoveryCfg{};
  ReadyConfig _readyCfg{};
  bool _recoveryActive = false;
  uint16_t _recoveryTicksRemaining = 0;
  uint16_t _recoveryTicksInitial = 0;
  uint32_t _recoveryInitialBoostHz = 0;
  uint32_t _recoveryCurrentBoostHz = 0;
  uint16_t _recoveryPressureAtTrigger = 0;
  uint16_t _recoveryPulseWidthUs = 0;
  uint32_t _recoveryTriggerTickMs = 0;
  uint16_t _recoveryTicksExtended = 0;
  uint8_t _recoveryBypassRemaining = 0;
  PressurePulseReadiness _pulseReadiness{};
  bool _traceLastPressureOk = false;

	  static constexpr int64_t I_CAP = 20000;  // same cap used in the loop

  static constexpr uint32_t MAX_HZ_DELTA_PER_LOOP = 2000;
  SlewConfig _slewCfg{};
  SlewConfig _slewCfgTrack{MAX_HZ_DELTA_PER_LOOP, MAX_HZ_DELTA_PER_LOOP, 0};
  SlewConfig _slewCfgPrint{500, 300, 2};
  bool _printProfileEnabled = false;

	//	  static constexpr uint32_t MAX_STEPS = 10000000;


  static void taskEntry(void* pv) {
    static_cast<PressureRegulator*>(pv)->controlLoop();
  }
  void controlLoop();
  PressureTraceChannel traceChannel() const {
    return (_sensorPort == 0u) ? PressureTraceChannel::Print : PressureTraceChannel::Refuel;
  }
  void recordTraceSample(const PressureSensor::ControlSample& sample,
                         int32_t controlTargetRaw,
                         int32_t error,
                         int32_t dErr,
                         uint32_t requestedHz,
                         uint32_t appliedHz,
                         bool dir);
  void recordTraceEvent(PressureTraceEventType type, uint16_t value0 = 0, uint16_t value1 = 0);
  uint32_t computeRecoveryBoostHz() const;
  void loadDefaultRuntimeConfig();
  void seedControlTarget(int32_t targetRaw, uint32_t tickMs);
  int32_t seedFromMeasurement(uint32_t tickMs);
  int32_t advanceControlTarget(uint32_t tickMs);
  int32_t controlTargetRaw() const;
  void updateRequestedTarget(int32_t requestedTarget);
  void updateTargetTransitionMonitor(int32_t position, bool rampActive, bool pressureReady);


  // ---------- Inner-limit (syringe end) support ----------
  GPIO_TypeDef* _innerPort        = nullptr;
  uint16_t      _innerPin         = 0;
  bool          _innerActiveHigh  = false;
  TimerHandle_t _innerDebounceTmr = nullptr;
  IRQn_Type     _innerIRQn        = (IRQn_Type)0;
  uint8_t       _innerLine        = 0; // 0..15

  inline bool _isInnerLimitAsserted() const {
    GPIO_PinState s = HAL_GPIO_ReadPin(_innerPort, _innerPin);
    return (s == GPIO_PIN_SET) == _innerActiveHigh;
  }
  void _onRawInnerLimitInterruptFromIsr();
  void _maskInnerExtiLineFromIsr();
  void _unmaskInnerExtiLineFromIsr();
  void _unmaskInnerExtiLine();
  void _notifyInnerLimitFromIsr(BaseType_t* pxHigherPriorityTaskWoken);
  static void _innerDebounceTimerCb(TimerHandle_t t);

  // Notification bit to request homing from the task context
  static constexpr uint32_t NOTIF_INNER_LIMIT = (1u << 0);
  static constexpr uint32_t NOTIF_SAFETY_HOME = (1u << 1);

};

#endif /* INC_PRESSUREREGULATOR_H_ */
