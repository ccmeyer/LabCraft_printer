#pragma once
#include "Socket6Uart.h"
#include "main.h"
#include "FreeRTOS.h"
#include "task.h"

// Exactly one private board UART owns this timer in either qualification image.
namespace TmcFrameTimer {
constexpr IRQn_Type uartIRQ = TIM1_TRG_COM_TIM11_IRQn;
Socket6::ClockedFrame *volatile activeFrame = nullptr;
volatile bool frameDone = false;
volatile uint32_t missedCycles = 0;
uint32_t previousTick = 0, quarterCycles = 0;
bool firstTick = false;

template<class Pin, class OnSpeedEnable> void irq(Pin &pin, OnSpeedEnable onSpeedEnable) {
    auto *frame = activeFrame;
    if (!frame || !(TIM11->SR & TIM_SR_UIF)) return;
    TIM11->SR = 0;
    const uint32_t now = pin.now();
    const uint32_t elapsed = now - previousTick;
    previousTick = now;
    // CNT measures phase within a period; CYCCNT also detects missed periods.
    const uint32_t phase = TIM11->CNT;
    const uint32_t lag = !firstTick && elapsed > quarterCycles ? elapsed - quarterCycles : 0;
    firstTick = false;
    if (lag > quarterCycles / 2 || phase > quarterCycles / 2) {
        missedCycles = lag > phase ? lag : phase;
        pin.release();
    } else {
        const bool lastStop = frame->finishingSpeedEnable();
        const bool done = frame->tick(pin);
        if (lastStop) onSpeedEnable();
        if (!done) return;
    }
    TIM11->CR1 = 0;
    TIM11->DIER = 0;
    __DMB();
    frameDone = true;
}

template<class Pin> const char *clockFrame(Pin &pin, Socket6::ClockedFrame &frame, uint32_t quarter, uint32_t &late) {
    if (activeFrame || __HAL_RCC_TIM11_IS_CLK_ENABLED() || NVIC_GetEnableIRQ(uartIRQ) ||
        NVIC_GetPendingIRQ(uartIRQ) || (TIM1->DIER & (TIM_DIER_TIE | TIM_DIER_COMIE)))
        return "timer_busy";
    if (SystemCoreClock != 180000000u || (RCC->CFGR & RCC_CFGR_PPRE2) != RCC_CFGR_PPRE2_DIV2)
        return "timer_clock";
    const uint32_t savedPriority = NVIC_GetPriority(uartIRQ);
    __HAL_RCC_TIM11_CLK_ENABLE();
    __HAL_RCC_TIM11_FORCE_RESET();
    __HAL_RCC_TIM11_RELEASE_RESET();
    TIM11->PSC = 0;
    TIM11->ARR = quarter - 1;
    TIM11->EGR = TIM_EGR_UG;
    TIM11->SR = 0;
    firstTick = true;
    quarterCycles = quarter;
    missedCycles = 0;
    frameDone = false;
    activeFrame = &frame;
    __DMB();
    // Priority 4 can run through ordinary FreeRTOS scheduling. The handler
    // uses only GPIO, TIM11 and memory and calls no kernel services.
    NVIC_SetPriority(uartIRQ, 4);
    NVIC_EnableIRQ(uartIRQ);
    TIM11->DIER = TIM_DIER_UIE;
    TIM11->CR1 = TIM_CR1_CEN;
    const uint32_t start = HAL_GetTick();
    const char *guardStop = nullptr;
    while (!frameDone && HAL_GetTick() - start < 35u) {
        guardStop = pin.service();
        if (guardStop) break;
        vTaskDelay(1);
    }

    NVIC_DisableIRQ(uartIRQ);
    __DSB(); __ISB();
    TIM11->CR1 = 0;
    TIM11->DIER = 0;
    pin.release();
    TIM11->SR = 0;
    NVIC_ClearPendingIRQ(uartIRQ);
    activeFrame = nullptr;
    NVIC_SetPriority(uartIRQ, savedPriority);
    __HAL_RCC_TIM11_CLK_DISABLE();
    __DMB();
    late = missedCycles;
    if (guardStop) return guardStop;
    if (!frameDone) return "timer_timeout";
    if (late) return frame.transmitting() ? "tx_time" : "rx_time";
    return nullptr;
}

template<class Pad> class Line : public Pad {
    uint32_t uart() const { return 1u << this->bit; }
    uint32_t mode() const { return 3u << (2 * this->bit); }
public:
    const char *(*motionGuard)(void *) = nullptr;
    void *motionContext = nullptr;
    const char *service() const { return motionGuard ? motionGuard(motionContext) : nullptr; }
    uint32_t millis() const { return HAL_GetTick(); }
    uint32_t now() const { return DWT->CYCCNT; }
    bool level() const { return (this->port()->IDR & uart()) != 0; }
    void drive(bool high) { this->port()->BSRR = high ? uart() : uart() << 16; }
    void startHigh() {
        drive(true);
        MODIFY_REG(this->port()->MODER, mode(), 1u << (2 * this->bit));
    }
    void release() { CLEAR_BIT(this->port()->MODER, mode()); }
    const char *clockFrame(Socket6::ClockedFrame &frame, uint32_t quarter, uint32_t &late) {
        return TmcFrameTimer::clockFrame(*this, frame, quarter, late);
    }
    const char *pause(uint32_t cycles) const { return Socket6::uartPause(*this, cycles); }
};

}
