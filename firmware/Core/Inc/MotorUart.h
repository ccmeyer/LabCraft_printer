#pragma once
#include "MotorUartPolicy.h"
#include "TmcFrameTimer.h"
#include "WatchdogSupervisor.h"

// One command-task transport for all six sockets. A reservation includes
// line conditioning and reply decoding, even while TIM11 is stopped.
namespace MotorUart {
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
            return Tmc2209::uartPause(*this, cycles);
        return waitMinimum(*this, cycles, [] { vTaskDelay(1); });
    }
};

static Line *volatile owner = nullptr;
static volatile uint32_t interrupts = 0;
static uint32_t transfers = 0;
static volatile uint32_t irqCycles = 0;

inline void irq() {
    auto *line = owner;
    if (line) {
        const uint32_t start = DWT->CYCCNT;
        ++interrupts;
        TmcFrameTimer::irq(*line, [] {});
        irqCycles += DWT->CYCCNT - start;
    }
}

inline bool idle() {
    return !owner && !TmcFrameTimer::activeFrame && !__HAL_RCC_TIM11_IS_CLK_ENABLED() &&
           !NVIC_GetEnableIRQ(TmcFrameTimer::uartIRQ);
}

class Bus {
    Line line;
    Tmc2209::Uart<Line> uart;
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
    bool writeRegister(Tmc2209::WriteReg reg, uint32_t value) {
        return exchange([&] { return uart.writeRegister(reg, value); });
    }
    const Tmc2209::UartFailure &failure() const { return uart.firstFailure; }
    const char *service() const { return line.service(); }
};
}
