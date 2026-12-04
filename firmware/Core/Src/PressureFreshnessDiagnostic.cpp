#include "PressureFreshnessDiagnostic.h"
#include "PressureSensor.h"
#include "PressureRegulator.h"
#include "PressureSensorWatchdogTelemetry.h"
#include "Printer.h"
#include "WatchdogSupervisor.h"
#include <cstdio>

namespace {
struct Pair {
  PressureControlSample s[2];
  uint32_t now;
  unsigned starts(bool p, bool r) const {
    return countEligiblePressureStarts(s[0], s[1], p, r, now);
  }
};

Pair snapshot(PressureSensor& sensor) {
  taskENTER_CRITICAL();
  const Pair pair{{sensor.getControlSample(0), sensor.getControlSample(1)}, HAL_GetTick()};
  taskEXIT_CRITICAL();
  return pair;
}

bool idle() {
  auto* printer = Printer::instance();
  auto* p = PressureRegulator::tryGet(0);
  auto* r = PressureRegulator::tryGet(1);
  return printer && printer->idleForSensorDiagnostic() && p && p->idleForSensorDiagnostic() &&
         r && r->idleForSensorDiagnostic();
}

template <typename Predicate>
bool waitFor(const volatile bool& abort, uint32_t limit, Predicate predicate) {
  const uint32_t start = HAL_GetTick();
  while (!abort && idle() && HAL_GetTick() - start < limit) {
    Watchdog_CheckIn(CRASH_TASK_ORCH);
    if (predicate()) return true;
    vTaskDelay(1);
  }
  return false;
}

bool nackCase(PressureSensor& sensor, uint8_t port, const volatile bool& abort,
              char* metrics, size_t size) {
  PressureSensorWatchdogSnapshot before{}, after{};
  if (!PressureSensorWatchdog_GetSnapshot(&before) || !sensor.armMissingRead(port)) return false;
  Pair failed{};
  const bool observed = waitFor(abort, 250, [&]() {
    failed = snapshot(sensor);
    return sensor.probeSnapshot().consumed && !failed.s[port].valid &&
           failed.s[port].rejectReason == PressureChannel::Reason::Acquisition;
  });
  const auto probe = sensor.probeSnapshot();
  const unsigned denied = failed.starts(port == 0, port == 1);
  const unsigned paired = failed.starts(true, true);
  Pair recovered{};
  const bool resumed = observed && waitFor(abort, 300, [&]() {
    recovered = snapshot(sensor);
    return recovered.s[port].tickMs != probe.lastGood && recovered.starts(true, true) == 2;
  });
  const bool stats = PressureSensorWatchdog_GetSnapshot(&after);
  const unsigned reads = after.readFailureCount - before.readFailureCount;
  const unsigned recoveries = after.recoveryCount - before.recoveryCount;
  const unsigned age = failed.now - failed.s[port].tickMs;
  snprintf(metrics, size, "ch=%u;pre=%lu;post=%lu;age=%u;deny=%u;pair=%u;reads=%u;rec=%u;err=%lu;ms=%lu;new=%lu;ok=%u",
           port, (unsigned long)probe.lastGood, (unsigned long)failed.s[port].tickMs, age, denied, paired,
           reads, recoveries, (unsigned long)after.lastReadHalError, (unsigned long)after.readRecoveryDurationMs,
           (unsigned long)recovered.s[port].tickMs, resumed ? recovered.starts(port == 0, port == 1) : 0u);
  return stats && resumed && probe.consumed && failed.s[port].tickMs == probe.lastGood &&
         age <= PressureControlSample::MaxPulseAgeMs && denied == 0 && paired == 0 &&
         reads == 1 && recoveries == 1 && before.selectFailureCount == after.selectFailureCount &&
         after.lastReadHalStatus == HAL_ERROR && after.lastReadHalError == HAL_I2C_ERROR_AF &&
         after.readRecoveryDurationMs > 0;
}

bool silenceCase(PressureSensor& sensor, uint8_t port, const volatile bool& abort,
                 char* metrics, size_t size) {
  const uint8_t other = 1u - port;
  const auto before = snapshot(sensor);
  if (!sensor.beginDiagnosticFocus(other)) return false;
  Pair expired{};
  const bool silent = waitFor(abort, 200, [&]() {
    expired = snapshot(sensor);
    return expired.s[port].valid && !expired.s[port].freshAt(expired.now) &&
           expired.s[other].tickMs != before.s[other].tickMs && expired.s[other].freshAt(expired.now);
  });
  const unsigned denied = expired.starts(port == 0, port == 1);
  const unsigned paired = expired.starts(true, true);
  const unsigned healthy = expired.starts(other == 0, other == 1);
  sensor.endDiagnosticFocus();
  Pair recovered{};
  const bool resumed = silent && waitFor(abort, 250, [&]() {
    recovered = snapshot(sensor);
    return recovered.s[port].tickMs != expired.s[port].tickMs && recovered.starts(true, true) == 2;
  });
  snprintf(metrics, size, "ch=%u;age=%lu;deny=%u;pair=%u;other=%u;pre=%lu;new=%lu;ok=%u",
           port, (unsigned long)(expired.now - expired.s[port].tickMs), denied, paired, healthy,
           (unsigned long)expired.s[port].tickMs, (unsigned long)recovered.s[port].tickMs,
           resumed ? recovered.starts(port == 0, port == 1) : 0u);
  return resumed && denied == 0 && paired == 0 && healthy == 1;
}
}

bool runPressureFreshnessCase(uint16_t id, const volatile bool& abort, char* metrics, size_t size) {
  snprintf(metrics, size, "gate=idle_dual_pressure");
  auto* sensor = PressureSensor::instance();
  if (abort || !idle() || !sensor || !sensor->beginFreshnessProbe()) return false;
  struct Cleanup {
    PressureSensor& sensor;
    ~Cleanup() { sensor.endFreshnessProbe(); }
  } cleanup{*sensor};
  if (!waitFor(abort, 250, [&]() { return snapshot(*sensor).starts(true, true) == 2; })) return false;
  if (id == 1050 || id == 1051) return nackCase(*sensor, id - 1050, abort, metrics, size);
  if (id == 1052 || id == 1053) return silenceCase(*sensor, id - 1052, abort, metrics, size);
  if (id != 1054) return false;
  sensor->measureReadIntervals();
  const uint32_t start = HAL_GetTick();
  const bool complete = waitFor(abort, 1300, [&]() { return HAL_GetTick() - start >= 1000; });
  const auto result = sensor->probeSnapshot();
  const unsigned positive = snapshot(*sensor).starts(true, true);
  snprintf(metrics, size, "window=%lu;pn=%lu;rn=%lu;pmax=%lu;rmax=%lu;plate=%lu;rlate=%lu;pair=%u",
           (unsigned long)(HAL_GetTick() - start), (unsigned long)result.count[0], (unsigned long)result.count[1],
           (unsigned long)result.maxGap[0], (unsigned long)result.maxGap[1],
           (unsigned long)result.late[0], (unsigned long)result.late[1], positive);
  return complete && positive == 2 && result.count[0] >= 49 && result.count[1] >= 49 &&
         result.late[0] == 0 && result.late[1] == 0;
}

bool runPassivePressureDiagnostic(uint16_t id, const volatile bool& abort, char* metrics, size_t size) {
  snprintf(metrics, size, "gate=idle_dual_pressure");
  auto* sensor = PressureSensor::instance();
  if (abort || !idle() || !sensor || !sensor->beginFreshnessProbe()) return false;
  const Pair before = snapshot(*sensor);
  uint16_t low[2]{UINT16_MAX, UINT16_MAX}, high[2]{};
  sensor->measureReadIntervals();
  const uint32_t window = id == 2210 ? 10000u : 1000u;
  const bool complete = waitFor(abort, window + 300u, [&]() {
    const Pair current = snapshot(*sensor);
    for (unsigned port = 0; port < 2; ++port) {
      const auto& sample = current.s[port];
      if (!sample.freshAt(current.now) || sample.tickMs == before.s[port].tickMs) continue;
      if (sample.raw < low[port]) low[port] = sample.raw;
      if (sample.raw > high[port]) high[port] = sample.raw;
    }
    return current.now - before.now >= window;
  });
  const auto intervals = sensor->probeSnapshot();
  const Pair end = snapshot(*sensor);
  sensor->endFreshnessProbe();
  bool pass = complete;
  size_t used = 0;
  for (unsigned port = 0; port < 2; ++port) {
    const auto& sample = end.s[port];
    const auto rejects = sample.rejectCount - before.s[port].rejectCount;
    const bool fault = sensor->isSafetyFaultLatched(port);
    const bool measured = intervals.count[port] && low[port] != UINT16_MAX;
    const bool healthy = measured && sample.freshAt(end.now) && !fault && !rejects &&
        !intervals.late[port] && intervals.count[port] >= 49u * (window / 1000u);
    pass = pass && healthy;
    const int n = snprintf(metrics + used, size - used,
        "%c_ok=%u;n%u=%lu;age%u=%lu;gap%u=%lu;raw%u=%u;span%u=%u;rej%u=%lu;flt%u=%u;",
        port ? 'r' : 'p', unsigned(healthy), port, (unsigned long)intervals.count[port],
        port, (unsigned long)(measured ? end.now - sample.tickMs : UINT32_MAX),
        port, (unsigned long)intervals.maxGap[port], port, unsigned(sample.raw),
        port, measured ? unsigned(high[port] - low[port]) : 0u, port, (unsigned long)rejects, port, unsigned(fault));
    if (n < 0 || static_cast<size_t>(n) >= size - used) {
      snprintf(metrics, size, "gate=metrics_overflow");
      return false;
    }
    used += static_cast<size_t>(n);
  }
  return pass;
}
