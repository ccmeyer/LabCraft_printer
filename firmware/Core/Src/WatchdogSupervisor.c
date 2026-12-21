#include "WatchdogSupervisor.h"

#include "main.h"
#include "RegulatorTelemetry.h"
#include "PressureRegulatorTelemetry.h"
#include "PressureSensorWatchdogTelemetry.h"
#include "FreeRTOS.h"
#include "task.h"
#include "WatchdogParticipationPolicy.h"

static const uint32_t kWatchdogTimeoutMs = 4000u;
static const uint32_t kWatchdogServicePeriodMs = 100u;
static const uint32_t kHealthyBootGraceMs = 10000u;
static const uint32_t kLsiHz = 32000u;
static const uint32_t kPrescalerDiv = 64u;
static const uint32_t kPrescalerReg = 4u;
static const uint32_t kReloadValue = ((kWatchdogTimeoutMs * kLsiHz) / (kPrescalerDiv * 1000u)) - 1u;
static const uint32_t kWatchdogInitTimeoutMs = 20u;

static volatile uint32_t g_watchdogArmed = 0u;
static volatile uint32_t g_enabledMask = 0u;
static volatile uint32_t g_participationGeneration = 0u;
static volatile uint32_t g_lastSeen[CRASH_TASK_COUNT] = {0u};
static volatile CrashTaskId g_lateTask = CRASH_TASK_NONE;
static volatile uint32_t g_starved = 0u;
static volatile uint32_t g_healthyStartMs = 0u;
static enum { GRACE_IDLE, GRACE_RUNNING, GRACE_MARKED } g_bootGrace = GRACE_IDLE;
static volatile WatchdogArmResult g_armResult = WATCHDOG_ARM_RESULT_NOT_ATTEMPTED;
static volatile uint32_t g_lastRawSr = 0u;
static volatile uint32_t g_stickyStatusCount = 0u;
static TaskHandle_t g_watchdogTaskHandle = NULL;

static uint32_t Watchdog_TaskBit(CrashTaskId taskId)
{
  if (taskId <= CRASH_TASK_NONE || taskId >= CRASH_TASK_COUNT) return 0u;
  return (1u << (uint32_t)taskId);
}

static uint32_t Watchdog_DeadlineMs(CrashTaskId taskId)
{
  switch (taskId) {
    case CRASH_TASK_BOOT: return 1000u;
    // Temporary demo mitigation: allow orchestrator to survive gripper gate contention.
    case CRASH_TASK_ORCH: return 2000u;
    case CRASH_TASK_STATUS: return 500u;
    case CRASH_TASK_PRESSURE: return WATCHDOG_PRESSURE_TASK_DEADLINE_MS;
    case CRASH_TASK_PREG_P: return 1000u;
    case CRASH_TASK_PREG_R: return 1000u;
    default: return 0u;
  }
}

static void Watchdog_Refresh(void)
{
  IWDG->KR = 0xAAAAu;
}

static uint32_t Watchdog_ReadRccCsr(void)
{
  return RCC->CSR;
}

static uint32_t Watchdog_ReadIwdgSr(void)
{
  return IWDG->SR;
}

static uint32_t Watchdog_WaitMask(uint32_t (*read_reg)(void), uint32_t mask,
                                  uint32_t desired, uint32_t startMs)
{
  // Keep the HAL deadline, even across wrap. A poll costs more than one
  // CPU cycle, so this backstop also terminates if the tick stops advancing.
  uint32_t polls = (SystemCoreClock / 1000u) * kWatchdogInitTimeoutMs;
  while (polls-- != 0u) {
    if ((read_reg() & mask) == desired) {
      return 1u;
    }
    if ((HAL_GetTick() - startMs) >= kWatchdogInitTimeoutMs) {
      break;
    }
  }
  return 0u;
}

static WatchdogArmResult Watchdog_InitIwdg(void)
{
  const uint32_t busy = IWDG_SR_PVU | IWDG_SR_RVU;
  RCC->CSR |= RCC_CSR_LSION;
  if (!Watchdog_WaitMask(Watchdog_ReadRccCsr, RCC_CSR_LSIRDY, RCC_CSR_LSIRDY, HAL_GetTick())) {
    return WATCHDOG_ARM_RESULT_TIMEOUT_LSI;
  }

  // RM0390 section 20 and STM32F4 HAL_IWDG_Init. LSIRDY alone does not
  // establish that an unstarted IWDG can complete PR/RLR transfers.
  const uint32_t startMs = HAL_GetTick();
  IWDG->KR = 0xCCCCu;
  if (Watchdog_WaitMask(Watchdog_ReadIwdgSr, busy, 0u, startMs)) {
    IWDG->KR = 0x5555u;
    IWDG->PR = kPrescalerReg;
    IWDG->RLR = kReloadValue;
    if (Watchdog_WaitMask(Watchdog_ReadIwdgSr, busy, 0u, startMs)) {
      const uint32_t prescaler = IWDG->PR & IWDG_PR_PR;
      const uint32_t reload = IWDG->RLR & IWDG_RLR_RL;
      g_lastRawSr = IWDG->SR;
      if ((g_lastRawSr & busy) == 0u && prescaler == kPrescalerReg && reload == kReloadValue) {
        Watchdog_Refresh();
        return WATCHDOG_ARM_RESULT_ARMED;
      }
    }
  }

  g_lastRawSr = IWDG->SR;
  if ((g_lastRawSr & busy) != 0u) {
    ++g_stickyStatusCount;
  }
  return WATCHDOG_ARM_RESULT_TIMEOUT_STATUS;
}

// Task-context readers only. Copy [first, end) around one reference tick.
// The enabled bit publishes a valid timestamp, including zero. Recheck the
// timestamps as well as enrollment because check-ins do not bump generation.
// A concurrent update retries the read without masking interrupts or
// extending a deadline. A single-task caller needs only one timestamp.
static uint32_t Watchdog_ReadTimes(uint32_t first, uint32_t end,
                                   uint32_t* lastSeen, uint32_t* nowMs)
{
  for (;;) {
    const uint32_t generation = g_participationGeneration;
    if ((generation & 1u) != 0u) continue;
    __DMB();
    const uint32_t mask = g_enabledMask;
    for (uint32_t id = first; id < end; ++id) {
      if ((mask & (1u << id)) != 0u) {
        lastSeen[id - first] = g_lastSeen[id];
      }
    }
    *nowMs = HAL_GetTick();
    __DMB();
    uint32_t id;
    for (id = first; id < end; ++id) {
      if ((mask & (1u << id)) != 0u && lastSeen[id - first] != g_lastSeen[id]) break;
    }
    __DMB();
    if (id == end && generation == g_participationGeneration) return mask;
  }
}

typedef struct {
  uint32_t nowMs, enabledMask;
  uint32_t required, live;
  CrashTaskId late;
  uint32_t pAgeMs, rAgeMs, pressureAgeMs;
} WatchdogEvaluation;

static uint32_t Watchdog_Evaluate(WatchdogEvaluation* sample)
{
  uint32_t lastSeen[CRASH_TASK_COUNT];
  sample->enabledMask = Watchdog_ReadTimes(0u, CRASH_TASK_COUNT, lastSeen, &sample->nowMs);
  sample->required = 0u;
  sample->live = 0u;
  sample->late = CRASH_TASK_NONE;
  sample->pAgeMs = sample->rAgeMs = REG_TEL_AGE_UNKNOWN;
  sample->pressureAgeMs = PRESSURE_SENSOR_WDG_AGE_UNKNOWN;

  for (uint32_t id = (uint32_t)CRASH_TASK_BOOT; id < (uint32_t)CRASH_TASK_COUNT; ++id) {
    const uint32_t bit = Watchdog_TaskBit((CrashTaskId)id);
    if ((sample->enabledMask & bit) == 0u) continue;
    sample->required++;
    const uint32_t age = sample->nowMs - lastSeen[id];
    if (id == CRASH_TASK_PREG_P) sample->pAgeMs = age;
    if (id == CRASH_TASK_PREG_R) sample->rAgeMs = age;
    if (id == CRASH_TASK_PRESSURE) sample->pressureAgeMs = age;
    if (age <= Watchdog_DeadlineMs((CrashTaskId)id)) {
      sample->live++;
    } else if (sample->late == CRASH_TASK_NONE) {
      sample->late = (CrashTaskId)id;
    }
  }
  return sample->required == sample->live;
}

static void Watchdog_Task(void* argument)
{
  (void)argument;
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(kWatchdogServicePeriodMs));

#if (LC_WATCHDOG_ENABLE == 0)
    continue;
#endif

    if (g_watchdogArmed == 0u) {
      continue;
    }

    if (g_starved != 0u) {
      continue;
    }

    WatchdogEvaluation sample;
    if (Watchdog_Evaluate(&sample)) {
      Watchdog_Refresh();
      if (sample.required > 0u) {
        if (g_bootGrace == GRACE_IDLE) {
          g_healthyStartMs = sample.nowMs;
          g_bootGrace = GRACE_RUNNING;
        } else if (g_bootGrace == GRACE_RUNNING && sample.nowMs - g_healthyStartMs >= kHealthyBootGraceMs) {
          CrashLog_MarkBootHealthy();
          g_bootGrace = GRACE_MARKED;
        }
      }
      continue;
    }

    const CrashTaskId late = sample.late;
    g_lateTask = late;
    g_starved = 1u;
    RegulatorTelemetryResetContext regulatorContext;
    PressureRegulator_CaptureTelemetryContext(
        &regulatorContext,
        (sample.enabledMask & Watchdog_TaskBit(CRASH_TASK_PREG_P)) != 0u,
        sample.pAgeMs,
        (sample.enabledMask & Watchdog_TaskBit(CRASH_TASK_PREG_R)) != 0u,
        sample.rAgeMs,
        sample.nowMs);
    CrashLog_CaptureRegulatorContext(&regulatorContext);
    if (late == CRASH_TASK_PRESSURE) {
      PressureSensorWatchdogSnapshot livePressure;
      PressureSensorWatchdogResetContext pressureContext = {0};
      if (PressureSensorWatchdog_GetSnapshot(&livePressure) != 0u) {
        pressureContext.valid = livePressure.valid;
        pressureContext.phase = livePressure.phase;
        pressureContext.saturated = livePressure.saturated;
        pressureContext.watchdogAgeMs = sample.pressureAgeMs;
        pressureContext.phaseAgeMs = livePressure.phaseAgeMs;
        pressureContext.lastLoopAgeMs = livePressure.lastLoopAgeMs;
        pressureContext.maxCheckInGapMs = livePressure.maxCheckInGapMs;
        pressureContext.selectFailureCount = livePressure.selectFailureCount;
        pressureContext.readFailureCount = livePressure.readFailureCount;
        pressureContext.recoveryCount = livePressure.recoveryCount;
        pressureContext.loopCount = livePressure.loopCount;
        pressureContext.stackHighWaterWords = livePressure.stackHighWaterWords;
        pressureContext.snapshotTickMs = livePressure.snapshotTickMs;
        pressureContext.lastReadHalStatus = livePressure.lastReadHalStatus;
        pressureContext.lastFailedReadDurationMs = livePressure.lastFailedReadDurationMs;
        pressureContext.readRecoveryDurationMs = livePressure.readRecoveryDurationMs;
        pressureContext.lastReadHalError = livePressure.lastReadHalError;
        CrashLog_CapturePressureSensorContext(&pressureContext);
      } else {
        CrashLog_CapturePressureSensorContext(NULL);
      }
    }
    CrashLog_RecordWatchdogFault(late);
  }
}

void Watchdog_EarlyInit(void)
{
  g_enabledMask = 0u;
  g_participationGeneration = 0u;
  g_lateTask = CRASH_TASK_NONE;
  g_starved = 0u;
  g_healthyStartMs = 0u;
  g_bootGrace = GRACE_IDLE;
  g_armResult = WATCHDOG_ARM_RESULT_NOT_ATTEMPTED;
  g_lastRawSr = 0u;
  g_stickyStatusCount = 0u;
  for (uint32_t i = 0u; i < (uint32_t)CRASH_TASK_COUNT; ++i) {
    g_lastSeen[i] = 0u;
  }
  g_watchdogArmed = 0u;
}

uint32_t Watchdog_TaskReady(void)
{
#if (LC_WATCHDOG_ENABLE == 0)
  return 1u;
#else
  return g_watchdogTaskHandle != NULL;
#endif
}

void Watchdog_StartTask(void)
{
#if (LC_WATCHDOG_TASK_ENABLE == 0)
  return;
#endif
  if (g_watchdogTaskHandle != NULL) {
    return;
  }
  // FreeRTOS may run the new task before xTaskCreate returns. Publish the
  // handle only after both allocation results are known.
  TaskHandle_t created = NULL;
  if (xTaskCreate(Watchdog_Task, "Wdog", 384, NULL, tskIDLE_PRIORITY + 2, &created) != pdPASS ||
      created == NULL) {
#if (LC_WATCHDOG_ENABLE != 0)
    CrashLog_RecordWatchdogInitFailure(0u);
#endif
    return;
  }
  g_watchdogTaskHandle = created;
#if (LC_WATCHDOG_ENABLE != 0) && (LC_WATCHDOG_ARM_ENABLE != 0) && (LC_WATCHDOG_ARM_MODE == WATCHDOG_ARM_IMMEDIATE)
  Watchdog_Arm();
#endif
}

void Watchdog_Arm(void)
{
#if (LC_WATCHDOG_ENABLE == 0) || (LC_WATCHDOG_TASK_ENABLE == 0) || (LC_WATCHDOG_ARM_ENABLE == 0)
  return;
#endif
  if (!Watchdog_TaskReady() || g_watchdogArmed != 0u) {
    return;
  }
  g_armResult = Watchdog_InitIwdg();
  if (g_armResult != WATCHDOG_ARM_RESULT_ARMED) {
    // The counter may already be running. Never acknowledge a usable
    // session or let the service task feed an unverified configuration.
    __disable_irq();
    CrashLog_RecordWatchdogInitFailure(g_lastRawSr);
    NVIC_SystemReset();
    return;
  }
  const uint32_t nowMs = HAL_GetTick();
  for (uint32_t id = (uint32_t)CRASH_TASK_BOOT; id < (uint32_t)CRASH_TASK_COUNT; ++id) {
    if ((g_enabledMask & Watchdog_TaskBit((CrashTaskId)id)) != 0u) {
      g_lastSeen[id] = nowMs;
    }
  }
  g_starved = 0u;
  g_lateTask = CRASH_TASK_NONE;
  g_healthyStartMs = 0u;
  g_bootGrace = GRACE_IDLE;
  g_watchdogArmed = 1u;
}

void Watchdog_EnableTask(CrashTaskId taskId)
{
#if (LC_WATCHDOG_CHECKINS_ENABLE == 0)
  (void)taskId;
  return;
#endif
  const uint32_t bit = Watchdog_TaskBit(taskId);
  if (bit == 0u) return;
  const uint32_t nowMs = HAL_GetTick();
  taskENTER_CRITICAL();
  ++g_participationGeneration;
  __DMB();
  g_lastSeen[(uint32_t)taskId] = nowMs;
  g_enabledMask = WatchdogParticipation_Enable(g_enabledMask, bit);
  __DMB();
  ++g_participationGeneration;
  taskEXIT_CRITICAL();
}

void Watchdog_DisableTask(CrashTaskId taskId)
{
#if (LC_WATCHDOG_CHECKINS_ENABLE == 0)
  (void)taskId;
  return;
#endif
  const uint32_t bit = Watchdog_TaskBit(taskId);
  if (bit == 0u) return;
  taskENTER_CRITICAL();
  ++g_participationGeneration;
  __DMB();
  g_enabledMask = WatchdogParticipation_Disable(g_enabledMask, bit);
  g_lastSeen[(uint32_t)taskId] = 0u;
  // A latched starvation belongs to this boot, even if the task leaves.
  __DMB();
  ++g_participationGeneration;
  taskEXIT_CRITICAL();
}

void Watchdog_CheckIn(CrashTaskId taskId)
{
#if (LC_WATCHDOG_CHECKINS_ENABLE == 0)
  (void)taskId;
  return;
#endif
  const uint32_t bit = Watchdog_TaskBit(taskId);
  if (bit == 0u) return;
  g_lastSeen[(uint32_t)taskId] = HAL_GetTick();
}

uint32_t Watchdog_IsArmed(void)
{
#if (LC_WATCHDOG_ENABLE == 0)
  return 0u;
#endif
  return g_watchdogArmed;
}

uint32_t Watchdog_IsEnabled(void)
{
#if (LC_WATCHDOG_ENABLE == 0) || (LC_WATCHDOG_SELFTEST_ENABLE == 0)
  return 0u;
#endif
  return Watchdog_IsArmed();
}

WatchdogArmResult Watchdog_GetArmResult(void)
{
#if (LC_WATCHDOG_ENABLE == 0) || (LC_WATCHDOG_SELFTEST_ENABLE == 0)
  return WATCHDOG_ARM_RESULT_NOT_ATTEMPTED;
#endif
  return g_armResult;
}

const char* Watchdog_ArmResultName(WatchdogArmResult result)
{
  switch (result) {
    case WATCHDOG_ARM_RESULT_NOT_ATTEMPTED: return "not_attempted";
    case WATCHDOG_ARM_RESULT_ARMED: return "armed";
    case WATCHDOG_ARM_RESULT_SKIPPED_STICKY_STATUS: return "sticky_status_skip";
    case WATCHDOG_ARM_RESULT_RECOVERY_RESET_REQUIRED: return "recovery_reset";
    case WATCHDOG_ARM_RESULT_TIMEOUT_LSI: return "timeout_lsi";
    case WATCHDOG_ARM_RESULT_TIMEOUT_STATUS: return "timeout_status";
    default: return "unknown";
  }
}

uint32_t Watchdog_GetRawStatus(void)
{
#if (LC_WATCHDOG_ENABLE == 0) || (LC_WATCHDOG_SELFTEST_ENABLE == 0)
  return 0u;
#endif
  return g_lastRawSr;
}

uint32_t Watchdog_GetInitTimeoutMs(void)
{
  return kWatchdogInitTimeoutMs;
}

uint32_t Watchdog_GetStickyStatusCount(void)
{
#if (LC_WATCHDOG_ENABLE == 0) || (LC_WATCHDOG_SELFTEST_ENABLE == 0)
  return 0u;
#endif
  return g_stickyStatusCount;
}

uint32_t Watchdog_GetTimeoutMs(void)
{
  return kWatchdogTimeoutMs;
}

void Watchdog_GetHealth(uint32_t* required, uint32_t* live, CrashTaskId* late)
{
  WatchdogEvaluation sample = {0};
#if (LC_WATCHDOG_SELFTEST_ENABLE != 0)
  if (g_watchdogArmed != 0u) {
    (void)Watchdog_Evaluate(&sample);
    if (g_starved != 0u) sample.late = g_lateTask;
  }
#endif
  if (required) *required = sample.required;
  if (live) *live = sample.live;
  if (late) *late = sample.late;
}

uint32_t Watchdog_GetRequiredTaskCount(void)
{
  uint32_t req = 0u;
  Watchdog_GetHealth(&req, NULL, NULL);
  return req;
}

uint32_t Watchdog_GetLiveTaskCount(void)
{
  uint32_t live = 0u;
  Watchdog_GetHealth(NULL, &live, NULL);
  return live;
}

CrashTaskId Watchdog_GetLateTask(void)
{
  CrashTaskId late = CRASH_TASK_NONE;
  Watchdog_GetHealth(NULL, NULL, &late);
  return late;
}

uint32_t Watchdog_IsTaskEnabled(CrashTaskId taskId)
{
#if (LC_WATCHDOG_CHECKINS_ENABLE == 0)
  (void)taskId;
  return 0u;
#endif
  const uint32_t bit = Watchdog_TaskBit(taskId);
  if (bit == 0u) return 0u;
  return ((g_enabledMask & bit) != 0u) ? 1u : 0u;
}

uint32_t Watchdog_GetTaskLastSeenAgeMs(CrashTaskId taskId, uint32_t* ageMs)
{
#if (LC_WATCHDOG_CHECKINS_ENABLE == 0)
  (void)taskId;
  if (ageMs != NULL) {
    *ageMs = REG_TEL_AGE_UNKNOWN;
  }
  return 0u;
#endif
  if (ageMs == NULL) {
    return 0u;
  }
  *ageMs = REG_TEL_AGE_UNKNOWN;
  const uint32_t bit = Watchdog_TaskBit(taskId);
  if (bit == 0u) return 0u;
  uint32_t lastSeen, nowMs;
  const uint32_t id = (uint32_t)taskId;
  if ((Watchdog_ReadTimes(id, id + 1u, &lastSeen, &nowMs) & bit) == 0u) return 0u;
  *ageMs = nowMs - lastSeen;
  return 1u;
}
