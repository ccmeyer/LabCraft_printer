#pragma once
#include "GantryUartPolicy.h"
#include "TmcFrameTimer.h"
#include "WatchdogSupervisor.h"

// One command-task transport for all gantry sockets. A reservation includes
// line conditioning and reply decoding, even while TIM11 is stopped.
namespace GantryUart {
struct Pad {
    GPIO_TypeDef *gpio;
    unsigned bit;
    GPIO_TypeDef *port() const { return gpio; }
};

class Line : public TmcFrameTimer::Line<Pad> {
public:
    explicit Line(Pad pad) { gpio = pad.gpio; bit = pad.bit; }
    const char *pause(uint32_t cycles) const {
        if (cycles < SystemCoreClock / configTICK_RATE_HZ)
            return Socket6::uartPause(*this, cycles);
        return waitMinimum(*this, cycles, [] { vTaskDelay(1); });
    }
};

static Line *volatile owner = nullptr;
static volatile uint32_t interrupts = 0;
static uint32_t transfers = 0;
#if LC_GANTRY_UART
static volatile uint32_t irqCycles = 0;
#endif

inline void irq() {
    auto *line = owner;
    if (line) {
#if LC_GANTRY_UART
        const uint32_t start = DWT->CYCCNT;
#endif
        ++interrupts;
        TmcFrameTimer::irq(*line, [] {});
#if LC_GANTRY_UART
        irqCycles += DWT->CYCCNT - start;
#endif
    }
}

inline bool idle() {
    return !owner && !TmcFrameTimer::activeFrame && !__HAL_RCC_TIM11_IS_CLK_ENABLED() &&
           !NVIC_GetEnableIRQ(TmcFrameTimer::uartIRQ);
}

class Bus {
    Line line;
    Socket6::Uart<Line> uart;
    template<class Operation> bool exchange(Operation operation) {
        if (__get_IPSR()) return false;
        taskENTER_CRITICAL();
        const bool available = idle();
        if (available) owner = &line;
        taskEXIT_CRITICAL();
        if (!available) return false;
        Watchdog_CheckIn(CRASH_TASK_ORCH);
        ++transfers;
        const bool ok = operation();
        // clockFrame has shut down the timer and cleared the pending IRQ.
        // Also release the pin on early quiet/guard failures.
        line.release();
        taskENTER_CRITICAL();
        owner = nullptr;
        taskEXIT_CRITICAL();
        return ok;
    }
public:
    using Guard = const char *(*)(void *);
    explicit Bus(Pad pad, uint8_t address = 0, Guard guard = nullptr, void *context = nullptr)
        : line(pad), uart(line, SystemCoreClock / (19200u * 4), address) {
        line.motionGuard = guard;
        line.motionContext = context;
    }
    Bus(const Bus &) = delete;
    Bus &operator=(const Bus &) = delete;
    bool read(uint8_t reg, uint32_t &value) {
        return exchange([&] { return uart.read(reg, value); });
    }
    bool writeRegister(Socket6::WriteReg reg, uint32_t value) {
        return exchange([&] { return uart.writeRegister(reg, value); });
    }
    const Socket6::UartFailure &failure() const { return uart.firstFailure; }
    const char *service() const { return line.service(); }
};
}
