#include "Socket6Pilot.h"
#if defined(LC_SOCKET6_PILOT) && LC_SOCKET6_PILOT
#include "Socket6Uart.h"
#include "main.h"
#include <stdio.h>

namespace {
constexpr uint32_t swd = GPIO_PIN_13 | GPIO_PIN_14;
constexpr uint32_t uart = GPIO_PIN_1;
volatile uint32_t edges = 0;

// PE1 belongs exclusively to socket 6. Set the latch before connecting its
// push-pull output. All register mode changes below affect PE1 only.
class UartPin {
    static constexpr uint32_t mode = GPIO_MODER_MODER1;
public:
    uint32_t now() const { return DWT->CYCCNT; }
    bool level() const { return (GPIOE->IDR & uart) != 0; }
    void drive(bool high) { GPIOE->BSRR = high ? uart : uart << 16; }
    void startHigh() {
        drive(true);
        MODIFY_REG(GPIOE->MODER, mode, GPIO_MODER_MODER1_0);
    }
    void release() { CLEAR_BIT(GPIOE->MODER, mode); }
    uint32_t lockTail() {
        const uint32_t saved = __get_PRIMASK();
        __disable_irq();
        return saved;
    }
    void unlockTail(uint32_t saved) { __set_PRIMASK(saved); }
    bool waitUntil(uint32_t cycles) const {
        // At most one bit away. Bound the polling even if CYCCNT stops
        // during the final two bits while ordinary interrupts are masked.
        for (uint32_t spins = SystemCoreClock / 19200; spins; --spins) {
            const int32_t late = int32_t(now() - cycles);
            if (late >= 0) return uint32_t(late) < SystemCoreClock / (19200 * 8);
        }
        return false;
    }
    bool pause(uint32_t cycles) const {
        const uint32_t start = now(), tick = HAL_GetTick();
        while (now() - start < cycles)
            if (HAL_GetTick() - tick >= 25) return false;
        return HAL_GetTick() - tick < 25;
    }
};

bool checkInterruptRoute() {
    // EXTI14 remains PG14, EXTI15 selects PG15. Exercise only the latter
    // through the NVIC while J34 is electrically LOW. No output drives J34.
    if (((SYSCFG->EXTICR[3] >> 8) & 0xff) != 0x66 ||
        !(EXTI->IMR & GPIO_PIN_15) || !(EXTI->RTSR & GPIO_PIN_15) ||
        (EXTI->FTSR & GPIO_PIN_15) || (EXTI->PR & GPIO_PIN_15) || (GPIOG->IDR & GPIO_PIN_15)) return false;
    const uint32_t before = edges;
    const uint32_t start = HAL_GetTick();
    __HAL_GPIO_EXTI_GENERATE_SWIT(GPIO_PIN_15);
    while (edges == before && HAL_GetTick() - start < 5) {}
    return edges - before == 1 && !(EXTI->PR & GPIO_PIN_15) && !(GPIOG->IDR & GPIO_PIN_15);
}
}

void Socket6_ReserveDebugPins(void) {
    __HAL_RCC_GPIOA_CLK_ENABLE();
    // Both pads reset to AF0 SWD. Protect their modes from the generated PA13
    // work-LED setup and any later GPIO users. ODR writes cannot drive AF pads.
    if (((GPIOA->MODER >> 26) & 15u) != 10u || ((GPIOA->AFR[1] >> 20) & 255u) ||
        HAL_GPIO_LockPin(GPIOA, swd) != HAL_OK) Error_Handler();
}

void Socket6_Init(void) {
    GPIO_InitTypeDef gpio{};
    GPIOD->BSRR = GPIO_PIN_4; // EN_N high before output mode
    gpio.Pin = GPIO_PIN_4;
    gpio.Mode = GPIO_MODE_OUTPUT_PP;
    HAL_GPIO_Init(GPIOD, &gpio);
    gpio.Pin = GPIO_PIN_2 | GPIO_PIN_3;
    GPIOE->BSRR = gpio.Pin << 16;
    HAL_GPIO_Init(GPIOE, &gpio);
    gpio.Pin = uart;
    gpio.Mode = GPIO_MODE_INPUT;
    gpio.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOE, &gpio);
    CLEAR_BIT(GPIOE->OTYPER, uart); // push-pull only when startHigh selects output
    gpio.Pin = GPIO_PIN_15;
    gpio.Mode = GPIO_MODE_IT_RISING;
    HAL_GPIO_Init(GPIOG, &gpio);
}

void Socket6_DiagIRQ(void) {
    if (__HAL_GPIO_EXTI_GET_IT(GPIO_PIN_15)) {
        __HAL_GPIO_EXTI_CLEAR_IT(GPIO_PIN_15);
        ++edges;
    }
}

int Socket6_Check(char *metrics, size_t capacity) {
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    UartPin line;
    Socket6::Uart<UartPin> bus(line, SystemCoreClock / (19200 * 4));
    Socket6::Result r;
    // Bit 0 = ENN, bit 1 = STEP. Only 1 permits a register transaction.
    const auto gate = [] { return unsigned(bool(GPIOD->IDR & GPIO_PIN_4)) |
                                (unsigned(bool(GPIOE->IDR & GPIO_PIN_2)) << 1); };
    const bool irq = checkInterruptRoute();
    const auto start = edges;
    const unsigned before = gate();
    const bool verified = irq && before == 1 && Socket6::check(bus, r);
    const unsigned after = gate();
    const unsigned diag = (GPIOG->IDR & GPIO_PIN_15) != 0;
    const unsigned count = edges - start;
    if (!verified || after != 1 || diag || count) {
        const auto &f = bus.firstFailure;
        const char *reason = !irq ? "irq" : before != 1 ? "pins" : f.reason ? f.reason :
            !Socket6::validPins(r.pins) ? "identity" : !verified ? "register" : "exit_pins";
        snprintf(metrics, capacity,
            "why=%s;gate=%u;exit=%u;op=%u;pos=%u;hi=%u;lo=%u;late=%lu;io=%lu;restore=%u;irq=%u;diag=%u;edges=%u",
            reason, before, after, f.op, f.position, f.syncHigh, f.syncLow,
            (unsigned long)f.lateCycles, (unsigned long)r.pins, unsigned(r.restored), unsigned(irq), diag, count);
        return false;
    }
    snprintf(metrics, capacity, "io=%lu;orig=%lu;test=%lu;end=%lu;c0=%lu;c1=%lu;c2=%lu;restore=%u;irq=%u;diag=%u;edges=%u",
        (unsigned long)r.pins, (unsigned long)r.original, (unsigned long)r.observed,
        (unsigned long)r.finalConfig, (unsigned long)r.before, (unsigned long)r.after,
        (unsigned long)r.finalCount, unsigned(r.restored), unsigned(irq), diag, count);
    return true;
}
#endif
