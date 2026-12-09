#include "Socket6Pilot.h"
#if defined(LC_SOCKET6_PILOT) && LC_SOCKET6_PILOT
#include "Socket6Config.h"
#include "main.h"
#include <stdio.h>

namespace {
constexpr uint32_t swd = GPIO_PIN_13 | GPIO_PIN_14;
constexpr uint32_t uart = GPIO_PIN_1;
volatile uint32_t edges = 0;

// PE1 is open drain. A fixture pull-up to 3.3 V establishes recessive HIGH
// against the V1.3 carrier pulldown. Interrupts remain enabled throughout.
class Bus {
    const uint32_t bit = SystemCoreClock / 19200;
    uint32_t started = 0;
    bool waitUntil(uint32_t cycle) {
        while (int32_t(DWT->CYCCNT - cycle) < 0)
            if (HAL_GetTick() - started >= 40) return false;
        return DWT->CYCCNT - cycle < bit / 4;
    }
    bool level() const { return (GPIOE->IDR & uart) != 0; }
    void drive(bool high) { GPIOE->BSRR = high ? uart : uart << 16; }
    bool send(const uint8_t *bytes, unsigned count) {
        started = HAL_GetTick();
        // Quarantine even the longest late reply after a corrupted transaction.
        // Scheduling delay during quarantine can only extend the idle interval.
        const uint32_t begin = DWT->CYCCNT;
        while (DWT->CYCCNT - begin < 256 * bit)
            if (HAL_GetTick() - started >= 25) return false;
        if (!level()) return false;
        uint32_t edge = DWT->CYCCNT;
        for (unsigned n = 0; n < count; ++n) {
            const unsigned frame = (unsigned(bytes[n]) << 1) | 0x200;
            for (unsigned b = 0; b < 10; ++b) {
                drive((frame >> b) & 1);
                edge += bit;
                if (!waitUntil(edge)) { drive(true); return false; }
            }
        }
        return true; // stop bit already released the wire
    }
    bool receive(uint8_t &byte) {
        const uint32_t begin = DWT->CYCCNT;
        while (level())
            if (DWT->CYCCNT - begin > 160 * bit || HAL_GetTick() - started >= 40) return false;
        uint32_t center = DWT->CYCCNT + bit / 2;
        if (!waitUntil(center) || level()) return false;
        byte = 0;
        for (unsigned b = 0; b < 8; ++b) {
            center += bit;
            if (!waitUntil(center)) return false;
            if (level()) byte |= uint8_t(1u << b);
        }
        return waitUntil(center + bit) && level();
    }
public:
    bool read(uint8_t reg, uint32_t &value) {
        uint8_t request[4];
        Socket6::readFrame(reg, request);
        if (!send(request, sizeof(request))) return false;
        uint8_t reply[8]{};
        for (auto &byte : reply) if (!receive(byte)) return false;
        return Socket6::decode(reply, reg, value);
    }
    bool writeConfig(uint32_t value) {
        uint8_t bytes[8];
        Socket6::configFrame(value, bytes);
        return send(bytes, sizeof(bytes));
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
    gpio.Mode = GPIO_MODE_OUTPUT_OD;
    GPIOE->BSRR = uart;
    HAL_GPIO_Init(GPIOE, &gpio);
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
    Bus bus;
    Socket6::Result r;
    const auto idle = [] { return (GPIOD->IDR & GPIO_PIN_4) && !(GPIOE->IDR & GPIO_PIN_2); };
    const bool irq = checkInterruptRoute();
    const auto start = edges;
    const bool verified = irq && idle() && Socket6::check(bus, r);
    const unsigned diag = (GPIOG->IDR & GPIO_PIN_15) != 0;
    const unsigned count = edges - start;
    snprintf(metrics, capacity, "io=%lu;orig=%lu;test=%lu;end=%lu;c0=%lu;c1=%lu;c2=%lu;restore=%u;irq=%u;diag=%u;edges=%u",
        (unsigned long)r.pins, (unsigned long)r.original, (unsigned long)r.observed,
        (unsigned long)r.finalConfig, (unsigned long)r.before, (unsigned long)r.after,
        (unsigned long)r.finalCount, unsigned(r.restored), unsigned(irq), diag, count);
    return verified && idle() && !diag && !count;
}
#endif
