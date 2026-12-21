/*
 * Printer.h
 *
 *  Created on: Jun 20, 2025
 *      Author: conar
 */

// Printer.h
#ifndef INC_PRINTER_H_
#define INC_PRINTER_H_

#include "BoardConfig.h"
#include "stm32f4xx_hal.h"
#include <cstdint>
#include "FreeRTOS.h"
#include "queue.h"
#include "task.h"
#include "PrinterCompletionBits.h"
#include "PrinterControlPolicy.h"
#include "DispenseReceipt.h"
#include "PressureCadence.h"

// in Printer.h, above class Printer:
enum class PulseMode : uint8_t {
  BOTH        = 0,
  PRINT_ONLY  = 1,
  REFUEL_ONLY = 2
};

class Printer {
public:
  /// Dispense command: number of droplets and frequency (Hz)
  struct DispenseCommand {
    uint16_t count;
    uint16_t rateHz;
    PulseMode   mode;
    bool tracked;
    uint32_t completionBit;
    bool flashOnLast = false;
    uint32_t flashCycleId = 0;
    TickType_t gateWaitTimeoutTicks = portMAX_DELAY;
    uint32_t controlGeneration = 0u;
  };

  /// Get the singleton
  static Printer* instance();

  /// Construct
  Printer();

  /**
   * Initialize the two valves with their timers:
   *   - refuelTimer → refuelPort/refuelPin (TIM4_CH1)
   *   - printTimer  → printPort/printPin   (TIM9_CH1)
   * Users must have MX_TIM4_Init() and MX_TIM9_Init() generated so 1 tick = 1µs.
   * Also set default pulse widths in microseconds.
   */
  void begin(
    TIM_HandleTypeDef* refuelTimer,
	uint32_t		   refuelChannel,
    GPIO_TypeDef*      refuelPort, uint16_t refuelPin,
    TIM_HandleTypeDef* printTimer,
	uint32_t		   printChannel,
    GPIO_TypeDef*      printPort,  uint16_t printPin,
    uint32_t           printPulseUs,
    uint32_t           refuelPulseUs
  );

  /// Enqueue a dispense operation (blocking until queued)
  void enqueue(
    uint16_t count,
    uint16_t rateHz,
    PulseMode mode,
    uint32_t completionBit = PRINTER_COMPLETION_HOST_DONE_BIT,
    bool flashOnLast = false,
    uint32_t flashCycleId = 0,
    TickType_t gateWaitTimeoutTicks = portMAX_DELAY
  );

  /// Enqueue with explicit timeout (used by self-test to avoid deadlock).
  bool enqueueWithTimeout(
    uint16_t count,
    uint16_t rateHz,
    PulseMode mode,
    TickType_t timeoutTicks,
    uint32_t completionBit = PRINTER_COMPLETION_HOST_DONE_BIT,
    bool flashOnLast = false,
    uint32_t flashCycleId = 0,
    TickType_t gateWaitTimeoutTicks = portMAX_DELAY
  );

  bool enqueueTracked(uint16_t count, uint16_t rateHz, uint32_t session, uint32_t sequence);
  // Call only inside the same critical section as the command counters.
  const DispenseReceipt& receipt() const { return _receipt; }

  /// Diagnostic-only guard to bound pressure-ready waits inside taskLoop().
  void setDiagnosticReadyTimeout(bool enabled, uint32_t timeoutMs);
  bool beginCadenceTrace();
  const PressureCadence& endCadenceTrace();

  /// Pause the dispensing task (won't start any new pulses)
  void pauseDispense();

  /// Resume dispensing, picking up where we left off
  void resumeDispense();

  // Vacuum transitions publish permission under the command lock, then
  // notify the task outside it. Neither step starts a new dispense.
  void permitDispenseLocked() { PrinterControlPolicy::requestResume(_control); }
  void notifyDispenseTask();

  /// Stop & clear the current command entirely
  void cancelDispense();

  /// Wait for the active command to release resources and signal completion.
  bool waitUntilIdle(TickType_t timeoutTicks) const;

  /// True once a pause request has reached a complete droplet boundary.
  bool hasReachedPauseBoundary() const;
  bool timerFaulted() const { return _timerFailed; }
  bool clearTimerFaultIfIdle();
  PrinterDispenseResult hostResult() const { return _hostResult; }

  /// True if currently dispensing
  bool isBusy() const;
  bool idleForSensorDiagnostic() const {
    return _queue && !isBusy() && !_commandActive && !_diagnosticLongPulseActive &&
           !_preparingValve && valveTimersIdle() && uxQueueMessagesWaiting(_queue) == 0;
  }

  /// Get total droplets ever dispensed
  uint32_t getTotalDispensed() const;

  /// Get droplets remaining in current job
  uint32_t getRemaining() const;

  PrinterDispenseResult getLastDispenseResult() const { return _lastDispenseResult; }
  uint32_t getLastDispenseResultCycleId() const { return _lastDispenseResultCycleId; }

  void setPrintPulse(uint32_t us) { _printPulseUs = us; }		// Timer is set so 1 tick = 1 usec
  void setRefuelPulse(uint32_t us) { _refuelPulseUs = us; }		// Timer is set so 1 tick = 1 usec
  void setDispenseHz(uint32_t Hz) { _dispenseHz = Hz; }


  uint32_t getPrintPulse() const { return _printPulseUs; }
  uint32_t getRefuelPulse() const { return _refuelPulseUs; }
  uint32_t getDispenseHz() const { return _dispenseHz; }


  /// low-level pulse
//  void pulsePrint(uint32_t width_us);
//  void pulseRefuel(uint32_t width_us);
  bool pulsePrint(bool requireReady = false, PressureCadencePulse* row = nullptr);
  bool pulseRefuel(bool requireReady = false, PressureCadencePulse* row = nullptr);

  /// Diagnostic-only: start a longer one-pulse valve burst using scaled timer ticks.
  bool beginDiagnosticLongPulse(PulseMode mode, uint32_t pulseMs, uint32_t tickUs = 100u);
  void endDiagnosticLongPulse();

  void onCompareMatch(TIM_HandleTypeDef* htim);

private:
  bool startPressurePulses(bool print, bool refuel, bool requireReady, PressureCadencePulse* row = nullptr);
  bool valveTimersIdle() const;
  bool pulseNormal(bool print, bool requireReady, PressureCadencePulse* row);
  DispenseReceipt _progress{};
  DispenseReceipt _receipt{};
  bool _trackedQueued = false;
  bool _trackedActive = false;
  PairedPulseClock _pairedClock{};
  volatile bool _preparingValve = false;
  volatile bool _timerFailed = false;
  volatile PrinterDispenseResult _hostResult = PrinterDispenseResult::Idle;
  uint32_t _activeGeneration = 0;
  bool _pauseBeforePulse = false;
  PressureCadence _cadence{};
  // hardware
  TIM_HandleTypeDef* _htimRefuel = nullptr;
  uint32_t           _refuelChannel = 0;
  GPIO_TypeDef*      _refuelPort = nullptr;
  uint16_t           _refuelPin  = 0;

  TIM_HandleTypeDef* _htimPrint = nullptr;
  uint32_t           _printChannel = 0;
  GPIO_TypeDef*      _printPort = nullptr;
  uint16_t           _printPin  = 0;

  // default pulse widths
  uint32_t _printPulseUs = 0;
  uint32_t _refuelPulseUs = 0;

  uint32_t _dispenseHz = 20;

  // queue + task
  QueueHandle_t _queue = nullptr;
  TaskHandle_t  _taskHandle = nullptr;
  PrinterControlState _control{};

  // stats
  volatile uint32_t _totalDispensed = 0;
  volatile int32_t _remaining = 0;
  volatile bool _commandActive = false;
  bool _diagReadyTimeoutEnabled = false;
  TickType_t _diagReadyTimeoutTicks = 0;
  bool _diagnosticLongPulseActive = false;
  bool _diagnosticPulsePrint = false;
  bool _diagnosticPulseRefuel = false;
  uint32_t _normalPrintPrescaler = 0;
  uint32_t _normalRefuelPrescaler = 0;
  volatile PrinterDispenseResult _lastDispenseResult = PrinterDispenseResult::Idle;
  volatile uint32_t _lastDispenseResultCycleId = 0;

  // dispense loop
  void taskLoop();
  static void taskEntry(void* pv);
  void recordDispenseResult(PrinterDispenseResult result, const DispenseCommand& cmd);

  bool configureTimerPrint();
  bool configureTimerRefuel();

  /// compare-match handler (from HAL IRQ)
  friend void HAL_TIM_OC_DelayElapsedCallback(TIM_HandleTypeDef *htim);
};

// C API
extern "C" {
	void MX_PRINTER_Init(uint32_t printPulseUs, uint32_t refuelPulseUs);
	void MX_PRINTER_Enqueue(uint16_t count, uint16_t rateHz);
	void MX_PRINTER_Enqueue_Print(uint16_t count, uint16_t rateHz);
	void MX_PRINTER_Enqueue_Refuel(uint16_t count, uint16_t rateHz);
	uint32_t MX_PRINTER_GetTotal(void);
	uint32_t MX_PRINTER_GetRemaining(void);
	void MX_PRINTER_COMPARE_MATCH(TIM_HandleTypeDef* htim);
}

#endif // INC_PRINTER_H_
