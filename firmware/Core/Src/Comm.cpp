/*
 * Comm.cpp
 *
 *  Created on: Jun 17, 2025
 *      Author: conar
 */
#include "BoardConfig.h"
#include "Comm.h"
#include "stm32f4xx_hal.h"
#include "FreeRTOS.h"
#include "queue.h"
#include "task.h"
#include "LEDController.h"   // for BlinkCommand & MX_LED_GetQueue()
#include "PressureSensor.h"
#include "Printer.h"
#include "Orchestrator.h"
#include "PressureRegulator.h"
#include "Gantry.h"
#include "Gripper.h"
#include "Logger.h"
#include "CommCodec.h"
#include "CrashLog.h"
#include "ResetReportPolicy.h"
#include "WatchdogSupervisor.h"

#if (LC_HAS_IMAGING == 1)
#include "Flash.hpp"
#endif

namespace {
constexpr uint32_t kCommTxTimeoutMs = 25u;

inline void appendU8(uint8_t* payload, size_t& idx, uint8_t tag, uint8_t value) {
    payload[idx++] = tag;
    payload[idx++] = 1u;
    payload[idx++] = value;
}

inline void appendU16(uint8_t* payload, size_t& idx, uint8_t tag, uint16_t value) {
    payload[idx++] = tag;
    payload[idx++] = 2u;
    payload[idx++] = static_cast<uint8_t>(value);
    payload[idx++] = static_cast<uint8_t>(value >> 8);
}

inline void appendU32(uint8_t* payload, size_t& idx, uint8_t tag, uint32_t value) {
    payload[idx++] = tag;
    payload[idx++] = 4u;
    payload[idx++] = static_cast<uint8_t>(value & 0xFFu);
    payload[idx++] = static_cast<uint8_t>((value >> 8) & 0xFFu);
    payload[idx++] = static_cast<uint8_t>((value >> 16) & 0xFFu);
    payload[idx++] = static_cast<uint8_t>((value >> 24) & 0xFFu);
}

inline void appendBytes(uint8_t* payload, size_t& idx, uint8_t tag, const uint8_t* data, uint8_t len) {
    payload[idx++] = tag;
    payload[idx++] = len;
    for (uint8_t i = 0u; i < len; ++i) {
        payload[idx++] = data[i];
    }
}

inline bool tryAppendBytes(uint8_t* payload,
                           size_t capacity,
                           size_t& idx,
                           uint8_t tag,
                           const uint8_t* data,
                           uint8_t len) {
    const size_t required = static_cast<size_t>(len) + 2u;
    if (payload == nullptr || data == nullptr || idx > capacity || required > (capacity - idx)) {
        return false;
    }
    appendBytes(payload, idx, tag, data, len);
    return true;
}
}


//------------------------------------------------------------------------------
// static singleton pointer
Comm* Comm::_instance = nullptr;

Comm::Comm(UART_HandleTypeDef* huart)
  : _huart(huart), _rxByte(0)
{}

// CRC16-X25
uint16_t Comm::crc16(const uint8_t* data, uint16_t len) {
    return CommCodec::crc16(data, len);
}

void Comm::begin() {
    CrashLog_SetBootStage(CRASH_BOOT_STAGE_COMM_INIT);
    // Preserve allocation order. Neither status traffic nor a HELLO may
    // race creation of the task that services the watchdog.
    _statusPaused = true;
    _txMutex = xSemaphoreCreateMutex();
    if (!_txMutex ||
        xTaskCreate(statusTaskEntry, "Status", 512, this, tskIDLE_PRIORITY+1, nullptr) != pdPASS) {
        return;
    }
    Watchdog_StartTask();
    if (!Watchdog_TaskReady()) return;

    _instance = this;
    _statusPaused = false;
    // arm the HAL RX interrupt for 1 byte
    if (HAL_UART_Receive_IT(_huart, &_rxByte, 1) == HAL_OK) {
        CrashLog_SetBootStage(CRASH_BOOT_STAGE_COMM_RX_ARMED);
    } else {
        _needRxRearm = true;
    }

}

// C‐API entry: call once from main.c
extern "C" void MX_COMM_Init(UART_HandleTypeDef* huart) {
    static Comm comm(huart);
    comm.begin();
}

extern "C" void HAL_UART_ErrorCallback(UART_HandleTypeDef* huart) {
    auto c = Comm::instance();
    if (!c || huart != c->_huart) return;

    // Stop whatever the HAL thinks it's doing
    HAL_UART_AbortReceive_IT(huart);
    HAL_UART_AbortTransmit_IT(huart);

    // Clear common error flags (HAL/series specific; this works on F4 HAL)
    __HAL_UART_CLEAR_PEFLAG(huart);
    __HAL_UART_CLEAR_FEFLAG(huart);
    __HAL_UART_CLEAR_NEFLAG(huart);
    __HAL_UART_CLEAR_OREFLAG(huart);

    // Reset our parser
    c->resetReceiveState();

    // Try to re-arm RX; if busy, set a flag to retry from task context
    if (HAL_UART_Receive_IT(huart, &c->_rxByte, 1) != HAL_OK) {
        c->_needRxRearm = true;   // new volatile flag on Comm
    } else {
        CrashLog_SetBootStage(CRASH_BOOT_STAGE_COMM_RX_REARMED);
    }
}

// This is invoked by HAL when the UART Rx completes
extern "C" void HAL_UART_RxCpltCallback(UART_HandleTypeDef* huart) {
	auto c = Comm::instance();

  if (!c || huart != c->_huart) return;

  uint8_t b = c->_rxByte;

  if (HAL_UART_Receive_IT(huart, &c->_rxByte, 1) != HAL_OK) {
    c->_needRxRearm = true;
  } else {
    CrashLog_SetBootStage(CRASH_BOOT_STAGE_COMM_RX_REARMED);
  }

//  HAL_GPIO_TogglePin(GPIOA, GPIO_PIN_13);

  uint8_t payloadLen = 0;
  if (CommCodec::feedRxByte(c->_rxParser, b, payloadLen) == CommCodec::FeedResult::FrameReady) {
      c->handlePacket(c->_rxParser.rxBuf, payloadLen);
  }
}

void Comm::setStatusPaused(bool p) {
#if LC_PERFORMANCE_RECORDER
    taskENTER_CRITICAL();
    PressureProbe::statusPaused(p);
#endif
    _statusPaused = p;
#if LC_PERFORMANCE_RECORDER
    taskEXIT_CRITICAL();
#endif
}

void Comm::handlePacket(const uint8_t* buf, uint8_t len) {
  if (len < 2) return;
  static_assert(Orchestrator::CMD_RECOVER_REGULATORS == RegulatorMotion::Recover, "Recovery opcode");
  if (buf[0] == RegulatorMotion::Recover && !RegulatorMotion::recoveryFrame(buf, len)) return;

  if (buf[0] == DiagnosticControl::Ack) return;
  if (DiagnosticControl::request(buf[0])) {
#if LC_PERFORMANCE_RECORDER && !LC_PRESSURE_QUALIFICATION
    if (!DiagnosticControl::canonical(buf, len)) return;
#else
    return;
#endif
  }

  Orchestrator::Command oc{};
#if LC_PERFORMANCE_RECORDER
  oc.received = PressureProbe::now();
#endif
  const auto decoded = CommCodec::decodeCommand(buf, len);
  oc.cmd = static_cast<Orchestrator::CmdType>(decoded.cmd);
#if LC_PRODUCTION_DIAGNOSTICS
    if (oc.cmd == Orchestrator::CMD_HELLO || oc.cmd == Orchestrator::CMD_SELFTEST_START)
        oc.identityFrame = SelfTestCommandPolicy::identityFrame(buf, len);
#endif
  oc.seq8 = decoded.seq8;
  oc.p1 = decoded.p1;
  oc.p2 = decoded.p2;
  oc.p3 = decoded.p3;
  oc.p1Len = decoded.p1Len;
  oc.p2Len = decoded.p2Len;
  oc.p3Len = decoded.p3Len;
  oc.seq32 = decoded.seq32;
  oc.hasSeq32 = decoded.hasSeq32;
  oc.runId = decoded.runId;
  oc.hasRunId = decoded.hasRunId;
  oc.timeoutMs = decoded.timeoutMs;
  oc.hasTimeoutMs = decoded.hasTimeoutMs;
  oc.traceChannel = decoded.traceChannel;
  oc.tracePressureMilliPsi = decoded.tracePressureMilliPsi;
  oc.tracePulseUs = decoded.tracePulseUs;
  oc.tracePulseCount = decoded.tracePulseCount;
  oc.traceFrequencyHz = decoded.traceFrequencyHz;
  oc.traceChannelLen = decoded.traceChannelLen;
  oc.tracePressureMilliPsiLen = decoded.tracePressureMilliPsiLen;
  oc.tracePulseUsLen = decoded.tracePulseUsLen;
  oc.tracePulseCountLen = decoded.tracePulseCountLen;
  oc.traceFrequencyHzLen = decoded.traceFrequencyHzLen;

  if (auto orch = Orchestrator::instance()) {
    BaseType_t woken = pdFALSE;
    orch->enqueueFromISR(oc, &woken);
    portYIELD_FROM_ISR(woken);
  }
}

void Comm::resetReceiveState() {
    _rxParser.state = CommCodec::RxParser::WAIT_START;
    _rxParser.rxIdx = 0;
    _rxParser.rxLen = 0;
}

void Comm::sendCommandByte(uint8_t cmd, uint8_t seq) {
    if (xSemaphoreTake(_txMutex, pdMS_TO_TICKS(50)) != pdTRUE) {
        return; // last resort: skip; you could log here
    }
    uint8_t payload[2] = { cmd, seq };
    uint8_t frame[2 + sizeof(payload) + 2] = {0};
    const size_t frameLen = CommCodec::encodeFrame(payload, sizeof(payload), frame, sizeof(frame));
    if (frameLen > 0) {
        (void)sendRawFrame(_huart, frame, frameLen, kCommTxTimeoutMs);
    }
    xSemaphoreGive(_txMutex);
}

void Comm::sendAckWithSeq32(
    uint8_t ackCmd,
    uint8_t seq8,
    uint32_t seq32,
    bool includeSeq32,
    bool includeAckResult,
    uint8_t ackResult,
    bool includeExpectedSeq32,
    uint32_t expectedSeq32,
    bool includeCapabilities,
    uint32_t capabilities
) {
  if (xSemaphoreTake(_txMutex, pdMS_TO_TICKS(50)) != pdTRUE) {
      return;
  }
  uint8_t payload[24] = {0};
  const uint8_t payloadLen = CommCodec::buildAckPayload(
      ackCmd,
      seq8,
      seq32,
      includeSeq32,
      payload,
      sizeof(payload),
      includeAckResult,
      ackResult,
      includeExpectedSeq32,
      expectedSeq32,
      includeCapabilities,
      capabilities
  );
  if (payloadLen == 0) {
      xSemaphoreGive(_txMutex);
      return;
  }

  uint8_t frame[2 + sizeof(payload) + 2] = {0};
  const size_t frameLen = CommCodec::encodeFrame(payload, payloadLen, frame, sizeof(frame));
  if (frameLen > 0) {
      (void)sendRawFrame(_huart, frame, frameLen, kCommTxTimeoutMs);
  }
  xSemaphoreGive(_txMutex);
}

bool Comm::sendResetReport(uint8_t seq8, uint32_t seq32, const CrashLogSnapshot* snap, uint32_t recoveryBoot) {
  if (snap == nullptr) {
      return false;
  }

  uint8_t payload[255] = {0};
  constexpr size_t payloadCapacity = sizeof(payload);
  constexpr size_t resetBasePayloadBytes = 86u;
  constexpr size_t resetRegulatorTlvBytes = 2u + REG_TEL_RESET_CONTEXT_WIRE_SIZE;
  constexpr size_t resetFaultTlvBytes = 2u + CRASH_FAULT_CONTEXT_WIRE_SIZE;
  constexpr size_t resetXyMotionTlvBytes = 2u + XY_MOTION_FAULT_CONTEXT_WIRE_SIZE;
  static_assert(resetBasePayloadBytes + resetRegulatorTlvBytes + resetFaultTlvBytes <= 255u,
                "Reset report with CPU fault context must fit the one-byte protocol length");
  static_assert(resetBasePayloadBytes + resetRegulatorTlvBytes + resetXyMotionTlvBytes <= 255u,
                "Reset report with XY context must fit the one-byte protocol length");
  const ResetReportContextSelection contextSelection = ResetReport_SelectContexts(snap);
  size_t idx = 0;
  payload[idx++] = Orchestrator::CMD_RESET_REPORT;
  payload[idx++] = seq8;
  appendU32(payload, idx, TAG_RESET_SEQ32, seq32);
  appendU8(payload, idx, TAG_RESET_CAUSE, static_cast<uint8_t>(snap->resetCause));
  appendU32(payload, idx, TAG_RESET_FLAGS, snap->flags);
  appendU8(payload, idx, TAG_RESET_LAST_FAULT, static_cast<uint8_t>(snap->lastFault));
  appendU8(payload, idx, TAG_RESET_LAST_TASK, static_cast<uint8_t>(snap->lastTask));
  appendU32(payload, idx, TAG_RESET_BOOT_COUNT, snap->bootCount);
  appendU32(payload, idx, TAG_RESET_FAULT_COUNT, snap->faultCountTotal);
  appendU32(payload, idx, TAG_RESET_WATCHDOG_COUNT, snap->watchdogResetCount);
  appendU32(payload, idx, TAG_RESET_WATCHDOG_STICKY_CT, snap->watchdogStickyCount);
  appendU32(payload, idx, TAG_RESET_WATCHDOG_RAW_SR, snap->watchdogRawStatus);
  appendU32(payload, idx, TAG_RESET_UPTIME_MS, snap->uptimeMs);
  appendU8(payload, idx, TAG_RESET_BOOT_STAGE, static_cast<uint8_t>(snap->bootStage));
  appendU8(payload, idx, TAG_RESET_RECOVERY_BOOT, static_cast<uint8_t>(recoveryBoot != 0u ? 1u : 0u));
  appendU8(payload, idx, TAG_RESET_FAULT_STAGE, static_cast<uint8_t>(snap->faultStage));
  appendU8(payload, idx, TAG_RESET_WATCHDOG_LATE_TASK, static_cast<uint8_t>(snap->watchdogLateTask));
  appendU8(payload, idx, TAG_RESET_ACTIVE_COMMAND, snap->activeCommand);
  appendU32(payload, idx, TAG_RESET_RCC_FLAGS, snap->resetFlagsRaw);
  appendU32(payload, idx, TAG_RESET_TASK_NAME4, snap->faultTaskName4);
  uint8_t regulatorContext[REG_TEL_RESET_CONTEXT_WIRE_SIZE] = {0u};
  if (contextSelection.includeRegulatorContext &&
      RegulatorTelemetry_PackResetContext(&snap->regulatorContext,
                                          regulatorContext,
                                          sizeof(regulatorContext)) != 0u) {
    (void)tryAppendBytes(payload,
                         payloadCapacity,
                         idx,
                         TAG_RESET_REG_CONTEXT,
                         regulatorContext,
                         static_cast<uint8_t>(sizeof(regulatorContext)));
  }
  uint8_t faultContext[CRASH_FAULT_CONTEXT_WIRE_SIZE] = {0u};
  static_assert(CRASH_FAULT_CONTEXT_WIRE_SIZE <= 255u,
                "Fault context TLV length must fit in one byte");
  if (contextSelection.includeFaultContext &&
      CrashFaultContext_Pack(&snap->faultContext,
                             faultContext,
                             sizeof(faultContext)) != 0u) {
    (void)tryAppendBytes(payload,
                         payloadCapacity,
                         idx,
                         TAG_RESET_FAULT_CONTEXT,
                         faultContext,
                         static_cast<uint8_t>(sizeof(faultContext)));
  }
  uint8_t xyMotionContext[XY_MOTION_FAULT_CONTEXT_WIRE_SIZE] = {0u};
  static_assert(XY_MOTION_FAULT_CONTEXT_WIRE_SIZE <= 255u,
                "XY motion context TLV length must fit in one byte");
  if (contextSelection.includeXyMotionContext &&
      XyMotionFaultContext_Pack(&snap->xyMotionContext,
                                xyMotionContext,
                                sizeof(xyMotionContext)) != 0u) {
    (void)tryAppendBytes(payload,
                         payloadCapacity,
                         idx,
                         TAG_RESET_XY_MOTION_CONTEXT,
                         xyMotionContext,
                         static_cast<uint8_t>(sizeof(xyMotionContext)));
  }
  if (xSemaphoreTake(_txMutex, pdMS_TO_TICKS(50)) != pdTRUE) {
    return false;
  }
  uint8_t frame[2 + sizeof(payload) + 2] = {0};
  const size_t frameLen = CommCodec::encodeFrame(
      payload, static_cast<uint8_t>(idx), frame, sizeof(frame));
  const bool sent = frameLen > 0u && sendRawFrame(_huart, frame, frameLen, kCommTxTimeoutMs);
  xSemaphoreGive(_txMutex);
  return sent;
}


// ——— STATUS TASK ———

void Comm::statusTaskEntry(void* pv) {
    static_cast<Comm*>(pv)->statusTask();
    vTaskDelete(nullptr);
}

//  [ 0xAA | len | payload… | CRClo | CRChi ]
void Comm::sendFrame(UART_HandleTypeDef* huart,
                      const uint8_t* payload,
                      size_t        len)
{
    (void)sendFrameWithTimeout(huart, payload, len, kCommTxTimeoutMs);
}

bool Comm::sendFrameWithTimeout(UART_HandleTypeDef* huart,
                                const uint8_t* payload,
                                size_t len,
                                uint32_t timeoutMs)
{
    if (xSemaphoreTake(_txMutex, pdMS_TO_TICKS(50)) != pdTRUE) {
        return false;
    }
    if (len > 255) {
        xSemaphoreGive(_txMutex);
        return false;
    }

    uint8_t frame[2 + 255 + 2] = {0};
    const size_t frameLen = CommCodec::encodeFrame(payload, static_cast<uint8_t>(len), frame, sizeof(frame));
    bool sent = false;
    if (frameLen > 0) {
        sent = sendRawFrame(huart, frame, frameLen, timeoutMs);
    }
    xSemaphoreGive(_txMutex);
    return sent;
}

bool Comm::sendRawFrame(UART_HandleTypeDef* huart, const uint8_t* frame, size_t len, uint32_t timeout_ms) {
    if ((frame == nullptr) || (len == 0u) || (huart == nullptr)) {
        return false;
    }
    return HAL_UART_Transmit(huart, const_cast<uint8_t*>(frame), static_cast<uint16_t>(len), timeout_ms) == HAL_OK;
}

void uart_diag(UART_HandleTypeDef* huart)
{
    uint32_t pclk = (huart->Instance==USART1 || huart->Instance==USART6)
                    ? HAL_RCC_GetPCLK2Freq() : HAL_RCC_GetPCLK1Freq();
    uint32_t brr = huart->Instance->BRR;
    uint32_t cr1 = huart->Instance->CR1;
    uint32_t cr3 = huart->Instance->CR3;
    uint32_t over8 = (cr1 & USART_CR1_OVER8) ? 1u : 0u;

    // Rough actual baud estimate (good enough to catch “way off” cases)
    uint32_t mant = brr >> 4, frac = brr & 0xFu;
    uint32_t actual_baud = over8
        ? (pclk * 2u) / ((mant << 1) | frac)        // oversampling by 8
        : (pclk)      / (mant * 16u + frac);        // oversampling by 16
    if (auto L = Logger::instance()) {
        L->log("COMM diag: PCLK=%lu BRR=0x%04lx OVER8=%lu HWFC=%s actual=%lu baud\r\n",
                (unsigned long)pclk, (unsigned long)brr, (unsigned long)over8,
                (cr3 & (USART_CR3_RTSE|USART_CR3_CTSE)) ? "ON" : "OFF",
                (unsigned long)actual_baud);
    }
}

// Give your enum a real name:
enum Chunk : int {
  CHUNK_0,
  CHUNK_1,
  CHUNK_COUNT
};

// Make your variable that type:
static Chunk chunk = CHUNK_0;
static volatile uint32_t s_statusChunk0Count = 0;
static volatile uint32_t s_statusChunk1Count = 0;
static volatile uint32_t s_statusAlternationErrors = 0;
static volatile uint32_t s_statusLastTickMs = 0;
static volatile uint32_t s_statusPeriodSumMs = 0;
static volatile uint32_t s_statusPeriodSamples = 0;
static volatile uint32_t s_statusPeriodMaxMs = 0;
static volatile uint32_t s_statusPeriodMaxJitterMs = 0;
static volatile int s_statusLastChunk = -1;

Comm::StatusMetricsGuard::StatusMetricsGuard() {
    taskENTER_CRITICAL();
}

Comm::StatusMetricsGuard::~StatusMetricsGuard() {
    taskEXIT_CRITICAL();
}

bool Comm::resetStatusMetrics() {
    StatusMetricsGuard guard;
    s_statusChunk0Count = 0;
    s_statusChunk1Count = 0;
    s_statusAlternationErrors = 0;
    s_statusLastTickMs = 0;
    s_statusPeriodSumMs = 0;
    s_statusPeriodSamples = 0;
    s_statusPeriodMaxMs = 0;
    s_statusPeriodMaxJitterMs = 0;
    s_statusLastChunk = -1;
    return true;
}

Comm::StatusMetricsSnapshot Comm::getStatusMetricsSnapshot() {
    StatusMetricsSnapshot snapshot{};
    uint32_t periodSumMs = 0u;
    uint32_t periodSamples = 0u;
    {
        StatusMetricsGuard guard;
        snapshot.chunk0Count = s_statusChunk0Count;
        snapshot.chunk1Count = s_statusChunk1Count;
        snapshot.alternationErrors = s_statusAlternationErrors;
        periodSumMs = s_statusPeriodSumMs;
        periodSamples = s_statusPeriodSamples;
        snapshot.periodMaxMs = s_statusPeriodMaxMs;
        snapshot.periodMaxJitterMs = s_statusPeriodMaxJitterMs;
        snapshot.valid = true;
    }
    snapshot.periodAvgMs =
        (periodSamples == 0u) ? 0u : (periodSumMs / periodSamples);
    return snapshot;
}

uint32_t Comm::getStatusChunk0Count() {
    return getStatusMetricsSnapshot().chunk0Count;
}

uint32_t Comm::getStatusChunk1Count() {
    return getStatusMetricsSnapshot().chunk1Count;
}

uint32_t Comm::getStatusAlternationErrors() {
    return getStatusMetricsSnapshot().alternationErrors;
}

uint32_t Comm::getStatusPeriodAvgMs() {
    return getStatusMetricsSnapshot().periodAvgMs;
}

uint32_t Comm::getStatusPeriodMaxMs() {
    return getStatusMetricsSnapshot().periodMaxMs;
}

uint32_t Comm::getStatusPeriodMaxJitterMs() {
    return getStatusMetricsSnapshot().periodMaxJitterMs;
}

void Comm::recordStatusSend(uint8_t sentChunkValue) {
    const Chunk sentChunk = static_cast<Chunk>(sentChunkValue);
    const uint32_t now = HAL_GetTick();
    StatusMetricsGuard guard;
    if (sentChunk == CHUNK_0) {
        s_statusChunk0Count++;
    } else if (sentChunk == CHUNK_1) {
        s_statusChunk1Count++;
    }

    if (s_statusLastChunk >= 0 && s_statusLastChunk == static_cast<int>(sentChunk)) {
        s_statusAlternationErrors++;
    }
    s_statusLastChunk = static_cast<int>(sentChunk);

    if (s_statusLastTickMs != 0u) {
        const uint32_t period = now - s_statusLastTickMs;
        s_statusPeriodSumMs += period;
        s_statusPeriodSamples++;
        if (period > s_statusPeriodMaxMs) {
            s_statusPeriodMaxMs = period;
        }
        const uint32_t jitter = (period > 50u) ? (period - 50u) : (50u - period);
        if (jitter > s_statusPeriodMaxJitterMs) {
            s_statusPeriodMaxJitterMs = jitter;
        }
    }
    s_statusLastTickMs = now;
}

void Comm::statusTask() {
    Watchdog_EnableTask(CRASH_TASK_STATUS);
    for (;;) {
        Watchdog_CheckIn(CRASH_TASK_STATUS);
        vTaskDelay(pdMS_TO_TICKS(50));

        if (_needRxRearm) {
          if (HAL_UART_Receive_IT(_huart, &_rxByte, 1) == HAL_OK) {
            _needRxRearm = false;
            CrashLog_SetBootStage(CRASH_BOOT_STAGE_COMM_RX_REARMED);
          }
        }
        if (_statusPaused) continue;

        switch (chunk) {
        	case CHUNK_0: {
				// LED, pressure, flash
				uint8_t payload[208] = {};
				size_t idx = 0;

				uint16_t printP  = 0;
				uint16_t refuelP = 0;
				auto ps = PressureSensor::instance();
				if (ps) {
				  printP = (uint16_t)ps->getPrintPressure();
				#if (LC_PRESSURE_PORTS > 1)
				  refuelP = (uint16_t)ps->getRefuelPressure();
				#endif
				}
				uint16_t targetPrint = (uint16_t)PressureRegulator::regP().getTarget();
				uint16_t targetRefuel = 0;
				#if (LC_PRESSURE_PORTS > 1)
				  targetRefuel = (uint16_t)PressureRegulator::regR().getTarget();
				#endif
				auto printer = Printer::instance();
				uint32_t dropTot = printer->getTotalDispensed();
				uint32_t dropRem = printer->getRemaining();
				uint32_t printW = printer->getPrintPulse();
				uint32_t refuelW = 0;
				#if (LC_PRESSURE_PORTS > 1)
				refuelW = printer->getRefuelPulse();   // if legacy Printer keeps this, fine; otherwise gate it
				#endif
				uint32_t dispHz = printer->getDispenseHz();

				uint32_t xMax = (uint32_t)Stepper::stepperX()->maxSpeedHz();
				uint32_t yMax = (uint32_t)Stepper::stepperY()->maxSpeedHz();
				uint32_t zMax = (uint32_t)Stepper::stepperZ()->maxSpeedHz();

				uint32_t xAcc = (uint32_t)Stepper::stepperX()->accelStepsPerSec2();
				uint32_t yAcc = (uint32_t)Stepper::stepperY()->accelStepsPerSec2();
				uint32_t zAcc = (uint32_t)Stepper::stepperZ()->accelStepsPerSec2();

				uint8_t regulator[RegulatorMotion::WireBytes];
                DispenseReceipt receipt;
				taskENTER_CRITICAL();
				const bool includeRegulator = Orchestrator::instance()->packRegulatorStatus(regulator);
				UBaseType_t depth = Orchestrator::getCommandDepth();
				uint32_t currentCmd = Orchestrator::getCurrentCmdNum();
				uint32_t lastCmd = Orchestrator::getLastCmdNum();
				uint32_t lastAccepted = Orchestrator::getLastAcceptedCmdNum();
                const bool includeReceipt = includeRegulator && Orchestrator::instance()->snapshotDispense(receipt);
				uint32_t lastRetired = Orchestrator::getLastRetiredCmdNum();
				uint32_t pauseAfterSeq32 = Orchestrator::getPauseAfterSeq32();
				uint32_t pauseWatermarkReached = Orchestrator::getPauseWatermarkReached() ? 1u : 0u;
				uint32_t transportPaused = Orchestrator::isTransportPaused() ? 1u : 0u;
				taskEXIT_CRITICAL();
				uint16_t orchStackHwm = Orchestrator::getOrchStackHwmWords();
				uint8_t orchStackPhase = Orchestrator::getOrchStackPhase();
				uint32_t orchStackCmd = Orchestrator::getOrchStackCmdNum();

				// Command byte first
				payload[idx++] = CMD_STATUS;

				appendU16(payload, idx, TAG_PRINT_P,     printP);
				appendU16(payload, idx, TAG_REFUEL_P,    refuelP);

				appendU16(payload, idx, TAG_TAR_PRINT_P,  targetPrint);
				appendU16(payload, idx, TAG_TAR_REFUEL_P, targetRefuel);

				appendU32(payload, idx, TAG_DROP_TOTAL,  dropTot);
				appendU32(payload, idx, TAG_DROP_REMAIN, dropRem);

				appendU16(payload, idx, TAG_PRINT_PW,    printW);
				appendU16(payload, idx, TAG_REFUEL_PW,   refuelW);
				appendU16(payload, idx, TAG_DISP_FREQ,   dispHz);

				appendU32(payload, idx, TAG_X_MAX_HZ, xMax);
				appendU32(payload, idx, TAG_Y_MAX_HZ, yMax);
				appendU32(payload, idx, TAG_Z_MAX_HZ, zMax);

				appendU32(payload, idx, TAG_X_ACCEL,  xAcc);
				appendU32(payload, idx, TAG_Y_ACCEL,  yAcc);
				appendU32(payload, idx, TAG_Z_ACCEL,  zAcc);

				appendU32(payload, idx, TAG_CMD_DEPTH,   depth);
				appendU32(payload, idx, TAG_CURR_CMD,    currentCmd);
				appendU32(payload, idx, TAG_LAST_CMD,    lastCmd);
				appendU32(payload, idx, TAG_LAST_ACCEPTED, lastAccepted);
				appendU32(payload, idx, TAG_LAST_RETIRED, lastRetired);
				appendU32(payload, idx, TAG_PAUSE_AFTER_CMD, pauseAfterSeq32);
				appendU8(payload, idx, TAG_PAUSE_WATERMARK_REACHED, static_cast<uint8_t>(pauseWatermarkReached));
				appendU8(payload, idx, TAG_TRANSPORT_PAUSED, static_cast<uint8_t>(transportPaused));
				if (includeRegulator) appendBytes(payload, idx, TAG_REGULATOR_MOTION, regulator, sizeof(regulator));
				appendU16(payload, idx, TAG_ORCH_STACK_HWM, orchStackHwm);
				appendU8(payload, idx, TAG_ORCH_STACK_PHASE, orchStackPhase);
				appendU32(payload, idx, TAG_ORCH_STACK_CMD, orchStackCmd);
                if (includeReceipt) tryAppendBytes(payload, sizeof(payload), idx, TAG_DISPENSE_RESULT,
                    reinterpret_cast<const uint8_t*>(&receipt), sizeof(receipt));

#if LC_PERFORMANCE_RECORDER
          const auto tx = PressureProbe::attempt(0);
          const bool sent = sendFrameWithTimeout(_huart, payload, idx, kCommTxTimeoutMs);
          PressureProbe::result(0, tx, sent);
#else
					sendFrame(_huart, payload, idx);
#endif
					recordStatusSend(CHUNK_0);
					chunk = static_cast<Chunk>((chunk + 1) % CHUNK_COUNT);

					break;
			}
			case CHUNK_1: {
				uint8_t payload[208] = {};
				size_t idx = 0;

				auto pos = Gantry::instance()->getPosition();
				auto posP = Stepper::stepperP()->getPosition();
				int32_t posR = 0;
				#if (LC_PRESSURE_PORTS > 1)
				posR = Stepper::stepperR()->getPosition();
				#endif

				int32_t tarX = Stepper::stepperX()->getTargetPosition();
				int32_t tarY = Stepper::stepperY()->getTargetPosition();
				int32_t tarZ = Stepper::stepperZ()->getTargetPosition();

				bool activeP = PressureRegulator::regP().isActive();
				bool activeR = false;
				#if (LC_PRESSURE_PORTS > 1)
				activeR = PressureRegulator::regR().isActive();
				#endif

				uint32_t gripperPulseDuration = Gripper::instance().getPulseDurationMs();
				uint32_t gripperRefreshPeriod = Gripper::instance().getRefreshPeriodMs();



				uint32_t numFlashes = 0;
				uint32_t flashDuration = 0;
				uint32_t flashDelay = 0;
				uint16_t imagingDroplets = 0;
				uint32_t extCount = 0;
				#if (LC_HAS_IMAGING == 1)
				  if (auto f = Flash::instance()) {
				    numFlashes = f->getPulses();
				    flashDuration = f->getPulseDuration();
				  }
				  flashDelay = Orchestrator::getFlashDelay();
				  imagingDroplets = Orchestrator::getImagingDroplets();
				  extCount = Orchestrator::getExtCount();
				#endif

//				uint32_t numFlashes = Flash::instance()->getPulses();
//				uint32_t flashDuration = Flash::instance()->getPulseDuration();
//				uint32_t extCount = Orchestrator::getExtCount();

				uint8_t regulator[RegulatorMotion::WireBytes];
                DispenseReceipt receipt;
				taskENTER_CRITICAL();
				const bool includeRegulator = Orchestrator::instance()->packRegulatorStatus(regulator);
				uint32_t currentCmd = Orchestrator::getCurrentCmdNum();
				uint32_t lastCmd = Orchestrator::getLastCmdNum();
				uint32_t lastAccepted = Orchestrator::getLastAcceptedCmdNum();
                const bool includeReceipt = includeRegulator && Orchestrator::instance()->snapshotDispense(receipt);
				uint32_t lastRetired = Orchestrator::getLastRetiredCmdNum();
				uint32_t pauseAfterSeq32 = Orchestrator::getPauseAfterSeq32();
				uint32_t pauseWatermarkReached = Orchestrator::getPauseWatermarkReached() ? 1u : 0u;
				uint32_t transportPaused = Orchestrator::isTransportPaused() ? 1u : 0u;
				taskEXIT_CRITICAL();
				uint16_t orchStackHwm = Orchestrator::getOrchStackHwmWords();
				uint8_t orchStackPhase = Orchestrator::getOrchStackPhase();
				uint32_t orchStackCmd = Orchestrator::getOrchStackCmdNum();

				// Command byte first
				payload[idx++] = CMD_STATUS;

				appendU32(payload, idx, TAG_X_POS,       pos.x);
				appendU32(payload, idx, TAG_Y_POS,       pos.y);
				appendU32(payload, idx, TAG_Z_POS,       pos.z);
				appendU32(payload, idx, TAG_P_POS,       posP);
				appendU32(payload, idx, TAG_R_POS,       posR);

				appendU32(payload, idx, TAG_TAR_X_POS,   tarX);
				appendU32(payload, idx, TAG_TAR_Y_POS,   tarY);
				appendU32(payload, idx, TAG_TAR_Z_POS,   tarZ);

				appendU32(payload, idx, TAG_FLASH_NUM,	  numFlashes);
				appendU32(payload, idx, TAG_FLASH_WIDTH, flashDuration);
				appendU32(payload, idx, TAG_FLASH_DELAY, flashDelay);
				appendU16(payload, idx, TAG_FLASH_DROPS, imagingDroplets);
				appendU32(payload, idx, TAG_EXT_COUNT,   extCount);

				appendU16(payload, idx, TAG_ACTIVE_P,    activeP);
				appendU16(payload, idx, TAG_ACTIVE_R,    activeR);

				appendU32(payload, idx, TAG_GRIP_PULSE,   gripperPulseDuration);
				appendU32(payload, idx, TAG_GRIP_REFRESH,   gripperRefreshPeriod);

				appendU32(payload, idx, TAG_CURR_CMD,    currentCmd);
				appendU32(payload, idx, TAG_LAST_CMD,    lastCmd);
				appendU32(payload, idx, TAG_LAST_ACCEPTED, lastAccepted);
				appendU32(payload, idx, TAG_LAST_RETIRED, lastRetired);
				appendU32(payload, idx, TAG_PAUSE_AFTER_CMD, pauseAfterSeq32);
				appendU8(payload, idx, TAG_PAUSE_WATERMARK_REACHED, static_cast<uint8_t>(pauseWatermarkReached));
				appendU8(payload, idx, TAG_TRANSPORT_PAUSED, static_cast<uint8_t>(transportPaused));
				if (includeRegulator) appendBytes(payload, idx, TAG_REGULATOR_MOTION, regulator, sizeof(regulator));
				appendU16(payload, idx, TAG_ORCH_STACK_HWM, orchStackHwm);
				appendU8(payload, idx, TAG_ORCH_STACK_PHASE, orchStackPhase);
				appendU32(payload, idx, TAG_ORCH_STACK_CMD, orchStackCmd);
                if (includeReceipt) tryAppendBytes(payload, sizeof(payload), idx, TAG_DISPENSE_RESULT,
                    reinterpret_cast<const uint8_t*>(&receipt), sizeof(receipt));

#if LC_PERFORMANCE_RECORDER
          const auto tx = PressureProbe::attempt(1);
          const bool sent = sendFrameWithTimeout(_huart, payload, idx, kCommTxTimeoutMs);
          PressureProbe::result(1, tx, sent);
#else
			        sendFrame(_huart, payload, idx);
#endif
			        recordStatusSend(CHUNK_1);
					chunk = static_cast<Chunk>((chunk + 1) % CHUNK_COUNT);

				break;
			}
			default:{}
        }

    }
}
