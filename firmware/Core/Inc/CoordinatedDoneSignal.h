#pragma once

#include "FreeRTOS.h"
#include "event_groups.h"

// The command task starts and observes one coordinated move at a time.
class CoordinatedDoneSignal {
public:
  void clearForStart(EventGroupHandle_t events, EventBits_t bits) {
    // Called only after start admission and before TIM2 is armed.
    rejected_ = false;
    xEventGroupClearBits(events, bits);
  }

  void postFromIsr(EventGroupHandle_t events, EventBits_t bits, BaseType_t* woken) {
    if (xEventGroupSetBitsFromISR(events, bits, woken) != pdPASS) {
      rejected_ = true;
    }
  }

  EventBits_t wait(EventGroupHandle_t events, EventBits_t bits,
                   BaseType_t clearOnExit, TickType_t ticks) {
    if (rejected_) {
      publishRejected(events, bits);
    }
    const EventBits_t observed = xEventGroupWaitBits(events, bits, clearOnExit, pdTRUE, ticks);
    if ((observed & bits) == bits || !rejected_) return observed;

    // The terminal ISR ran while the task was blocked, including the last
    // slice of a diagnostic timeout. Read back with the same clear semantics.
    publishRejected(events, bits);
    return xEventGroupWaitBits(events, bits, clearOnExit, pdTRUE, 0);
  }

private:
  // One terminal ISR after timer shutdown, one task owning start/wait. There
  // is no second producer for this move and no deferred callback on rejection.
  volatile bool rejected_ = false;

  void publishRejected(EventGroupHandle_t events, EventBits_t bits) {
    rejected_ = false;
    xEventGroupSetBits(events, bits);
  }
};
