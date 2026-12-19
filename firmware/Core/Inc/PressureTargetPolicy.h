#ifndef INC_PRESSURETARGETPOLICY_H_
#define INC_PRESSURETARGETPOLICY_H_

#include <stdint.h>

namespace PressureTargetPolicy {

// The boot value is a reference for relative commands. Enabling a channel
// does not by itself request a correction to nominal atmospheric pressure.
// A real request (including explicit zero) survives stop/start and pause.
struct Startup {
  bool waiting = true;

  bool publish(int32_t previous, int32_t next) {
    const bool changed = waiting || previous != next;
    waiting = false;
    return changed;
  }
};

// start() can wake a higher-priority task immediately. Install the bounded
// target first, and never enable a second channel after a failed first wait.
template<class Regulator, class Permitted>
bool startTrace(Regulator& reg, uint16_t target, bool priorReady, bool attended,
                Permitted permitted) {
  if (!priorReady || !permitted() || (attended && reg.isActive())) return false;
  reg.setTargetSafe(target);
  if ((attended && reg.getTarget() != target) || !permitted()) return false;
  reg.start(!attended);
  return reg.isActive() && permitted();
}

// Target changes should only wait for a ready bit when the regulator loop is
// active. If regulation is paused, the target is updated for later use and the
// command should complete immediately.
constexpr bool shouldWaitForReadyAfterTargetChange(bool regulatorActive)
{
  return regulatorActive;
}

}  // namespace PressureTargetPolicy

#endif /* INC_PRESSURETARGETPOLICY_H_ */
