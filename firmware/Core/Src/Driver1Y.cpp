#include "Driver1Y.h"
#if LC_DRIVER1_Y
#include "Driver1YPolicy.h"
#include "Driver1FrameStop.h"
#include "CrashLog.h"
#include "TmcFrameTimer.h"
#include "TMC2208Driver.h"
#include "Logger.h"

namespace {
struct Driver1Pad {
    static constexpr unsigned bit = 11;
    static GPIO_TypeDef *port() { return GPIOD; }
};
using Line = TmcFrameTimer::Line<Driver1Pad>;
Driver1Y::Interlock interlock;
Driver1Y::SharedDriverSetup shared;
Driver1Y::FrameStop frame;
volatile bool frameSession = false;
const char *volatile frameFailure = nullptr;
volatile Driver1Move activePath = DRIVER1_NO_TRIAL_MOVE;
volatile uint32_t moveSeq, stoppedSeq, stoppedX, stoppedY;
const char *setupFailure = "configuration";

void inhibitXY() {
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
    if (frameFailure) return frameFailure;
    return interlock.diagTripped() ? "PG15 DIAG" : setupFailure;
}

bool Driver1Y_SharedReady() { return shared.sent(); }
void Driver1Y_FrameHello(uint32_t nonce) {
    frameSession = (nonce >> 24) == 0x59u;
    if (!frameSession) return;
    frame.nextSetup = 1;
    CrashLogSnapshot snapshot{};
    CrashLog_GetSnapshot(&snapshot);
    const uint32_t pins = GPIOG->IDR;
    unsigned inputs = ((pins >> 6) & 1u) | (((pins >> 9) & 1u) << 1) | (((pins >> 15) & 1u) << 2);
    Logger::instance()->log("[YFrame] hello=%lu boot=%lu inputs=%u\r\n",
        (unsigned long)nonce, (unsigned long)snapshot.bootCount, inputs);
}
void Driver1Y_FrameCommand(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
    if (frameSession) frame.observe(seq, op, a, b, c);
}
bool Driver1Y_ArmFrame(int32_t x, int32_t y, int32_t tx, int32_t ty, uint32_t peak, bool homed) {
    taskENTER_CRITICAL();
    const bool armed = frame.arm(x, y, tx, ty, peak, frameSession && frame.nextSetup == 7 && homed && shared.sent() &&
        interlock.ready() && activePath == DRIVER1_COORD_XY && moveSeq == 6, HAL_GetTick());
    taskEXIT_CRITICAL();
    return armed;
}
bool Driver1Y_FrameSpeedAllowed(uint32_t peak) {
    return !frameSession || peak <= Driver1Y::FrameStop::rate;
}
static void failFrame(const char *why) {
    if (!frameFailure) frameFailure = why;
    inhibitXY();
    interlock.failSharedSetup();
}
bool Driver1Y_FrameTick(uint32_t edges, bool ySwitch, bool xSwitch) {
    if (!frame.active) return false;
    const char *why = frame.beforeEdge(edges, ySwitch, xSwitch, HAL_GetTick());
    if (why) failFrame(why);
    return true;
}
void Driver1Y_EndFrame() {
    if (!frame.active) return;
    if (interlock.ready()) failFrame("interrupted frame pull");
    frame.active = false;
}
void Driver1Y_CancelFrameSession() {
    frameSession = false;
    Driver1Y_EndFrame();
}
bool Driver1Y_SharedSending() { return shared.sending(); }

void Driver1Y_BeginMoveWitness(Driver1Move path, uint32_t seq) {
    taskENTER_CRITICAL();
    activePath = path;
    moveSeq = seq;
    taskEXIT_CRITICAL();
    if (path != DRIVER1_NO_TRIAL_MOVE) {
        Logger::instance()->log("[Driver1Y] dispatch=%s seq=%lu\r\n",
            path == DRIVER1_DIRECT_Y ? "y" : "xy", (unsigned long)seq);
    }
}

void Driver1Y_RecordStoppedEdges(Driver1Move path, uint32_t x, uint32_t y) {
    // Single terminal snapshot. No UART or formatting in either timer IRQ.
    if (path == activePath && moveSeq && !stoppedSeq && interlock.diagTripped()) {
        stoppedX = x;
        stoppedY = y;
        stoppedSeq = moveSeq;
    }
}

void Driver1Y_LogStoppedEdges() {
    if (frame.used) {
        Logger::instance()->log("[YFrame] crossing=%lu gap=%lu peak=2000 margin=%lu\r\n",
             (unsigned long)frame.crossed, (unsigned long)frame.gap, (unsigned long)frame.margin);
    }
    if (stoppedSeq) {
        Logger::instance()->log("[Driver1Y] PG15 timer-stop seq=%lu x=%lu y=%lu\r\n",
            (unsigned long)stoppedSeq, (unsigned long)stoppedX, (unsigned long)stoppedY);
    }
}

void Driver1Y_PrepareShared() {
    const bool sent = shared.apply(TMC2208Driver::instance(), [] {
        return Driver1Y_Ready() && installedBridgesDisabled();
    });
    if (!sent) {
        taskENTER_CRITICAL();
        setupFailure = "shared TMC2208 setup";
        interlock.failSharedSetup();
        inhibitXY();
        taskEXIT_CRITICAL();
    }
    Logger::instance()->log("[Driver1Y] shared2208=%s\r\n", sent ? "transmitted" : "failed");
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
