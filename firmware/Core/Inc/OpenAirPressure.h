#pragma once

#include <cstdint>

// Selector 2149 only. Match the app's HOME_PR_BOTH command for test 2148.
namespace OpenAirPressure {
constexpr uint32_t fastHz = 10000u;
constexpr uint32_t slowHz = 1000u;
constexpr uint32_t backoffSteps = 1000u;

// start() resumes the regulator task immediately. Install each target while
// paused and leave P idle until R has qualified at its requested pressure.
template<class Regulator, class Allowed, class WaitReady>
bool prepare(Regulator& print, uint16_t printTarget, Regulator& refuel, uint16_t refuelTarget,
             Allowed allowed, WaitReady waitReady) {
  if (!print.idleForSensorDiagnostic() || !refuel.idleForSensorDiagnostic()) return false;
  auto settle = [&](Regulator& reg, uint16_t target) {
    if (!allowed()) return false;
    reg.setTargetSafe(target);
    if (reg.getTarget() != target || !allowed()) return false;
    reg.start(false); // Never clear a sensor safety fault to run a diagnostic.
    return reg.isActive() && waitReady(reg) && allowed();
  };
  return settle(refuel, refuelTarget) && settle(print, printTarget);
}
}
