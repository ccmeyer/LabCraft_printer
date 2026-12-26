#include "PressureProbe.h"
#if LC_PERFORMANCE_RECORDER
#include "Orchestrator.h"
#include "PressurePeaks.h"
#include "PressureExit.h"
#include "PressureRejection.h"
#include "Logger.h"
#include "WatchdogSupervisor.h"
#include "PressureSensorWatchdogTelemetry.h"
#include "DiagnosticSnapshot.h"
#include <cstring>

#if defined(__GNUC__) && defined(__arm__)
#pragma GCC optimize ("Os")
#endif

namespace PressureProbe {
using namespace PressurePerformance;

namespace {
Measurements data;
FirstRejection first;
PressureShutdown::Recorder vents;
PressureExit::Recorder exits;
PressurePeaks::Recorder peaks;
uint32_t session, generation;
bool collecting;
Stamp opened;
uint32_t flashWords, flashTasks;
#if !LC_PRESSURE_QUALIFICATION
// Orchestrator-owned. Never keep a pointer to a task after resuming the scheduler.
SnapshotWindow window{};
SnapshotDrain drain{};
struct LiveReport {
  DiagnosticSnapshot values;
  uint32_t sequence, ms, copyUs, scanUs, worstLineUs;
  unsigned heap, minimum, line, tasks;
  const char* mode;
  struct Stack { char name[configMAX_TASK_NAME_LEN]; unsigned words; } stack[24];
};
LiveReport live{};
static_assert(sizeof(live) + sizeof(window) <= 1024, "Review diagnostic RAM");
#endif
struct ExportSnapshot {
  PressureSensorWatchdogSnapshot bus;
  uint32_t ms, gap[2], rejected[2], count[2];
  bool taken;
};
ExportSnapshot snapshots[3];

bool clockRunning() {
  return (TIM5->CR1 & TIM_CR1_CEN) && TIM5->PSC == 89u && TIM5->ARR == UINT32_MAX;
}

// Task context only. Keep the counter mutation indivisible even if a peer
// fails or a new HELLO arrives. Never include a wait or a log call here.
template<typename Action>
inline void record(Action update) {
  taskENTER_CRITICAL();
  if (collecting) {
    const uint32_t start = TIM5->CNT;
    update();
    if (!data.overhead.add(TIM5->CNT - start)) data.errors |= Saturated;
  }
  taskEXIT_CRITICAL();
}

bool logReady(uint32_t reportStartMs) {
  // Only after BYE_DONE. Never wait on the debug UART during the workload.
  // Bound a bad/missing logger and yield to the next session or stop.
  Logger* log = Logger::instance();
  if (!log || !log->handle()) return false;
  const auto* orch = Orchestrator::instance();
  for (unsigned i = 0; i < 30; ++i) {
    if (orch->_sessionResetRequested || orch->_shutdownRequested || orch->_clearRequested ||
        HAL_GetTick() - reportStartMs >= 1000u) return false;
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    if (log->idleForReport()) return true;
    vTaskDelay(1);
  }
  return false;
}

const char* const metrics[] = {
  "loopP", "loopR", "freshP", "freshR", "dispatch", "ackwait", "statusTx",
  "statusGap", "pulseP", "pulseR", "phase"
};
const char* const sections[] = {"sample", "target", "response", "quiet", "recovery", "admission", "arm"};
static_assert(sizeof(metrics)/sizeof(*metrics) == IntervalCount, "interval labels");
static_assert(sizeof(sections)/sizeof(*sections) == SectionCount, "section labels");
}

Stamp now() { return {TIM5->CNT, HAL_GetTick()}; }

void begin(uint32_t id, bool adjacentIdentityHello) {
  taskENTER_CRITICAL();
  const auto action = HelloSequence::classify(collecting, adjacentIdentityHello,
                                              session, id, HAL_GetTick() - opened.ms);
  if (action == HelloSequence::Action::Retry) {
    // Keep generation, timestamps, in-flight status, counters and any prior errors.
    taskEXIT_CRITICAL();
    return;
  }
  collecting = false;
  taskEXIT_CRITICAL();
  // Only the orchestrator starts and exports sessions. Other writers now skip.
#if !LC_PRESSURE_QUALIFICATION
  drain.active = false;
  window = {};
#endif
  std::memset(&data, 0, sizeof(data));
  peaks = {};
  first = {};
  vents = {};
  exits = {};
  std::memset(snapshots, 0, sizeof(snapshots));
  if (action == HelloSequence::Action::Interrupt) data.errors |= Interrupted;
  if (!clockRunning()) data.errors |= Clock;
  flashWords = UINT32_MAX;
  flashTasks = 0;
  session = id;
  taskENTER_CRITICAL();
  if (!++generation) { ++generation; data.errors |= Saturated; }
  opened = now();
  collecting = true;
  taskEXIT_CRITICAL();
}

// Orchestrator only, after idle has been established. The watchdog snapshot
// can scan stack and yield, so keep it outside the short counter copy.
void tracePoint(TracePoint point) {
  if (!collecting) return;
  auto& snap = snapshots[static_cast<unsigned>(point)];
  PressureSensorWatchdog_GetSnapshot(&snap.bus);
  taskENTER_CRITICAL();
  snap.ms = HAL_GetTick() - opened.ms;
  for (unsigned i = 0; i < 2; ++i) {
    snap.count[i] = data.times[FreshP + i].stats.count;
    snap.gap[i] = data.times[FreshP + i].stats.high;
    snap.rejected[i] = data.rejected[i];
  }
  snap.taken = true;
  taskEXIT_CRITICAL();
}

void latency(bool ack, Stamp queued) {
  record([&] { data.duration(ack ? AckWait : Dispatch, queued, now()); });
}

void statusPaused(bool paused) {
  record([&] { data.setStatusPaused(paused); });
}

Tx attempt(uint8_t chunk) {
  Tx tx{};
  record([&] {
    data.attempt(chunk);
    tx = {now(), generation};
  });
  return tx;
}

void result(uint8_t chunk, Tx tx, bool success) {
  record([&] {
    if (tx.generation && tx.generation == generation)
      data.result(chunk, success, tx.start, now());
  });
}

void loop(uint8_t port, bool restart) {
  record([&] {
    if (restart) data.previous[LoopP + port].known = false;
    else data.gap(LoopP + port, now());
  });
}

void armShutdown() {
  record([] { vents.arm(); });
}

void ventCommand(uint8_t port, bool opening) {
  // Already in the GPIO writer's critical section. No second GPIO read.
  if (!collecting || !vents.armed) return;
  record([&] { vents.command(port, opening, TIM5->CNT); });
}

void sensor(uint8_t port, const PressureControlSample& sample, PressureShutdown::Pin pin,
            bool selectFailed, uint8_t halStatus, uint32_t halError) {
  record([&] {
    const Stamp at = now();
    vents.sample(data, port, at, sample, pin);
    data.sensor(port, sample.valid, at);
    if (sample.valid || first.reason) return;
    const auto* regulator = PressureRegulator::tryGet(port);
    first.observe(data, opened.ms, at, port, sample, selectFailed, halStatus, halError,
                  regulator && regulator->isActive());
  });
}

void denied(uint8_t port, Hold why) {
  record([&] { data.increment(data.denied[port][why]); });
}

void newTrain(unsigned peakPairs) {
  record([&] { data.newTrain(); peaks.begin(peakPairs); });
}

void missedFreshness(uint8_t port) {
  poll(port, {HAL_GetTick()}, false);
}

void poll(uint8_t port, const PressureAdmission& sample, bool ready) {
  record([&] { peaks.poll(port, sample, ready); });
}

void started(uint8_t port, const PressureAdmission& sample, uint32_t tick, uint32_t us) {
  record([&] { peaks.started(port, sample, tick, us); });
}

void finished(uint8_t port, bool done) {
  record([&] { peaks.finish(port, done); });
}

void pulse(uint8_t port, uint32_t startUs) {
  record([&] { data.pulse(port, {startUs, HAL_GetTick()}); });
}

void section(Section site, uint32_t startUs) {
  // Already inside the measured task critical section. Sample before adding
  // the observation, so this is the body duration, not the exit cost.
  const uint32_t duration = TIM5->CNT - startUs;
  record([&] {
    if (!data.critical[site].add(duration)) data.errors |= Saturated;
  });
}

void retiringFlashTask(void* handle) {
  // The orchestrator is the sole deleter. Do not retain a freed task handle.
  if (!collecting || !handle) return;
  TaskStatus_t info{};
  vTaskGetInfo(static_cast<TaskHandle_t>(handle), &info, pdTRUE, eInvalid);
  if (!info.usStackHighWaterMark) data.errors |= StackInventory;
  if (info.usStackHighWaterMark < flashWords) flashWords = info.usStackHighWaterMark;
  data.increment(flashTasks);
}

void exitBoot(uint32_t boot) {
  record([&] { exits.bind(boot); });
}

void exitBegin(uint32_t ms, uint32_t sessionId, uint32_t sequence, uint32_t fence,
               int32_t prior, int32_t saved, const PressureControlSample& sample) {
  record([&] { exits.begin(ms, ms - opened.ms, sessionId, sequence, fence, prior, saved, sample); });
}

void exitStart(uint32_t serial) {
  record([&] { exits.start(serial, HAL_GetTick()); });
}

void exitRead(uint32_t serial, uint32_t ms, bool vacuum, const PressureControlSample& sample) {
  record([&] { exits.finish(serial, ms, vacuum, sample); });
}

void exitSwitch(uint32_t serial, uint32_t ms) {
  record([&] { exits.handoff(serial, ms); });
}

void exitOpen(bool high) {
  record([&] { exits.open(HAL_GetTick(), high); });
}

void exitArm(uint32_t ms, int32_t pos, uint32_t hz, uint32_t timeout) {
  record([&] { exits.arm(ms, pos, hz, timeout); });
}

void exitObserve(int32_t goal, int32_t pos, uint32_t wanted, uint32_t actual) {
  record([&] { exits.observe(HAL_GetTick(), goal, pos, wanted, actual); });
}

void exitClose(uint32_t serial, bool shut, uint8_t reason) {
  record([&] { exits.close(serial, HAL_GetTick(), shut, reason); });
}

void exitSettle(uint8_t waits, uint32_t elapsed, bool ok) {
  record([&] { exits.settle(waits, elapsed, ok); });
}

void exitPublish(uint32_t serial, int32_t target, uint32_t executed, uint32_t done) {
  record([&] { exits.publish(HAL_GetTick(), serial, target, executed, done); });
}

void exitFailure(uint8_t flags, uint32_t fault, bool travel) {
  record([&] { exits.fail(HAL_GetTick(), flags, fault, travel); });
}

#if !LC_PRESSURE_QUALIFICATION
bool snapshotPending() { return drain.active; }

bool requestSnapshot(uint32_t sequence, bool reset, bool full) {
  auto* logger = Logger::instance();
  if (!collecting || !session || !exits.hasBoot || !logger || !logger->handle() ||
      drain.active || (reset && full) || !(sequence & 0x80000000u)) return false;
  live.mode = reset ? "reset" : full ? "full" : "light";
  live.sequence = sequence;
  live.line = live.tasks = live.scanUs = live.worstLineUs = 0;
  // Only scalar counters are copied under the interrupt mask. Report formatting,
  // DMA and the optional idle stack scan all happen outside this section.
  taskENTER_CRITICAL();
  const auto at = now();
  live.ms = at.ms - opened.ms;
  live.values.take(data, window, live.ms, sequence, reset);
  live.copyUs = TIM5->CNT - at.us;
  taskEXIT_CRITICAL();
  live.heap = xPortGetFreeHeapSize();
  live.minimum = xPortGetMinimumEverFreeHeapSize();
  if (full) {
    TaskStatus_t tasks[24]{};
    const uint32_t start = TIM5->CNT;
    vTaskSuspendAll();
    const unsigned expected = uxTaskGetNumberOfTasks();
    const unsigned count = uxTaskGetSystemState(tasks, 24, nullptr);
    if (!count || count != expected) live.values.flags |= StackInventory;
    for (unsigned i = 0; i < count; ++i) {
      const auto& task = tasks[i];
      if (task.eCurrentState == eDeleted) continue;
      auto& stack = live.stack[live.tasks++];
      const char* name = task.pcTaskName;
      if (PressureRegulator::regP().ownsProbeTask(task.xHandle)) name = "PRegP";
#if LC_PRESSURE_PORTS > 1
      if (PressureRegulator::regR().ownsProbeTask(task.xHandle)) name = "PRegR";
#endif
      stack.words = task.usStackHighWaterMark;
      if (!name || !stack.words) live.values.flags |= StackInventory;
      std::strncpy(stack.name, name ? name : "unknown", sizeof(stack.name) - 1);
      stack.name[sizeof(stack.name) - 1] = 0;
    }
    live.scanUs = TIM5->CNT - start;
    xTaskResumeAll();
  }
  if (!clockRunning()) live.values.flags |= Clock;
  drain.start(at.ms);
  return true;
}

void pumpSnapshot() {
  if (!drain.active) return;
  const auto* orch = Orchestrator::instance();
  auto* log = Logger::instance();
  if (!drain.ready(HAL_GetTick(), log && log->idleForReport(), !collecting ||
                   orch->_sessionResetRequested || orch->_clearRequested || orch->_shutdownRequested)) return;
  const unsigned line = live.line++;
  const uint32_t start = TIM5->CNT;
  const auto& v = live.values;
  // At most one short line on an idle logger per service. A truncated request
  // cannot be confused with the final numbered [Perf] session export.
#define DIAG(format, ...) log->log("[Diag] %lu %u " format "\r\n", live.sequence, line, __VA_ARGS__)
  if (!line) {
    DIAG("begin v=1 id=%lu generation=%lu boot=%lu mode=%s ms=%lu window=%lu since=%lu flags=%lu",
         session, generation, exits.boot, live.mode, live.ms, window.sequence, window.since, v.flags);
  } else if (line == 1) {
    DIAG("memory heap=%u minimum=%u tasks=%u copy_us=%lu scan_us=%lu",
         live.heap, live.minimum, live.tasks, live.copyUs, live.scanUs);
  } else if (line <= 3) {
    const unsigned i = line - 2;
    const auto* h = v.holds[i];
    DIAG("port=%u starts=%lu,%lu sent=%lu,%lu rejects=%lu,%lu holds=%lu,%lu,%lu,%lu,%lu,%lu,%lu",
         i, v.total.starts[i], v.delta.starts[i], v.total.sent[i], v.delta.sent[i],
         v.total.rejected[i], v.delta.rejected[i], h[0], h[1], h[2], h[3], h[4], h[5], h[6]);
  } else if (line < 4 + IntervalCount) {
    const unsigned i = line - 4;
    DIAG("%s n=%lu,%lu max_us=%lu", metrics[i], v.total.samples[i], v.delta.samples[i], v.maximum[i]);
  } else if (line < 4 + IntervalCount + live.tasks) {
    const auto& task = live.stack[line - 4 - IntervalCount];
    DIAG("stack %s words=%u", task.name, task.words);
  } else {
    DIAG("end line_us=%lu elapsed_ms=%lu", live.worstLineUs, HAL_GetTick() - drain.started);
    drain.active = false;
  }
#undef DIAG
  const uint32_t cost = TIM5->CNT - start;
  if (cost > live.worstLineUs) live.worstLineUs = cost;
}
#endif

void shutdown() {
#if !LC_PRESSURE_QUALIFICATION
  drain.active = false;
#endif
  if (!collecting) return;
  taskENTER_CRITICAL();
  collecting = false;
  const auto closed = now();
  taskEXIT_CRITICAL();
  data.finish();
  if (!exits.complete()) data.errors |= InvalidExit;
  if (!vents.complete(data)) data.errors |= InvalidShutdown;
  if (!peaks.complete(data.starts[0], data.starts[1])) data.errors |= InvalidPeaks;
  if (!clockRunning()) data.errors |= Clock;

  // No stack walk in a control loop. The shutdown path has disabled the
  // motors, paused the pressure tasks and sent BYE_DONE before reaching here.
  constexpr unsigned Capacity = 24;
  TaskStatus_t tasks[Capacity]{};
  Watchdog_CheckIn(CRASH_TASK_ORCH);
  const uint32_t scan = TIM5->CNT;
  const auto expected = uxTaskGetNumberOfTasks();
  const unsigned count = uxTaskGetSystemState(tasks, Capacity, nullptr);
  const uint32_t scanUs = TIM5->CNT - scan;
  if (!count || count != expected) data.errors |= StackInventory;
  unsigned live = 0;
  for (unsigned i = 0; i < count; ++i) {
    if (tasks[i].eCurrentState == eDeleted) continue;
    if (!tasks[i].pcTaskName || !tasks[i].usStackHighWaterMark) data.errors |= StackInventory;
    ++live;
  }
  const unsigned heap = xPortGetFreeHeapSize(), minimum = xPortGetMinimumEverFreeHeapSize();
  unsigned line = 0;
  auto* log = Logger::instance();
  const uint32_t reportStartMs = HAL_GetTick();
  // Numbered, bounded lines on the existing independent logger. A missing
  // END, gap or nonzero flags makes the report unsuitable for acceptance.
#define REPORT(format, ...) do { \
    if (!logReady(reportStartMs)) return; \
    log->log("[Perf] %u " format "\r\n", line++, __VA_ARGS__); \
  } while (0)
  REPORT("begin v=5 id=%lu generation=%lu ms=%lu flags=%lu", session, generation,
         closed.ms - opened.ms, data.errors);
  REPORT("memory heap=%u minimum=%u scan_us=%lu tasks=%u flash_n=%lu flash_words=%lu",
         heap, minimum, scanUs, live, flashTasks, flashTasks ? flashWords : 0u);
  for (unsigned i = 0; i < count; ++i) {
    const auto& task = tasks[i];
    if (task.eCurrentState == eDeleted) continue;
    const char* name = task.pcTaskName ? task.pcTaskName : "unknown";
    if (PressureRegulator::regP().ownsProbeTask(task.xHandle)) name = "PRegP";
#if LC_PRESSURE_PORTS > 1
    if (PressureRegulator::regR().ownsProbeTask(task.xHandle)) name = "PRegR";
#endif
    REPORT("stack %s words=%u", name, unsigned(task.usStackHighWaterMark));
  }
  REPORT("status attempts=%lu,%lu sent=%lu,%lu pending=%lu", data.attempts[0], data.attempts[1],
         data.sent[0], data.sent[1], data.pending);
  for (unsigned port = 0; port < 2; ++port) {
    const auto* h = data.denied[port];
    REPORT("port=%u rejects=%lu starts=%lu holds=%lu,%lu,%lu,%lu,%lu,%lu,%lu",
           port, data.rejected[port], data.starts[port], h[Invalid], h[Stale], h[Safety],
           h[Inactive], h[Vent], h[Settling], h[Pressure]);
  }
  if (first.reason) {
    REPORT("reject id=%lu generation=%lu port=%u reason=%u ms=%lu timer_us=%lu raw=%u,%u select=%u hal=%u,%lu active=%u starts=%lu,%lu",
           session, generation, unsigned(first.port), unsigned(first.reason), first.elapsedMs,
           first.timerUs, unsigned(first.incoming), unsigned(first.previous), unsigned(first.selectFailed),
           unsigned(first.halStatus), first.halError, unsigned(first.active), first.starts[0], first.starts[1]);
  }
  for (unsigned i = 0; i < IntervalCount; ++i) {
    const auto& s = data.times[i].stats;
    const auto* bins = data.times[i].bins;
    REPORT("%s n=%lu us=%lu,%lu,%lu bins=%lu,%lu,%lu,%lu,%lu,%lu", metrics[i],
           s.count, s.low, s.mean(), s.high, bins[0], bins[1], bins[2], bins[3], bins[4], bins[5]);
  }
  for (unsigned i = 0; i < SectionCount; ++i) {
    const auto& s = data.critical[i];
    REPORT("critical %s n=%lu us=%lu,%lu,%lu", sections[i], s.count, s.low, s.mean(), s.high);
  }
  const auto& cost = data.overhead;
  for (unsigned i = 0; i < 3; ++i) {
    const auto& s = snapshots[i];
    if (!s.taken) continue;
    const auto& b = s.bus;
    REPORT("export %u ms=%lu n=%lu,%lu gap_us=%lu,%lu rejects=%lu,%lu valid=%u loop_ms=%lu select=%lu read=%lu recover=%lu hal=%lu",
           i, s.ms, s.count[0], s.count[1], s.gap[0], s.gap[1], s.rejected[0], s.rejected[1],
           unsigned(b.valid && b.diagnosticWindowActive && !b.saturated), b.maxCheckInGapMs,
           b.selectFailureCount, b.readFailureCount, b.recoveryCount, b.lastReadHalError);
  }
  REPORT("vent id=%lu generation=%lu origin_us=%lu end_us=%lu open_us=%lu,%lu close_us=%lu,%lu gap_us=%lu,%lu",
         session, generation, opened.us, closed.us, vents.ports[0].openUs, vents.ports[1].openUs,
         vents.ports[0].closeUs, vents.ports[1].closeUs, vents.gapStart, vents.gapEnd);
  for (unsigned port = 0; port < 2; ++port) {
    for (unsigned slot = 0; slot < 6; ++slot) {
      const auto& v = vents.ports[port].at(slot);
      REPORT("visit id=%lu generation=%lu port=%u slot=%u us=%lu raw=%u,%u,%u reason=%u pin=%u",
             session, generation, port, slot, v.us, unsigned(v.incoming), unsigned(v.previous),
             unsigned(v.committed), unsigned(v.reason), unsigned(v.pin));
    }
  }
#include "PressureExitReport.inc"
  REPORT("updates n=%lu us=%lu,%lu.%03lu,%lu",
         cost.count, cost.low, cost.mean(), cost.fraction(), cost.high);
  REPORT("peaks pairs=%u done=%u over=%lu,%lu,%lu", unsigned(peaks.pairs),
         unsigned(peaks.completed), peaks.over[0], peaks.over[1], peaks.over[2]);
  if (peaks.pairs && !data.errors) {
    for (unsigned i = 0; i < 5; ++i) {
      const auto& p = peaks.window[i];
      REPORT("peak %u id=%lu generation=%lu pulse=%u start_us=%lu gap_us=%lu ms=%u,%u,%u,%u age=%u mask=%u",
             i, session, generation, unsigned(p.ordinal), p.startUs, p.gapUs,
             unsigned(p.waitMs[1]), unsigned(p.waitMs[2]), unsigned(p.waitMs[3]),
             unsigned(p.waitMs[0]), unsigned(p.ageMs), unsigned(p.reasons));
    }
  }
  REPORT("end id=%lu generation=%lu flags=%lu", session, generation, data.errors);
#undef REPORT
}
} // namespace PressureProbe
#endif
