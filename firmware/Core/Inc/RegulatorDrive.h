#pragma once

#include <cstdint>
#include <cstdio>

// One pressure train per boot in the six-driver qualification image. Preserve
// the first rejection even if the task is paused or the target changes.
namespace RegulatorDrive {
enum class Fault : uint8_t { None, Rejected, Stopped };

struct Drive {
  volatile Fault fault = Fault::None;
  uint32_t attempts = 0;
  uint32_t hz = 0;
  bool direction = false;
  uint8_t status = 255; // No post-home move attempted.

  bool failed() const { return fault != Fault::None; }

  template<class Motor>
  bool start(Motor& motor, bool dir, uint32_t steps, uint32_t rate) {
    if (failed()) return false;
    ++attempts;
    hz = rate;
    direction = dir;
    motor.enableMotor();
    const auto result = motor.move(dir, steps, rate, 1u);
    status = static_cast<uint8_t>(result);
    if (result != Motor::DirectMoveStartStatus::Started) {
      fault = Fault::Rejected;
      return false;
    }
    return running(motor);
  }

  // Only check while the regulator owns a continuous move. A deliberate
  // pause, quiet window, reversal or home clears the stepping flag first.
  template<class Motor>
  bool running(const Motor& motor) {
    if (!failed() && (!motor.isBusy() || !motor.regulatorTimerActive())) fault = Fault::Stopped;
    return !failed();
  }
};

struct Observation {
  uint32_t ms, raw, target, control, hz, attempts, edges;
  unsigned port, fresh, direction, status, busy, timer, enabled, home, inner, homing, fault;

  bool format(char* buf, size_t capacity) const {
    const int n = std::snprintf(buf, capacity,
        "kind=progress;stage=reg_setup;ch=%u;ms=%lu;raw=%lu;fresh=%u;target=%lu;ctl=%lu;"
        "hz=%lu;dir=%u;start=%u;tries=%lu;edges=%lu;busy=%u;tmr=%u;en=%u;home=%u;inner=%u;homing=%u;fault=%u",
        port, (unsigned long)ms, (unsigned long)raw, fresh, (unsigned long)target,
        (unsigned long)control, (unsigned long)hz, direction, status,
        (unsigned long)attempts, (unsigned long)edges, busy, timer, enabled, home, inner, homing, fault);
    return n > 0 && static_cast<size_t>(n) < capacity;
  }
};
}
