#include "MotorGuard.h"
#if LC_SIX_DRIVER_UART
#include "MotorGuardPolicy.h"
#include "MotorUart.h"
#include "SixDriverPolicy.h"
#include "Logger.h"
#include <cstdio>

namespace {
using MotorUart::Bus;
const MotorUart::Pad zPad{GPIOC, 4}, yPad{GPIOD, 11};
const MotorUart::Pad rightPad{GPIOC, 6}, leftPad{GPIOC, 7};
const MotorUart::Pad printPad{GPIOF, 2}, refuelPad{GPIOE, 4};
SixDriver::Gate sixGate;
SixDriver::Counters counters;
uint32_t setupMs, armedTransfers, armedInterrupts;
bool checkoutPassed = false;
MotorGuard::Interlock interlock;
volatile unsigned tripMask = 0;
volatile MotorGuardMove activePath = MOTOR_NO_XY_MOVE;
volatile uint32_t moveSeq, stoppedSeq, stoppedX, stoppedY;
const char *setupFailure = "configuration";

void inhibitHorizontalAndRegulators() {
    GPIOG->BSRR = GPIO_PIN_2; // P
    GPIOF->BSRR = GPIO_PIN_1; // R
    GPIOF->BSRR = GPIO_PIN_15; // Y (M2)
    GPIOG->BSRR = GPIO_PIN_5;  // primary X
    GPIOA->BSRR = GPIO_PIN_0;  // secondary X
    __DSB();
}
bool diagAsserted() { return ((GPIOG->IDR | EXTI->PR) & GPIO_PIN_15) != 0; }

bool installedBridgesDisabled() {
    // X secondary, Z/Y/refuel and X primary/print, respectively. All active low.
    constexpr uint32_t a = GPIO_PIN_0;
    constexpr uint32_t f = GPIO_PIN_14 | GPIO_PIN_15 | GPIO_PIN_1;
    constexpr uint32_t g = GPIO_PIN_5 | GPIO_PIN_2;
    return (GPIOA->IDR & GPIOA->ODR & a) == a &&
           (GPIOF->IDR & GPIOF->ODR & f) == f &&
           (GPIOG->IDR & GPIOG->ODR & g) == g;
}

void observeDiag() {
    // Task, step timer and either EXTI vector may see the same pending pulse.
    const auto saved = __get_PRIMASK();
    __disable_irq();
    const unsigned mask = MotorUart::sources(GPIOE->IDR, GPIOG->IDR, EXTI->PR);
    if (mask) interlock.trip([&] {
        tripMask = mask;
        inhibitHorizontalAndRegulators(); // Z retains holding torque, the step ISR freezes its phase.
    });
    __set_PRIMASK(saved);
}
void portEDiagIrq() {
    const uint32_t pending = EXTI->PR & (GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3);
    observeDiag();
    EXTI->PR = pending;
    __DSB();
}
bool routeReady() {
    constexpr uint32_t pins = GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3 | GPIO_PIN_15;
    return ((SYSCFG->EXTICR[0] >> 4) & 0xfffu) == 0x444u &&
        ((SYSCFG->EXTICR[3] >> 12) & 15u) == 6u &&
        (EXTI->IMR & EXTI->RTSR & pins) == pins && !(EXTI->FTSR & pins) &&
        NVIC_GetEnableIRQ(EXTI1_IRQn) && NVIC_GetEnableIRQ(EXTI2_IRQn) &&
        NVIC_GetEnableIRQ(EXTI3_IRQn) && NVIC_GetEnableIRQ(EXTI15_10_IRQn) &&
        !MotorUart::sources(GPIOE->IDR, GPIOG->IDR, EXTI->PR);
}
const char *configurationGuard(void *) {
    observeDiag();
    return !installedBridgesDisabled() || interlock.faulted() ? "gantry configuration interrupted" : nullptr;
}
}
extern "C" void EXTI2_IRQHandler(void) { portEDiagIrq(); }
extern "C" void EXTI3_IRQHandler(void) { portEDiagIrq(); }
extern "C" void EXTI1_IRQHandler(void) { portEDiagIrq(); }
extern "C" void TIM1_TRG_COM_TIM11_IRQHandler(void) {
    MotorUart::irq();
}

void MotorGuard_Init() {
    GPIO_InitTypeDef gpio{};
    gpio.Pin = GPIO_PIN_11;
    gpio.Mode = GPIO_MODE_INPUT;
    gpio.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOD, &gpio);
    CLEAR_BIT(GPIOD->OTYPER, GPIO_PIN_11);
    gpio.Pin = GPIO_PIN_15;
    gpio.Mode = GPIO_MODE_IT_RISING;
    HAL_GPIO_Init(GPIOG, &gpio);
    GPIO_InitTypeDef native{};
    native.Pin = GPIO_PIN_4 | GPIO_PIN_6 | GPIO_PIN_7;
    native.Mode = GPIO_MODE_INPUT;
    native.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOC, &native);
    CLEAR_BIT(GPIOC->OTYPER, native.Pin);
    native.Pin = GPIO_PIN_2;
    HAL_GPIO_Init(GPIOF, &native);
    CLEAR_BIT(GPIOF->OTYPER, native.Pin);
    native.Pin = GPIO_PIN_4;
    HAL_GPIO_Init(GPIOE, &native);
    CLEAR_BIT(GPIOE->OTYPER, native.Pin);
    gpio.Pin = GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3;
    HAL_NVIC_SetPriority(EXTI1_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(EXTI1_IRQn);
    gpio.Pull = GPIO_PULLDOWN; // Active-high DIAG remains idle while motor power is off.
    HAL_GPIO_Init(GPIOE, &gpio);
    HAL_NVIC_SetPriority(EXTI2_IRQn, 5, 0);
    HAL_NVIC_SetPriority(EXTI3_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(EXTI2_IRQn);
    HAL_NVIC_EnableIRQ(EXTI3_IRQn);
}

void MotorGuard_DiagIRQ() {
    if (__HAL_GPIO_EXTI_GET_IT(GPIO_PIN_15)) {
        observeDiag();
        __HAL_GPIO_EXTI_CLEAR_IT(GPIO_PIN_15);
    }
}

bool MotorGuard_Ready() {
    observeDiag(); // include pending EXTI even when the step timer wins arbitration
    return interlock.ready();
}
bool MotorGuard_Faulted() {
    observeDiag();
    return interlock.faulted();
}
const char *MotorGuard_FaultName() {
    using namespace MotorUart;
    if (tripMask & zDiag) return "Z PE1 DIAG";
    if ((tripMask & (rightDiag | leftDiag)) == (rightDiag | leftDiag)) return "both X DIAG";
    if (tripMask & rightDiag) return "X-right PE2 DIAG";
    if (tripMask & leftDiag) return "X-left PE3 DIAG";
    return tripMask & yDiag ? "Y PG15 DIAG" : setupFailure;
}

void MotorGuard_BeginMoveWitness(MotorGuardMove path, uint32_t seq) {
    taskENTER_CRITICAL();
    activePath = path;
    moveSeq = seq;
    taskEXIT_CRITICAL();
}
void MotorGuard_RecordStoppedEdges(MotorGuardMove path, uint32_t x, uint32_t y) {
    if (path == activePath && moveSeq && !stoppedSeq && interlock.diagTripped()) {
        stoppedX = x;
        stoppedY = y;
        stoppedSeq = moveSeq;
    }
}
void MotorGuard_LogStoppedEdges() {
    if (!stoppedSeq) return;
    Logger::instance()->log("[MotorGuard] stop seq=%lu x=%lu y=%lu mask=%u uart_delta=%lu irq_delta=%lu\r\n",
        (unsigned long)stoppedSeq, (unsigned long)stoppedX, (unsigned long)stoppedY, unsigned(tripMask),
        (unsigned long)(MotorUart::transfers - armedTransfers), (unsigned long)(MotorUart::interrupts - armedInterrupts));
}

// Command task only. Check all six disabled bridges before the first write.
static bool checkout() {
    taskENTER_CRITICAL();
    const bool checking = interlock.begin();
    const bool route = ((SYSCFG->EXTICR[3] >> 8) & 0xffu) == 0x66u &&
        (EXTI->IMR & EXTI->RTSR & GPIO_PIN_15) && !(EXTI->FTSR & GPIO_PIN_15) &&
        NVIC_GetEnableIRQ(EXTI15_10_IRQn);
    if (checking && (!route || diagAsserted() || !routeReady() || !installedBridgesDisabled())) {
        setupFailure = "DIAG route or enabled bridge";
        interlock.finish(false);
    }
    taskEXIT_CRITICAL();
    if (!checking || interlock.faulted()) return false;

    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    Bus bus(yPad, 0, configurationGuard);
    Bus r(rightPad, 0, configurationGuard);
    Bus l(leftPad, 0, configurationGuard);
    Bus z(zPad, 0, configurationGuard);
    Bus print(printPad, 0, configurationGuard);
    Bus refuel(refuelPad, 0, configurationGuard);
    Bus *ports[] = {&z, &bus, &r, &l, &print, &refuel};
    const uint32_t start = HAL_GetTick();
    const char *failure = SixDriver::checkout(ports, counters);
    setupMs = HAL_GetTick() - start;
    if (!failure && (!MotorUart::idle() || configurationGuard(nullptr))) failure = "native bus busy";
    if (failure) Logger::instance()->log("[UART6] socket=%u failure=%s\r\n", counters.socket, failure);
    taskENTER_CRITICAL();
    observeDiag();
    if (failure) setupFailure = failure;
    interlock.finish(!failure);
    if (!interlock.ready()) inhibitHorizontalAndRegulators();
    taskEXIT_CRITICAL();
    Logger::instance()->log("[MotorGuard] setup=%s ms=%lu tx=%lu irq=%lu cycles=%lu\r\n",
        interlock.ready() ? "ready" : MotorGuard_FaultName(), (unsigned long)setupMs,
        (unsigned long)MotorUart::transfers, (unsigned long)MotorUart::interrupts, (unsigned long)MotorUart::irqCycles);
    return interlock.ready();
}

unsigned MotorGuard_TripMask() { return tripMask; }

bool MotorGuard_Verify() {
    if (checkoutPassed && MotorGuard_Ready() &&
        routeReady() && MotorUart::idle() && MotorUart::transfers == armedTransfers &&
        MotorUart::interrupts == armedInterrupts && MotorGuard_Ready()) return true;
    taskENTER_CRITICAL();
    observeDiag();
    if (!interlock.faulted()) {
        setupFailure = "gantry checkout, EXTI or UART idle";
        if (interlock.begin()) interlock.finish(false);
        else interlock.failVerification();
    }
    inhibitHorizontalAndRegulators();
    taskEXIT_CRITICAL();
    return false;
}

bool SixDriver_Begin(bool regulators, bool live) {
    return sixGate.begin(regulators, sixGate.cold() && installedBridgesDisabled() && MotorGuard_Verify(), live);
}
bool SixDriver_Allows(bool regulator) { return sixGate.allows(regulator); }

bool SixDriver_End(bool regulators) {
    const bool active = sixGate.leased(regulators);
    sixGate.close();
    // Never drop Z holding torque during 2019. P/R must be off in either case.
    return active && MotorGuard_Verify() && (regulators ? installedBridgesDisabled() :
        ((GPIOG->ODR & GPIOG->IDR & GPIO_PIN_2) && (GPIOF->ODR & GPIOF->IDR & GPIO_PIN_1)));
}

void SixDriver_Report(char *buffer, unsigned size, bool ok) {
    if (!ok) {
        snprintf(buffer, size, "kind=progress;stage=uart6_failed;last_socket=%u;tx=%u;trip_mask=%u",
                 counters.socket, unsigned(MotorUart::transfers), MotorGuard_TripMask());
        return;
    }
    auto pair = [](unsigned i) { return unsigned((counters.before[i] << 8) | counters.after[i]); };
    snprintf(buffer, size, "kind=progress;stage=uart6_ready;z=%u;y=%u;xr=%u;xl=%u;p=%u;r=%u;"
             "ms=%u;tx=%u;irq=%u;cycles=%u",
             pair(0), pair(1), pair(2), pair(3), pair(4), pair(5), unsigned(setupMs),
             unsigned(armedTransfers), unsigned(armedInterrupts), unsigned(MotorUart::irqCycles));
}

bool MotorGuard_Prepare() {
    // Never reconfigure a live bridge or reset a fault at a command boundary.
    if (!checkoutPassed && checkout()) {
        checkoutPassed = true;
        armedTransfers = MotorUart::transfers;
        armedInterrupts = MotorUart::interrupts;
    }
    return MotorGuard_Verify();
}

bool SixDriver_Application() { return sixGate.application(); }

bool SixDriver_OpenApplication() {
#if LC_LEASED_DRIVERS
    return false;
#else
    if (!sixGate.cold() || !MotorGuard_Prepare()) return false;
    taskENTER_CRITICAL();
    const bool ok = sixGate.openApplication(true, MotorGuard_Ready() && installedBridgesDisabled());
    if (!ok) {
        interlock.failVerification();
        inhibitHorizontalAndRegulators();
    }
    taskEXIT_CRITICAL();
    if (ok) Logger::instance()->log("[MotorGuard] application ready\r\n");
    return ok;
#endif
}

// A regulator start rejection or premature timer stop must also release
// a command task waiting for pressure readiness. Preserve the first fault.
static void pressureHardwareFault(const char* reason) {
    taskENTER_CRITICAL();
    if (sixGate.application() && interlock.ready()) {
        setupFailure = reason;
        interlock.failVerification();
        inhibitHorizontalAndRegulators();
    }
    taskEXIT_CRITICAL();
}

void MotorGuard_RegulatorFault() { pressureHardwareFault("regulator drive"); }
void MotorGuard_ValveTimerFault() { pressureHardwareFault("dispense timer"); }

void SixDriver_DisableApplication() {
    taskENTER_CRITICAL();
    if (sixGate.application()) {
        observeDiag();
        sixGate.disableApplication();
        if (!installedBridgesDisabled() || !interlock.disarm()) {
            interlock.failVerification();
            inhibitHorizontalAndRegulators();
        }
        checkoutPassed = false;
    }
    taskEXIT_CRITICAL();
}
#endif
