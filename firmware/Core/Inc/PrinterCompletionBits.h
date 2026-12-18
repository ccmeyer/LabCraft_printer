#ifndef INC_PRINTERCOMPLETIONBITS_H_
#define INC_PRINTERCOMPLETIONBITS_H_

#include <cstdint>

static constexpr uint32_t PRINTER_COMPLETION_HOST_DONE_BIT = (1u << 6);
static constexpr uint32_t PRINTER_COMPLETION_FLASH_DONE_BIT = (1u << 16);

enum class PrinterDispenseResult : uint8_t {
  Idle = 0,
  Completed,
  Cancelled,
  GateTimeout,
  FlashScheduleFailed,
  TimerFailed
};

constexpr bool printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult result)
{
  return result == PrinterDispenseResult::Cancelled ||
         result == PrinterDispenseResult::GateTimeout ||
         result == PrinterDispenseResult::FlashScheduleFailed ||
         result == PrinterDispenseResult::TimerFailed;
}

// A done bit only wakes the waiting task. It also fires on cancellation.
constexpr bool printerCommandSucceeded(bool signalled, PrinterDispenseResult result, bool timerFaulted)
{
  return signalled && !timerFaulted && result == PrinterDispenseResult::Completed;
}

constexpr bool printerDispenseResultCanClaimDeferredRefresh(
    PrinterDispenseResult result)
{
  return result == PrinterDispenseResult::Completed;
}

#endif // INC_PRINTERCOMPLETIONBITS_H_
