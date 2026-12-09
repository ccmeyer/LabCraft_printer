#include "Driver1Y.h"
#if LC_DRIVER1_Y
#include "Driver1YPolicy.h"
#include "TmcFrameTimer.h"
#include "Logger.h"

namespace {
struct Driver1Pad {
    static constexpr unsigned bit = 11;
    static GPIO_TypeDef *port() { return GPIOD; }
};
using Line = TmcFrameTimer::Line<Driver1Pad>;
Driver1Y::Interlock interlock;
const char *setupFailure = "configuration";

void inhibitXY() {
    GPIOF->BSRR = GPIO_PIN_15; // Y (M2)
    GPIOG->BSRR = GPIO_PIN_5;  // primary X
    GPIOA->BSRR = GPIO_PIN_0;  // secondary X
    __DSB();
}
bool diagAsserted() { return ((GPIOG->IDR | EXTI->PR) & GPIO_PIN_15) != 0; }
}

extern "C" void TIM1_TRG_COM_TIM11_IRQHandler(void) {
    TmcFrameTimer::irq<Line>([] {});
}

void Driver1Y_Init() {
    GPIO_InitTypeDef gpio{};
    gpio.Pin = GPIO_PIN_11;
    gpio.Mode = GPIO_MODE_INPUT;
    gpio.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOD, &gpio);
    CLEAR_BIT(GPIOD->OTYPER, GPIO_PIN_11);
    gpio.Pin = GPIO_PIN_15;
    gpio.Mode = GPIO_MODE_IT_RISING;
    HAL_GPIO_Init(GPIOG, &gpio);
}

void Driver1Y_DiagIRQ() {
    if (__HAL_GPIO_EXTI_GET_IT(GPIO_PIN_15)) {
        interlock.trip(inhibitXY);
        __HAL_GPIO_EXTI_CLEAR_IT(GPIO_PIN_15);
    }
}
bool Driver1Y_Ready() {
    // A pending EXTI and an update timer can have the same NVIC priority.
    // Cover either dispatch order, including a pulse that is already low.
    if (interlock.ready() && diagAsserted()) interlock.trip(inhibitXY);
    return interlock.ready();
}
bool Driver1Y_Faulted() {
    (void)Driver1Y_Ready(); // observe an edge pending delivery at a queue boundary
    return interlock.faulted();
}
const char *Driver1Y_FaultName() {
    return interlock.diagTripped() ? "PG15 DIAG" : setupFailure;
}

// Single owner: the command task, before dispatch, with Y disabled. SAFE and
// flashing can run with VM off. Register traffic never runs in a step ISR.
bool Driver1Y_Prepare() {
    if (Driver1Y_Ready()) return true;
    taskENTER_CRITICAL();
    const bool checking = interlock.begin();
    const bool route = ((SYSCFG->EXTICR[3] >> 8) & 0xffu) == 0x66u &&
        (EXTI->IMR & EXTI->RTSR & GPIO_PIN_15) && !(EXTI->FTSR & GPIO_PIN_15) &&
        NVIC_GetEnableIRQ(EXTI15_10_IRQn);
    if (checking && (!route || diagAsserted())) {
        setupFailure = "PG15 route/idle";
        interlock.finish(false);
    }
    taskEXIT_CRITICAL();
    if (!checking || interlock.faulted()) return false;

    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    Line line;
    line.motionGuard = [](void *) -> const char * {
        return interlock.faulted() ? "DIAG while configuring" : nullptr;
    };
    Socket6::Uart<Line> bus(line, SystemCoreClock / (19200u * 4));
    const char *failure = Driver1Y::configure(bus);
    taskENTER_CRITICAL();
    if (diagAsserted()) interlock.trip(inhibitXY);
    if (failure) setupFailure = failure;
    interlock.finish(!failure);
    if (!interlock.ready()) inhibitXY();
    taskEXIT_CRITICAL();
    Logger::instance()->log("[Driver1Y] setup=%s uart=%s op=%u SGTHRS=20 TCOOLTHRS=1000\r\n",
        interlock.ready() ? "ready" : Driver1Y_FaultName(),
        bus.firstFailure.reason ? bus.firstFailure.reason : "ok", bus.firstFailure.op);
    return interlock.ready();
}
#endif
