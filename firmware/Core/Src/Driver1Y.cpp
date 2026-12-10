#include "Driver1Y.h"
#if LC_DRIVER1_Y
#include "Driver1YPolicy.h"
#include "Driver1FrameStop.h"
#include "Driver1Search.h"
#include <cstring>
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
Driver1Y::Search search;
volatile uint32_t activeEdges, speedSample;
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
    if (search.owned) return;
    search.eligible = (nonce >> 16) == 0x5a75u && !frame.used;
    frameSession = (nonce >> 24) == 0x59u;
    if (!frameSession && !search.eligible) return;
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
    const bool recipe = (frameSession && frame.nextSetup == 7 && moveSeq == 6) ||
        (search.owned && !search.canceled && !search.free && moveSeq == search.measure() && ty == -1960);
    const bool armed = frame.arm(x, y, tx, ty, peak, recipe && homed && shared.sent() &&
        interlock.ready() && activePath == DRIVER1_COORD_XY, HAL_GetTick());
    taskEXIT_CRITICAL();
    return armed;
}
bool Driver1Y_FrameSpeedAllowed(uint32_t peak) {
    if (search.owned && !search.canceled && search.free && moveSeq >= search.measure() &&
        moveSeq <= search.last()) return peak <= 40000;
    return (!frameSession && !search.owned) || peak <= Driver1Y::FrameStop::rate;
}
static void failFrame(const char *why) {
    if (!frameFailure) frameFailure = why;
    inhibitXY();
    interlock.failSharedSetup();
}
bool Driver1Y_FrameTick(uint32_t edges, bool ySwitch, bool xSwitch) {
    if (!frame.active) return false;
    activeEdges = edges;
    const char *why = search.owned && edges >= 2700 && !speedSample ? "unverified search speed" :
        frame.beforeEdge(edges, ySwitch, xSwitch, HAL_GetTick());
    if (why) failFrame(why);
    return true;
}
void Driver1Y_EndFrame() {
    if (!frame.active) return;
    if (interlock.ready()) failFrame("interrupted frame pull");
    frame.active = false;
}
void Driver1Y_CancelFrameSession() {
    search.eligible = false;
    if (search.owned) {
        search.canceled = true;
        failFrame("search canceled");
    }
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
    if (path == activePath && moveSeq && !stoppedSeq && (interlock.diagTripped() ||
        (search.owned && frame.used && frameFailure))) {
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
        Logger::instance()->log("[Driver1Y] %s timer-stop seq=%lu x=%lu y=%lu\r\n",
            interlock.diagTripped() ? "PG15" : "guard",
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

bool Driver1Y_SearchOwned() { return search.owned; }
void Driver1Y_ClaimSearch(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
    search.claim(seq, op, a, b, c);
}
bool Driver1Y_SearchMarker(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
    return search.marker(seq, op, a, b, c);
}
bool Driver1Y_SearchRetired(uint32_t completed, uint32_t retired, bool fault) {
    const bool cutoff = frame.used && frame.crossed && !interlock.diagTripped() && frameFailure &&
        !strcmp(frameFailure, "no DIAG at edge cap") && stoppedY == frame.crossed + frame.gap + frame.margin;
    return search.retired(completed, retired, fault, stoppedSeq, frame.used && interlock.diagTripped() && !frameFailure, cutoff);
}
bool Driver1Y_SearchAdmits(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c, uint32_t completed) {
    return search.allowed(seq, op, a, b, c) &&
        (completed+1 == seq || (!search.free && seq == search.last() && completed+2 == seq));
}
static bool setSearchThreshold(uint32_t threshold) {
    using Reg = Socket6::WriteReg;
    Line line;
    Socket6::Uart<Line> bus(line, SystemCoreClock / (19200u * 4));
    uint32_t before, count;
    return !search.canceled && Driver1Y_Ready() && bus.read(2, before) && before <= 255 &&
        bus.writeRegister(Reg::CoolThreshold, 0) && bus.read(2, count) && count == uint8_t(before+1) &&
        bus.writeRegister(Reg::StallThreshold, threshold) && bus.read(2, count) && count == uint8_t(before+2) &&
        bus.writeRegister(Reg::CoolThreshold, threshold ? 1000 : 0) &&
        bus.read(2, count) && count == uint8_t(before+3) && !search.canceled && Driver1Y_Ready();
}
bool Driver1Y_SearchBegin(uint32_t seq, uint32_t selector, uint32_t completed, uint32_t retired, bool gantryFault) {
    taskENTER_CRITICAL();
    const bool atSwitch = GPIOG->IDR & GPIO_PIN_9;
    const bool ok = search.marker(seq, 0xfa, 1, 0, selector) && !diagAsserted() &&
        Driver1Y_SearchRetired(completed, retired, gantryFault || Driver1Y_Faulted()) &&
        !(GPIOG->IDR & GPIO_PIN_6) && atSwitch == (search.number && !search.free && frame.crossed != 0);
    if (ok) {
        inhibitXY();
        search.begin(seq, selector);
        frame = {}; frameFailure = nullptr; stoppedSeq = 0; activeEdges = speedSample = 0;
        interlock.startVerifiedTrial();
    }
    taskEXIT_CRITICAL();
    if (!ok || !installedBridgesDisabled() || !Driver1Y_Prepare() || !setSearchThreshold(0)) {
        Driver1Y_CancelFrameSession();
        return false;
    }
    if (!shared.sent()) Driver1Y_PrepareShared();
    if (!shared.sent() || search.canceled || !Driver1Y_Ready()) return false;
    Logger::instance()->log("[YSearch] trial=%lu seq=%lu threshold=%lu free=%u release=%u\r\n",
        (unsigned long)search.number, (unsigned long)seq, (unsigned long)search.threshold,
        unsigned(search.free), unsigned(search.release));
    return true;
}
bool Driver1Y_SearchDispatch(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
    if (!search.owned) return true;
    if (!search.allowed(seq, op, a, b, c)) return false;
    if ((seq == search.firstHome() || seq == search.measure()) &&
        ((GPIOG->IDR & (GPIO_PIN_6 | GPIO_PIN_9)) || diagAsserted())) return false;
    if (seq == search.measure()) {
        if (!setSearchThreshold(search.threshold)) return false;
        Logger::instance()->log("[YSearch] armed seq=%lu SGTHRS=%lu TCOOLTHRS=1000\r\n",
            (unsigned long)seq, (unsigned long)search.threshold);
    }
    return !search.canceled;
}
void Driver1Y_SampleSpeed() {
    if (!search.owned || !frame.active || speedSample || activeEdges < 900 || activeEdges > 2400) return;
    Line line;
    Socket6::Uart<Line> bus(line, SystemCoreClock / (19200u * 4));
    uint32_t step, status;
    if (!bus.read(0x12, step) || !step || step > 1000 || !bus.read(0x6f, status) ||
        !(status & (1u << 30)) || (status & 0xf3fu) || !Driver1Y_Ready()) {
        failFrame("unverified search speed");
        return;
    }
    speedSample = step;
    Logger::instance()->log("[YSearch] speed seq=%lu TSTEP=%lu stealth=1\r\n",
        (unsigned long)moveSeq, (unsigned long)step);
}
#endif
