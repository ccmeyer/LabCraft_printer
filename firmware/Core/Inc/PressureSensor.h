/*
 * PressureSensor.h
 *
 *  Created on: Jun 17, 2025
 *      Author: conar
 */

#ifndef INC_PRESSURESENSOR_H_
#define INC_PRESSURESENSOR_H_

#include "stm32f4xx_hal.h"
#include "FreeRTOS.h"
#include "task.h"
#include "BoardConfig.h"
#include "PressureChannel.h"
#include "PressureFreshnessProbe.h"

#include "cmsis_os.h"

class PressureSensor {
public:
    using RejectReason = PressureRegulatorMath::PressureRejectReason;
    using ValidationConfig = PressureRegulatorMath::ValidationConfig;
    using ControlSample = PressureControlSample;

    /// Singleton accessor
    static PressureSensor* instance();

    /// ctor: pass in your I2C handle, the TCA mux address, and the sensor 7-bit address
    PressureSensor(I2C_HandleTypeDef* hi2c,
                   uint8_t tcaAddr,
                   uint8_t sensorAddr,
                   TickType_t readIntervalMs = 50);

    /// Must be called once (after MX_I2C1_Init, before osKernelStart)
    void begin();

    /// Start/stop your periodic readings
    void start();
    void stop();

    uint16_t getPrintPressure()  const { return (uint16_t)_channels[0].sample.avg; }

    // map refuel->print on legacy so older code doesn’t crash
    uint16_t getRefuelPressure() const {
      return (uint16_t)_channels[(_numPorts > 1) ? 1 : 0].sample.avg;
    }

    int32_t getPressure(uint8_t port) const {
      if (port >= _numPorts) return _channels[_numPorts - 1].sample.avg; // or 0
      return _channels[port].sample.avg;
    }

    ControlSample getControlSample(uint8_t port) const {
      if (port >= _numPorts) return {};
      taskENTER_CRITICAL();
      const ControlSample sample = _channels[port].sample;
      taskEXIT_CRITICAL();
      return sample;
    }

    uint16_t getLatestRaw(uint8_t port) const {
      if (port >= _numPorts) port = _numPorts - 1;
      return _channels[port].sample.raw;
    }

    uint16_t getAverageRaw(uint8_t port) const {
      if (port >= _numPorts) port = _numPorts - 1;
      return static_cast<uint16_t>(_channels[port].sample.avg);
    }

    void setValidationConfig(uint8_t port, const ValidationConfig& cfg);
    ValidationConfig getValidationConfig(uint8_t port) const;

    uint8_t numPorts() const { return _numPorts; }

    bool beginDiagnosticFocus(uint8_t port);
    void endDiagnosticFocus();
    bool beginFreshnessProbe();
    void endFreshnessProbe();
    bool armMissingRead(uint8_t port);
    void measureReadIntervals();
    PressureFreshnessProbe probeSnapshot() const;

    static void I2C1_BusRecovery();

    void setSafetyRawMax(uint8_t port, uint16_t rawMax);
    void enableSafety(bool enable);
    void clearSafetyFault(uint8_t port);
    bool isSafetyFaultLatched(uint8_t port) const { return _faultLatched[port]; }

private:
    static PressureSensor* _instance;

    I2C_HandleTypeDef* _hi2c;
    uint8_t            _tcaAddr;
    uint8_t            _sensorAddr;

    GPIO_TypeDef*	   _SCLPort = GPIOB;
    uint16_t 		   _SCLPin = GPIO_PIN_8;
    GPIO_TypeDef*	   _SDAPort = GPIOB;
    uint16_t 		   _SDAPin = GPIO_PIN_9;

    static constexpr uint8_t MAX_PORTS = 2;
    uint8_t _numPorts = LC_PRESSURE_PORTS;

    PressureChannel _channels[MAX_PORTS]{};
    PressureFreshnessProbe _probe{};
    bool _probeActive = false;

    TickType_t _readInterval;
    TaskHandle_t _taskHandle = nullptr;

    static void taskEntry(void* pv);
    void taskLoop();

    /// pick one of the two downstream ports on your TCA9548A
    HAL_StatusTypeDef selectPort(uint8_t port);

    static constexpr uint8_t SAFETY_HITS = 3;   // consecutive samples over limit (~15 ms at 5 ms/sample)
    bool     _safetyEnabled = true;
    uint16_t _safetyRawMax[MAX_PORTS];      // 0 => disabled for that port
    uint8_t  _overCtr[MAX_PORTS];
    bool     _faultLatched[MAX_PORTS];
    ValidationConfig _validationCfg[MAX_PORTS];
    bool _diagnosticFocusEnabled = false;
    uint8_t _diagnosticFocusPort = 0;
};
#ifdef __cplusplus
extern "C" {
#endif

/// call once (after MX_I2C1_Init) to construct & start the FreeRTOS task
void MX_PS_Init(I2C_HandleTypeDef* hi2c,
                uint8_t tcaAddress,
                uint8_t sensorAddress);

/// (optional) if you want separate start/stop hooks
void MX_PS_Start(void);
void MX_PS_Stop(void);

#ifdef __cplusplus
}
#endif



#endif /* INC_PRESSURESENSOR_H_ */
