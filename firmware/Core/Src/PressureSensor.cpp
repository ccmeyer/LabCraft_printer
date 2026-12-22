/*
 * PressureSensor.cpp
 *
 *  Created on: Jun 17, 2025
 *      Author: conar
 */

#include "PressureSensor.h"
#include "DiagnosticProfile.h"
#include "PressureSensorFocusPolicy.h"
#include "PressureRegulator.h"
#include "Orchestrator.h"
#include "PressureRegulatorMath.h"
#include "Logger.h"
#include "FreeRTOS.h"
#include "task.h"
#include "WatchdogSupervisor.h"
#include "PressureSensorWatchdogTelemetry.h"


extern "C" {
  #include "stm32f4xx_hal_i2c.h"    // <-- this declares HAL_I2C_Init(I2C_HandleTypeDef *hi2c)
}

namespace {
constexpr uint32_t kPressureI2cTimeoutMs = 20u;
PressureSensorWatchdogState g_pressureWatchdogTelemetry{};
TaskHandle_t g_pressureTaskHandle = nullptr;

void setTelemetryPhase(PressureSensorWatchdogPhase phase)
{
  PressureSensorWatchdogTelemetry_SetPhase(&g_pressureWatchdogTelemetry, phase, HAL_GetTick());
}

void noteTelemetryRecovery()
{
  PressureSensorWatchdogTelemetry_NoteRecovery(&g_pressureWatchdogTelemetry);
}
}


// singleton init
PressureSensor* PressureSensor::_instance = nullptr;

PressureSensor::PressureSensor(I2C_HandleTypeDef* hi2c,
                               uint8_t tcaAddr,
                               uint8_t sensorAddr,
                               TickType_t readIntervalMs)
  : _hi2c(hi2c),
    _tcaAddr(tcaAddr),
    _sensorAddr(sensorAddr),
    _readInterval(pdMS_TO_TICKS(readIntervalMs))
{
  // Safety defaults: disabled until user sets a limit
  _safetyRawMax[0] = _safetyRawMax[1] = 0;
  _overCtr[0] = _overCtr[1] = 0;
  _faultLatched[0] = _faultLatched[1] = false;
}

PressureSensor* PressureSensor::instance() {
  return _instance;
}

// call this once, right after MX_I2C#_Init() but before any I²C traffic
void PressureSensor::I2C1_BusRecovery()
{
  static_assert(PRESSURE_SENSOR_WDG_RECOVERY_DELAY_TICKS == ((9u * 2u) + 2u),
                "recovery delay telemetry must match the GPIO recovery sequence");
  // fetch the pins from your singleton
  auto *self = PressureSensor::instance();

  HAL_I2C_DeInit(self->_hi2c);
  // 1) Temporarily reconfigure SCL & SDA as open‐drain GPIOs:
  GPIO_InitTypeDef gpio = {};
  gpio.Mode  = GPIO_MODE_OUTPUT_OD;
  gpio.Pull  = GPIO_PULLUP;
  gpio.Speed = GPIO_SPEED_FREQ_HIGH;


  // change these to the pins your I²C1 uses:
  gpio.Pin  = self->_SCLPin;
	HAL_GPIO_Init(self->_SCLPort, &gpio);

	gpio.Pin  = self->_SDAPin;
	HAL_GPIO_Init(self->_SDAPort, &gpio);

	// 2) Clock SCL at least 9× to free SDA
	for (int i = 0; i < 9; ++i) {
	  HAL_GPIO_WritePin(self->_SCLPort, self->_SCLPin, GPIO_PIN_SET);
	  vTaskDelay(1);
	  HAL_GPIO_WritePin(self->_SCLPort, self->_SCLPin, GPIO_PIN_RESET);
	  vTaskDelay(1);
	}

	// 3) Generate STOP: SDA high when SCL high
	HAL_GPIO_WritePin(self->_SDAPort, self->_SDAPin, GPIO_PIN_RESET);
	HAL_GPIO_WritePin(self->_SCLPort, self->_SCLPin, GPIO_PIN_SET);
	vTaskDelay(1);
	HAL_GPIO_WritePin(self->_SDAPort, self->_SDAPin, GPIO_PIN_SET);
	vTaskDelay(1);
  // 4) Re-init pins back to AF-OD for I2C
  //    (re-call CubeMX-generated init)
//  MX_I2C1_Init();
  HAL_I2C_Init(self->_hi2c);
}

void PressureSensor::begin() {
  // nothing special on I2C side—MX_I2C#_Init() was run by CubeMX
  _instance = this;
  PressureSensorWatchdogTelemetry_Init(&g_pressureWatchdogTelemetry, HAL_GetTick());

  // now create our FreeRTOS task:
  xTaskCreate(
    taskEntry,
    "Pressure",
    256,
    this,
    tskIDLE_PRIORITY+1,
    &_taskHandle
  );
  g_pressureTaskHandle = _taskHandle;
}

void PressureSensor::start() {
  // let the task run
  vTaskResume(_taskHandle);
}

void PressureSensor::stop() {
  vTaskSuspend(_taskHandle);
}

void PressureSensor::taskEntry(void* pv) {
  // unwrap pointer and loop forever
  static_cast<PressureSensor*>(pv)->taskLoop();
  vTaskDelete(nullptr);
}

void PressureSensor::taskLoop() {
    uint8_t port = 0;
    Watchdog_EnableTask(CRASH_TASK_PRESSURE);

    // run bus-recovery once up front:
    setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_RECOVER_SELECT);
    noteTelemetryRecovery();
    I2C1_BusRecovery();     // drain off any stuck bus low


    // skip the first 10 reads
    setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_DELAY);
    for (int i = 0; i < 10; ++i) { vTaskDelay(_readInterval); }

    for (;;) {
        const uint32_t loopStartMs = HAL_GetTick();
        PressureSensorWatchdogTelemetry_NoteLoopStart(&g_pressureWatchdogTelemetry, loopStartMs);
        Watchdog_CheckIn(CRASH_TASK_PRESSURE);
//    	Logger::instance()->log("TEST %u\r\n", port);
        bool focusEnabled = false;
        uint8_t focusPort = 0;
        taskENTER_CRITICAL();
        focusEnabled = _diagnosticFocusEnabled;
        focusPort = _diagnosticFocusPort;
        port = PressureSensorFocusPolicy::portForRead(port, _numPorts, focusEnabled, focusPort);
        if (port == 1u) _refuelExit.startRead();
#if LC_PRESSURE_QUALIFICATION == 1
        if (port == 1u && _refuelExit.monitored()) PressureProbe::exitStart(_refuelExit.serial);
#endif
        taskEXIT_CRITICAL();
        // 1) switch the I²C multiplexer
        setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_SELECT_PORT);
#if LC_PRESSURE_QUALIFICATION == 1
        const auto selectStatus = selectPort(port);
        if (selectStatus != HAL_OK) {
#else
        if (selectPort(port) != HAL_OK) {
#endif
            taskENTER_CRITICAL();
            _channels[port].reject(RejectReason::Acquisition);
            if (port == 1u) _refuelExit.finishRead(_channels[port].sample, false);
#if LC_PRESSURE_QUALIFICATION == 1
            if (port == 1u && _refuelExit.monitored())
              PressureProbe::exitRead(_refuelExit.serial, HAL_GetTick(), _refuelExit.approaching(),
                                      _channels[port].sample);
            PressureProbe::sensor(port, _channels[port].sample, PressureShutdown::Unobserved,
                                  true, selectStatus, HAL_I2C_GetError(_hi2c));
#endif
            taskEXIT_CRITICAL();
            PressureSensorWatchdogTelemetry_NoteSelectFailure(&g_pressureWatchdogTelemetry);
            setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_RECOVER_SELECT);
            noteTelemetryRecovery();
            I2C1_BusRecovery();
            port = PressureSensorFocusPolicy::nextPortAfterRead(port, _numPorts, focusEnabled, focusPort);
            setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_DELAY);
            vTaskDelay(pdMS_TO_TICKS(2));
            continue;
        }

        // 2) grab a raw reading and validate it for control use
        uint8_t frame[4]{};
        setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_READ_SENSOR);
        const uint32_t readStartMs = HAL_GetTick();
        const auto readStatus = HAL_I2C_Master_Receive(_hi2c, _sensorAddr << 1, frame, sizeof(frame), kPressureI2cTimeoutMs);
        const uint32_t readTick = HAL_GetTick();
        const uint32_t readElapsedMs = readTick - readStartMs;
        const uint16_t word = (static_cast<uint16_t>(frame[0]) << 8) | frame[1];
        taskENTER_CRITICAL();
        LC_PROBE_START();
        const auto* regulator = PressureRegulator::tryGet(port);
        const bool ventOpening = regulator && regulator->ventCommand().opening(readTick) &&
                                 regulator->isValveOpen();
        const bool vacuum = regulator && regulator->isVacuumModeActive();
        const auto limits = pressureValidation(port, vacuum, regulator && regulator->isActive(),
            vacuum && (_faultLatched[port] || Orchestrator::vacuumInterrupted()));
        const bool observation = _channels[port].observe(readStatus == HAL_OK, word, readTick,
                                                          limits, ventOpening);
        if (port == 1u) {
          const auto& sample = _channels[port].sample;
          _refuelExit.finishRead(sample, _refuelExit.approaching() && vacuum &&
              regulator->exitSampleEligible(sample.raw));
#if LC_PRESSURE_QUALIFICATION == 1
          if (_refuelExit.monitored()) PressureProbe::exitRead(_refuelExit.serial, readTick, vacuum, sample);
#endif
        }
        if (_probe.measuring && _channels[port].sample.valid) _probe.measurement(port, readTick);
        LC_PROBE_END(Sample);
#if LC_PRESSURE_QUALIFICATION == 1
        // Reuse the GPIO result above. Outside the command window no pin was read.
        const auto pin = ventOpening ? PressureShutdown::High :
            regulator && regulator->ventCommand().opening(readTick) ? PressureShutdown::Low :
            PressureShutdown::Unobserved;
        PressureProbe::sensor(port, _channels[port].sample, pin, false,
                              readStatus, readStatus == HAL_OK ? 0u : HAL_I2C_GetError(_hi2c));
#endif
        taskEXIT_CRITICAL();
        if (readStatus != HAL_OK) {
          const uint32_t readHalError = HAL_I2C_GetError(_hi2c);
          PressureSensorWatchdogTelemetry_NoteReadFailure(
              &g_pressureWatchdogTelemetry,
              static_cast<uint8_t>(readStatus),
              readElapsedMs,
              readHalError);
          setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_RECOVER_READ);
          noteTelemetryRecovery();
          PressureSensorWatchdogTelemetry_NoteReadRecoveryStart(
              &g_pressureWatchdogTelemetry, HAL_GetTick());
          I2C1_BusRecovery();
          PressureSensorWatchdogTelemetry_NoteReadRecoveryComplete(
              &g_pressureWatchdogTelemetry, HAL_GetTick());
        }
        setTelemetryPhase(PRESSURE_SENSOR_WDG_PHASE_PROCESS_SAMPLE);
        if (observation && _safetyEnabled && _safetyRawMax[port] != 0 && !_faultLatched[port]) {
          if (_channels[port].sample.avg > (int32_t)_safetyRawMax[port]) {
            if (++_overCtr[port] >= SAFETY_HITS) {
              _overCtr[port] = 0;
              _faultLatched[port] = true;

              const uint16_t average = _channels[port].sample.avg;
              const uint16_t limit = _safetyRawMax[port];

              // Route the safety home onto the regulator task so the pressure task
              // does not block long enough to starve the watchdog.
              if (port == 0) {
                PressureRegulator::regP().requestSafetyHome();
              } else {
                PressureRegulator::regR().requestSafetyHome();
              }
              Logger::instance()->fault(FaultLine("[PS] Over-pressure trip on port ").number(port)
                  .append(": avg=").number(average).append(", limit=").number(limit).append("\r\n"));
            }
          } else {
            _overCtr[port] = 0;
          }
        }

        // 4) next port (works for 1 or 2; diagnostic focus holds one port)
        taskENTER_CRITICAL();
        focusEnabled = _diagnosticFocusEnabled;
        focusPort = _diagnosticFocusPort;
        taskEXIT_CRITICAL();
        port = PressureSensorFocusPolicy::nextPortAfterRead(port, _numPorts, focusEnabled, focusPort);
        // 5) delay before the next read
        const uint32_t loopCompleteMs = HAL_GetTick();
        PressureSensorWatchdogTelemetry_NoteLoopComplete(&g_pressureWatchdogTelemetry, loopCompleteMs);
        PressureSensorWatchdogTelemetry_SetPhase(&g_pressureWatchdogTelemetry,
                                                 PRESSURE_SENSOR_WDG_PHASE_DELAY,
                                                 loopCompleteMs);
        vTaskDelay(_readInterval);
    }
}

HAL_StatusTypeDef PressureSensor::selectPort(uint8_t port) {
#if LC_HAS_TCA9548A
  uint8_t b = uint8_t(1u << port);
#if !LC_PRODUCTION_DIAGNOSTICS
  taskENTER_CRITICAL();
  if (_probe.pending == port && _probe.omit(port, _channels[port].sample, HAL_GetTick())) b = 0u;
  taskEXIT_CRITICAL();
#endif
  return HAL_I2C_Master_Transmit(_hi2c, _tcaAddr << 1, &b, 1, kPressureI2cTimeoutMs);
#else
  (void)port;
  return HAL_OK;
#endif
}

void PressureSensor::setSafetyRawMax(uint8_t port, uint16_t rawMax) {
  if (port > 1) return;
  taskENTER_CRITICAL();
  _safetyRawMax[port] = rawMax;        // 0 disables for that port
  _overCtr[port] = 0;
  taskEXIT_CRITICAL();
}

void PressureSensor::enableSafety(bool enable) {
  taskENTER_CRITICAL();
  _safetyEnabled = enable;
  _overCtr[0] = _overCtr[1] = 0;
  taskEXIT_CRITICAL();
}

void PressureSensor::clearSafetyFault(uint8_t port) {
  if (port > 1) return;
  taskENTER_CRITICAL();
  _faultLatched[port] = false;
  _overCtr[port] = 0;
  taskEXIT_CRITICAL();
}

bool PressureSensor::beginDiagnosticFocus(uint8_t port) {
  if (port >= _numPorts) {
    return false;
  }
  taskENTER_CRITICAL();
  _diagnosticFocusPort = port;
  _diagnosticFocusEnabled = true;
  taskEXIT_CRITICAL();
  return true;
}

void PressureSensor::endDiagnosticFocus() {
  taskENTER_CRITICAL();
  _diagnosticFocusEnabled = false;
  _diagnosticFocusPort = 0;
  taskEXIT_CRITICAL();
}

bool PressureSensor::beginFreshnessProbe() {
  taskENTER_CRITICAL();
  const bool idle = _numPorts == 2u && !_probeActive && !_diagnosticFocusEnabled;
  if (idle) {
    _probe = {};
    _probeActive = true;
  }
  taskEXIT_CRITICAL();
  return idle;
}

void PressureSensor::endFreshnessProbe() {
  taskENTER_CRITICAL();
  _probe = {};
  _probeActive = false;
  _diagnosticFocusEnabled = false;
  _diagnosticFocusPort = 0u;
  taskEXIT_CRITICAL();
}

bool PressureSensor::armMissingRead(uint8_t port) {
  taskENTER_CRITICAL();
  const bool allowed = _probeActive && port < _numPorts && _probe.pending == PressureFreshnessProbe::None;
  if (allowed) {
    _probe = {};
    _probe.armedAt = HAL_GetTick();
    _probe.pending = port;
  }
  taskEXIT_CRITICAL();
  return allowed;
}

void PressureSensor::measureReadIntervals() {
  taskENTER_CRITICAL();
  _probe = {};
  _probe.measuring = _probeActive;
  for (unsigned port = 0; port < _numPorts; ++port) _probe.previous[port] = _channels[port].sample.tickMs;
  taskEXIT_CRITICAL();
}

PressureFreshnessProbe PressureSensor::probeSnapshot() const {
  taskENTER_CRITICAL();
  const auto result = _probe;
  taskEXIT_CRITICAL();
  return result;
}

extern "C" {

uint32_t PressureSensorWatchdog_BeginDiagnosticWindow(void)
{
  for (uint32_t attempt = 0u; attempt < 3u; ++attempt) {
    if (PressureSensorWatchdogTelemetry_BeginWindow(&g_pressureWatchdogTelemetry) != 0u) {
      return 1u;
    }
    vTaskDelay(pdMS_TO_TICKS(1u));
  }
  return 0u;
}

uint32_t PressureSensorWatchdog_GetSnapshot(PressureSensorWatchdogSnapshot* out)
{
  if (out == nullptr) return 0u;
  for (uint32_t attempt = 0u; attempt < 2u; ++attempt) {
    PressureSensorWatchdogTelemetry_GetSnapshot(&g_pressureWatchdogTelemetry, HAL_GetTick(), out);
    if (out->valid != 0u) {
#if (configUSE_TRACE_FACILITY == 1)
      if (g_pressureTaskHandle != nullptr) {
        TaskStatus_t taskStatus{};
        vTaskGetInfo(g_pressureTaskHandle, &taskStatus, pdTRUE, eInvalid);
        out->stackHighWaterWords = static_cast<uint32_t>(taskStatus.usStackHighWaterMark);
      }
#endif
      return 1u;
    }
    vTaskDelay(pdMS_TO_TICKS(1u));
  }
  return 0u;
}

void MX_PS_Init(I2C_HandleTypeDef* hi2c,
                uint8_t tcaAddress,
                uint8_t sensorAddress)
{
    // Construct the singleton and begin its FreeRTOS task
    static PressureSensor ps(hi2c, tcaAddress, sensorAddress, 5);
    ps.begin();
    ps.setSafetyRawMax(0, 8000);
#if LC_PRESSURE_PORTS > 1
    ps.setSafetyRawMax(1, 8000);
#endif
    ps.enableSafety(true);


}

void MX_PS_ClearSafetyFault(uint8_t port) {
  if (PressureSensor::instance()) PressureSensor::instance()->clearSafetyFault(port);
}

} // extern "C"

