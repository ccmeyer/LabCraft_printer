#include "Driver1Y.h"
#if LC_DRIVER1_Y
#include "Driver1YPolicy.h"
#include "Driver1FrameStop.h"
#include "Driver1Search.h"
#include "Driver1Measurement.h"
#include <cstring>
#include <utility>
#include "CrashLog.h"
#include "GantryUart.h"
#if LC_SIX_DRIVER_UART
#include "SixDriverPolicy.h"
#include <cstdio>
#endif
#include "TMC2208Driver.h"
#include "Logger.h"
#if LC_Z_PROOF
#include "ZStallGuardProof.h"
#endif
#if LC_DUAL_X
#include "DualXQualification.h"
#include "WatchdogSupervisor.h"
#endif

namespace {
using GantryUart::Bus;
const GantryUart::Pad yPad{GPIOD, 11};
#if LC_Z_PROOF || LC_GANTRY_UART
const GantryUart::Pad zPad{GPIOC, 4};
#endif
#if LC_SIX_DRIVER_UART
SixDriver::Gate sixGate;
SixDriver::Counters counters;
uint32_t setupMs;
#endif
Driver1Y::Interlock interlock;
Driver1Y::SharedDriverSetup shared;
Driver1Y::FrameStop frame;
Driver1Y::Search search;
Driver1Y::Measurement measurement;
volatile uint32_t activeEdges, speedSample;
volatile bool frameSession = false;
const char *volatile frameFailure = nullptr;
volatile Driver1Move activePath = DRIVER1_NO_TRIAL_MOVE;
volatile uint32_t moveSeq, stoppedSeq, stoppedX, stoppedY;
bool measuringDiagonal() {
    return search.owned && !search.canceled && search.number && moveSeq == search.measure();
}
const char *setupFailure = "configuration";

void inhibitXY() {
#if LC_SIX_DRIVER_UART
    GPIOG->BSRR = GPIO_PIN_2; // P
    GPIOF->BSRR = GPIO_PIN_1; // R
#endif
    GPIOF->BSRR = GPIO_PIN_15; // Y (M2)
    GPIOG->BSRR = GPIO_PIN_5;  // primary X
    GPIOA->BSRR = GPIO_PIN_0;  // secondary X
    __DSB();
    if (measuringDiagonal()) measurement.stop(DWT->CYCCNT);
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

#if LC_DUAL_X
namespace {
#if LC_GANTRY_UART
const GantryUart::Pad rightPad{GPIOC, 6}, leftPad{GPIOC, 7};
constexpr uint8_t leftAddress = 0;
uint32_t armedTransfers = 0, armedInterrupts = 0;
GantryUart::Counts verified{};
#else
const GantryUart::Pad rightPad{GPIOD, 3}, leftPad{GPIOE, 6};
constexpr uint8_t leftAddress = 1;
#endif
volatile unsigned xTrip = 0;
volatile bool conflictingSearchFault = false;
DualX::Identity identity;
constexpr uint16_t xSearchHello = 0x5853;

bool checkoutPassed = false, proofUsed = false;
#if LC_GANTRY_STALLGUARD
volatile unsigned tripMask = 0;
#endif

void observeXDiag() {
    // Task, step timer and either EXTI vector may see the same pending pulse.
    const auto saved = __get_PRIMASK();
    __disable_irq();
#if LC_GANTRY_STALLGUARD
    const unsigned mask = GantryUart::sources(GPIOE->IDR, GPIOG->IDR, EXTI->PR);
    if (mask) interlock.trip([&] {
        tripMask = mask;
        xTrip = mask & (DualX::right | DualX::left);
        inhibitXY(); // Z retains holding torque, the step ISR freezes its phase.
    });
#else
    const unsigned mask = DualX::sources(GPIOE->IDR, EXTI->PR);
    if (mask) interlock.trip([&] { xTrip = mask; inhibitXY(); });
#endif
    __set_PRIMASK(saved);
}
void xDiagIrq() {
    const uint32_t pending = EXTI->PR & (GPIO_PIN_2 | GPIO_PIN_3
#if LC_GANTRY_STALLGUARD
        | GPIO_PIN_1
#endif
    );
    observeXDiag();
    EXTI->PR = pending;
    __DSB();
}
bool xRouteReady() {
#if LC_GANTRY_STALLGUARD
    constexpr uint32_t pins = GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3 | GPIO_PIN_15;
    return ((SYSCFG->EXTICR[0] >> 4) & 0xfffu) == 0x444u &&
        ((SYSCFG->EXTICR[3] >> 12) & 15u) == 6u &&
        (EXTI->IMR & EXTI->RTSR & pins) == pins && !(EXTI->FTSR & pins) &&
        NVIC_GetEnableIRQ(EXTI1_IRQn) && NVIC_GetEnableIRQ(EXTI2_IRQn) &&
        NVIC_GetEnableIRQ(EXTI3_IRQn) && NVIC_GetEnableIRQ(EXTI15_10_IRQn) &&
        !GantryUart::sources(GPIOE->IDR, GPIOG->IDR, EXTI->PR);
#else
    constexpr uint32_t pins = GPIO_PIN_2 | GPIO_PIN_3;
    return ((SYSCFG->EXTICR[0] >> 8) & 255u) == 0x44u &&
        (EXTI->IMR & EXTI->RTSR & pins) == pins && !(EXTI->FTSR & pins) &&
        NVIC_GetEnableIRQ(EXTI2_IRQn) && NVIC_GetEnableIRQ(EXTI3_IRQn) &&
        !DualX::sources(GPIOE->IDR, EXTI->PR);
#endif
}
const char *configurationGuard(void *) {
    observeXDiag();
    return !installedBridgesDisabled() || interlock.faulted() ? "gantry configuration interrupted" : nullptr;
}
}
extern "C" void EXTI2_IRQHandler(void) { xDiagIrq(); }
extern "C" void EXTI3_IRQHandler(void) { xDiagIrq(); }
#if LC_GANTRY_STALLGUARD
extern "C" void EXTI1_IRQHandler(void) { xDiagIrq(); }
#endif
#endif
#if LC_Z_PROOF
namespace {
ZStallGuard::Proof zProof;
bool zSignal() { return ((GPIOE->IDR | EXTI->PR) & GPIO_PIN_1) != 0; }
bool zHolding() { return !((GPIOF->ODR | GPIOF->IDR) & GPIO_PIN_14); }
bool zIdleFixture() {
    return !(GPIOG->IDR & GPIO_PIN_10) && !(TIM10->CR1 & TIM_CR1_CEN) &&
        ((SYSCFG->EXTICR[0] >> 4) & 15u) == 4u && NVIC_GetEnableIRQ(EXTI1_IRQn) &&
        (EXTI->IMR & EXTI->RTSR & GPIO_PIN_1) && !(EXTI->FTSR & GPIO_PIN_1);
}
}
extern "C" void EXTI1_IRQHandler(void) {
    if (EXTI->PR & GPIO_PIN_1) {
        zProof.observe(true);
        EXTI->PR = GPIO_PIN_1;
        __DSB();
    }
}
bool ZProof_Configure(bool sensitive) {
    using Phase = ZStallGuard::Phase;
    if (zProof.phase != (sensitive ? Phase::Holding : Phase::Cold) ||
        !zIdleFixture() || zSignal() || (sensitive ? !zHolding() || zProof.edges != ZStallGuard::travel :
                                                       !installedBridgesDisabled())) {
        zProof.fail();
        return false;
    }
    if (!sensitive) zProof.phase = Phase::Out;
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    Bus bus(zPad, 0, [](void *ctx) -> const char * {
        return zProof.phase == Phase::Fault || zSignal() || !zIdleFixture() ||
            (*static_cast<bool *>(ctx) ? !zHolding() : !installedBridgesDisabled()) ? "Z fixture" : nullptr;
    }, &sensitive);
    uint32_t before = 0, after = 0;
    bool ok = bus.read(2, before) && before < 256;
    if (ok && sensitive) {
        using Reg = Socket6::WriteReg;
        ok = bus.writeRegister(Reg::StallThreshold, 255) && bus.read(2, after) && after == uint8_t(before+1) &&
             bus.writeRegister(Reg::CoolThreshold, 1000);
    } else if (ok) {
        ok = Driver1Y::configure(bus, 0, 0, false) == nullptr;
    }
    ok = ok && bus.read(2, after) && after == uint8_t(before + (sensitive ? 2 : 6)) && !bus.service();
    taskENTER_CRITICAL();
    zProof.observe(zSignal());
    ok = ok && zProof.phase != Phase::Fault;
    if (!ok) zProof.fail();
    else if (sensitive) zProof.phase = Phase::Armed;
    taskEXIT_CRITICAL();
    Logger::instance()->log("[ZProof] config=%s ok=%u ifcnt=%lu,%lu\r\n",
        sensitive ? "sensitive" : "control", unsigned(ok), (unsigned long)before, (unsigned long)after);
    return ok;
}
bool ZProof_Move(uint32_t seq, unsigned dir, uint32_t distance, uint32_t rate) {
    taskENTER_CRITICAL();
    zProof.observe(zSignal());
    const bool ok = zProof.start(seq, dir, distance, rate);
    taskEXIT_CRITICAL();
    return ok;
}
bool ZProof_Ready() { return zProof.seq && zProof.phase != ZStallGuard::Phase::Fault; }
void ZProof_Abort() {
    zProof.observe(zSignal());
    zProof.fail();
}
bool ZProof_ConsumeStart(bool direction, uint32_t distance, uint32_t rate) {
    taskENTER_CRITICAL();
    zProof.observe(zSignal());
    const bool ok = zProof.consumeStart(direction, distance, rate);
    taskEXIT_CRITICAL();
    return ok;
}
bool ZProof_Edge() {
    const auto mask = __get_PRIMASK();
    __disable_irq();
    if ((GPIOG->IDR & GPIO_PIN_10) || !zHolding()) zProof.fail();
    const bool emitted = zProof.edge(zSignal(), [] { HAL_GPIO_TogglePin(GPIOF, GPIO_PIN_13); });
    __set_PRIMASK(mask);
    return emitted;
}
void ZProof_LogStop() {
    Logger::instance()->log("[ZProof] stop seq=%lu edges=%lu holding=%u\r\n",
        (unsigned long)zProof.seq, (unsigned long)zProof.edges, unsigned(zHolding()));
}
#endif
extern "C" void TIM1_TRG_COM_TIM11_IRQHandler(void) {
    GantryUart::irq();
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
#if LC_GANTRY_UART
    GPIO_InitTypeDef native{};
    native.Pin = GPIO_PIN_4 | GPIO_PIN_6 | GPIO_PIN_7;
    native.Mode = GPIO_MODE_INPUT;
    native.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOC, &native);
    CLEAR_BIT(GPIOC->OTYPER, native.Pin);
#if LC_SIX_DRIVER_UART
    native.Pin = GPIO_PIN_2;
    HAL_GPIO_Init(GPIOF, &native);
    CLEAR_BIT(GPIOF->OTYPER, native.Pin);
    native.Pin = GPIO_PIN_4;
    HAL_GPIO_Init(GPIOE, &native);
    CLEAR_BIT(GPIOE->OTYPER, native.Pin);
#endif
#endif
#if LC_Z_PROOF
    gpio.Pin = GPIO_PIN_1;
    gpio.Pull = GPIO_PULLDOWN;
    HAL_GPIO_Init(GPIOE, &gpio);
    HAL_NVIC_SetPriority(EXTI1_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(EXTI1_IRQn);
    gpio.Pin = GPIO_PIN_4;
    gpio.Mode = GPIO_MODE_INPUT;
    gpio.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOC, &gpio);
    CLEAR_BIT(GPIOC->OTYPER, GPIO_PIN_4);
#endif
#if LC_DUAL_X
    gpio.Pin = GPIO_PIN_2 | GPIO_PIN_3;
#if LC_GANTRY_STALLGUARD
    gpio.Pin |= GPIO_PIN_1;
    HAL_NVIC_SetPriority(EXTI1_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(EXTI1_IRQn);
#endif
    gpio.Pull = GPIO_PULLDOWN; // Active-high DIAG remains idle while motor power is off.
    HAL_GPIO_Init(GPIOE, &gpio);
    HAL_NVIC_SetPriority(EXTI2_IRQn, 5, 0);
    HAL_NVIC_SetPriority(EXTI3_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(EXTI2_IRQn);
    HAL_NVIC_EnableIRQ(EXTI3_IRQn);
#endif
}

void Driver1Y_DiagIRQ() {
    if (__HAL_GPIO_EXTI_GET_IT(GPIO_PIN_15)) {
#if LC_DUAL_X
        if (search.owned && search.xAxis) conflictingSearchFault = true;
#endif
#if LC_GANTRY_STALLGUARD
        observeXDiag();
#else
        interlock.trip(inhibitXY);
#endif
        __HAL_GPIO_EXTI_CLEAR_IT(GPIO_PIN_15);
    }
}
bool Driver1Y_Ready() {
#if LC_DUAL_X
    observeXDiag();
#endif
    // A pending EXTI and an update timer can have the same NVIC priority.
    // Cover either dispatch order, including a pulse that is already low.
#if !LC_GANTRY_STALLGUARD
    if (interlock.ready() && diagAsserted()) interlock.trip(inhibitXY);
#endif
    return interlock.ready();
}
bool Driver1Y_Faulted() {
#if LC_Z_PROOF
    zProof.observe(zSignal());
    if (zProof.phase == ZStallGuard::Phase::Fault) return true;
#endif
    (void)Driver1Y_Ready(); // observe an edge pending delivery at a queue boundary
    return interlock.faulted();
}
const char *Driver1Y_FaultName() {
#if LC_GANTRY_STALLGUARD
    if (tripMask & GantryUart::zDiag) return "Z PE1 DIAG";
#endif
#if LC_Z_PROOF
    if (zProof.phase == ZStallGuard::Phase::Fault) return zProof.diag ? "Z PE1 DIAG" : "Z proof setup";
#endif
#if LC_DUAL_X
    if (conflictingSearchFault) return "unexpected Y DIAG in X search";
    if (search.xAxis && frameFailure) return frameFailure;
    if (xTrip) return DualX::sourceName(xTrip);
#endif
    if (frameFailure) return frameFailure;
    return interlock.diagTripped() ? "PG15 DIAG" : setupFailure;
}

bool Driver1Y_SharedReady() {
#if LC_SIX_DRIVER_UART
    return interlock.ready(); // All six were verified by one checkout.
#else
    return shared.sent();
#endif
}
void Driver1Y_FrameHello(uint32_t nonce) {
#if LC_Z_PROOF
    if ((nonce >> 16) == 0x5a51u) {
        CrashLogSnapshot boot{};
        CrashLog_GetSnapshot(&boot);
        Logger::instance()->log("[ZFixture] hello=%lu boot=%lu inputs=%u\r\n", (unsigned long)nonce,
            (unsigned long)boot.bootCount, unsigned(!zIdleFixture() || zSignal() || !installedBridgesDisabled()));
        return;
    }
#endif
#if LC_DUAL_X
    if (search.owned) return;
#if LC_GANTRY_UART
    // The first native harness qualification admits only the free-space proof.
    search.eligible = false;
#else
    search.eligible = !proofUsed && !checkoutPassed && (nonce >> 16) == xSearchHello;
#endif
    search.xAxis = search.eligible;
    if (!search.eligible && (nonce >> 16) != 0x5851u) return;
    CrashLogSnapshot boot{};
    CrashLog_GetSnapshot(&boot);
    const uint32_t g = GPIOG->IDR;
    const unsigned xInputs = ((g >> 6) & 1u) | (((g >> 9) & 1u) << 1) |
        (((g >> 15) & 1u) << 2) | (DualX::sources(GPIOE->IDR, EXTI->PR) << 3);
    Logger::instance()->log("[XFixture] hello=%lu boot=%lu inputs=%u\r\n",
        (unsigned long)nonce, (unsigned long)boot.bootCount, xInputs);
    return;
#endif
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
#if LC_DUAL_X
    if (search.xAxis) { std::swap(x, y); std::swap(tx, ty); }
#endif
    const bool recipe = (frameSession && frame.nextSetup == 7 && moveSeq == 6) ||
        (search.owned && !search.canceled && !search.free && moveSeq == search.measure() && ty == search.contactTarget());
    // The exclusive search admits these two rates via its numbered recipe.
    if (search.owned && peak != search.rate()) { taskEXIT_CRITICAL(); return false; }
    const bool armed = frame.arm(x, y, tx, ty, peak, recipe && homed && shared.sent() &&
        interlock.ready() && activePath == DRIVER1_COORD_XY, HAL_GetTick(), search.owned ? search.rate() : Driver1Y::FrameStop::rate);
    taskEXIT_CRITICAL();
    return armed;
}
bool Driver1Y_FrameSpeedAllowed(uint32_t peak) {
    if (measuringDiagonal()) return peak == search.rate();
    if (search.owned && !search.canceled && search.free && moveSeq >= search.measure()+3 &&
        moveSeq <= search.last()) return peak <= 40000;
    return (!frameSession && !search.owned) || peak <= Driver1Y::FrameStop::rate;
}
static void failFrame(const char *why) {
    if (!frameFailure) frameFailure = why;
    inhibitXY();
    interlock.failSharedSetup();
}
bool Driver1Y_FrameTick(uint32_t edges, bool ySwitch, bool xSwitch) {
    if (measuringDiagonal() && (search.free || frame.active)) {
        if (measurement.stopped) return !search.free;
        activeEdges = edges;
        const char *why = measurement.tick(edges, DWT->CYCCNT, search.rate(), search.free,
            GPIOG->IDR & (search.xAxis ? GPIO_PIN_6 : GPIO_PIN_9), ySwitch, xSwitch, speedSample != 0);
        if (!search.free) frame.crossed = measurement.confirmed;
        if (!why && !search.free && HAL_GetTick()-frame.started >= 4000) why = "frame pull timeout";
        if (why) failFrame(why);
        return !search.free;
    }
    if (!frame.active) return false;
    const char *why = frame.beforeEdge(edges, ySwitch, xSwitch, HAL_GetTick());
    if (why) failFrame(why);
    return true;
}
void Driver1Y_FrameEdgeEmitted(uint32_t yEdges, uint32_t cycles) {
    if (search.owned && frame.active) measurement.emitted(yEdges, cycles);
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
            path == DRIVER1_DIRECT_Y ? "y" : path == DRIVER_DIRECT_X ? "x" : "xy", (unsigned long)seq);
    }
}

void Driver1Y_RecordStoppedEdges(Driver1Move path, uint32_t x, uint32_t y) {
    // Single terminal snapshot. No UART or formatting in either timer IRQ.
    if (path == activePath && moveSeq && !stoppedSeq && (interlock.diagTripped() ||
        (search.owned && frame.used && frameFailure))) {
        stoppedX = x;
        stoppedY = y;
        if (search.owned && interlock.diagTripped() && !frameFailure && search.freeMove(moveSeq))
            search.freeStop = moveSeq;
        if (measuringDiagonal() && !search.free && !search.fast) {
#if LC_DUAL_X
            const bool hit = search.xAxis ? xTrip && DualX::ContactWindow::protectedStop(measurement, x) :
                                            measurement.promptHit(y, search.rate());
#else
            const bool hit = measurement.promptHit(y, search.rate());
#endif
            if (interlock.diagTripped() && !frameFailure && hit) ++search.slowHits;
            else search.slowHits = 0;
        }
        stoppedSeq = moveSeq;
    }
}

void Driver1Y_LogStoppedEdges() {
    if (search.owned && frame.used) {
        Logger::instance()->log("[%cTiming] seq=%lu raw=%lu confirmed=%lu hz=%lu switch_us=%lu contact_us=%lu\r\n", search.xAxis ? 'X' : 'Y',
            (unsigned long)moveSeq, (unsigned long)measurement.raw, (unsigned long)measurement.confirmed,
            (unsigned long)measurement.actualHz,
            (unsigned long)(measurement.raw ? measurement.us(measurement.rawTick,measurement.stopTick) : UINT32_MAX),
            (unsigned long)(measurement.reachedContact ? measurement.us(measurement.contactTick,measurement.stopTick) : UINT32_MAX));
    } else if (frame.used) {
        Logger::instance()->log("[YFrame] crossing=%lu gap=%lu peak=2000 margin=%lu\r\n",
             (unsigned long)frame.crossed, (unsigned long)frame.gap, (unsigned long)frame.margin);
    }
    if (stoppedSeq) {
#if LC_GANTRY_UART
        Logger::instance()->log("[GantryUART] motion transfers=%lu irq=%lu idle=%u\r\n",
            (unsigned long)(GantryUart::transfers - armedTransfers),
            (unsigned long)(GantryUart::interrupts - armedInterrupts), unsigned(GantryUart::idle()));
#endif
#if LC_DUAL_X
        Logger::instance()->log("[DualX] inhibited xr=%u xl=%u y=%u\r\n",
            unsigned(bool(GPIOG->IDR & GPIOG->ODR & GPIO_PIN_5)),
            unsigned(bool(GPIOA->IDR & GPIOA->ODR & GPIO_PIN_0)),
            unsigned(bool(GPIOF->IDR & GPIOF->ODR & GPIO_PIN_15)));
#endif
        Logger::instance()->log("[Driver1Y] %s timer-stop seq=%lu x=%lu y=%lu\r\n",
#if LC_DUAL_X
            xTrip ? DualX::sourceName(xTrip) :
#endif
            interlock.diagTripped() ? "PG15" : "guard",
            (unsigned long)stoppedSeq, (unsigned long)stoppedX, (unsigned long)stoppedY);
    }
}

void Driver1Y_PrepareShared() {
#if !LC_SIX_DRIVER_UART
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
#endif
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
    if (checking && (!route || diagAsserted()
#if LC_DUAL_X
        || !xRouteReady() || !installedBridgesDisabled()
#endif
        )) {
        setupFailure = "PG15 route/idle";
        interlock.finish(false);
    }
    taskEXIT_CRITICAL();
    if (!checking || interlock.faulted()) return false;

    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
#if LC_DUAL_X
    Bus bus(yPad, 0, configurationGuard);
    Bus r(rightPad, 0, configurationGuard);
    Bus l(leftPad, leftAddress, configurationGuard);
#else
    Bus bus(yPad, 0, [](void *) -> const char * {
        return interlock.faulted() ? "DIAG while configuring" : nullptr;
    });
#endif
#if LC_GANTRY_UART
    Bus z(zPad, 0, configurationGuard);
#if LC_SIX_DRIVER_UART
    Bus print({GPIOF, 2}, 0, configurationGuard);
    Bus refuel({GPIOE, 4}, 0, configurationGuard);
    Bus *ports[] = {&z, &bus, &r, &l, &print, &refuel};
    const uint32_t start = HAL_GetTick();
    const char *failure = SixDriver::checkout(ports, counters);
    setupMs = HAL_GetTick() - start;
    if (!failure && (!GantryUart::idle() || configurationGuard(nullptr))) failure = "native bus busy";
    if (failure) Logger::instance()->log("[UART6] socket=%u failure=%s\r\n", counters.socket, failure);
#else
    GantryUart::Counts before{};
    const uint32_t start = HAL_GetTick();
    const char *failure = GantryUart::checkout(z, bus, r, l, before, verified, identity
#if LC_GANTRY_STALLGUARD
        , GantryUart::motion
#endif
    );
    if (!failure && (!GantryUart::idle() || configurationGuard(nullptr))) failure = "native bus busy";
    Logger::instance()->log("[GantryUART] ms=%lu transfers=%lu irq=%lu cycles=%lu idle=%u\r\n",
        (unsigned long)(HAL_GetTick() - start), (unsigned long)GantryUart::transfers,
        (unsigned long)GantryUart::interrupts, (unsigned long)GantryUart::irqCycles, unsigned(GantryUart::idle()));
    Logger::instance()->log("[GantryUART] Z,Y,XR,XL=%lu,%lu,%lu,%lu/%lu,%lu,%lu,%lu\r\n",
        (unsigned long)before.z, (unsigned long)before.y, (unsigned long)before.right, (unsigned long)before.left,
        (unsigned long)verified.z, (unsigned long)verified.y, (unsigned long)verified.right, (unsigned long)verified.left);
#endif
#else
    const char *failure = Driver1Y::configure(bus);
#if LC_DUAL_X
    if (!failure) {
        const uint8_t initial = search.owned ? 0 : 20;
        failure = DualX::configurePair(r, l, identity, initial, initial, !search.owned);
    }
#endif
#endif
#if LC_DUAL_X
    Logger::instance()->log("[DualX] pair=%s counts=%lu,%lu/%lu,%lu/%lu,%lu\r\n",
        failure ? failure : "ok", (unsigned long)identity.before[0], (unsigned long)identity.before[1],
        (unsigned long)identity.afterRight[0], (unsigned long)identity.afterRight[1],
        (unsigned long)identity.afterLeft[0], (unsigned long)identity.afterLeft[1]);
#endif
    taskENTER_CRITICAL();
#if !LC_GANTRY_STALLGUARD
    if (diagAsserted()) interlock.trip(inhibitXY);
#endif
#if LC_DUAL_X
    observeXDiag();
#endif
    if (failure) setupFailure = failure;
    interlock.finish(!failure);
    if (!interlock.ready()) inhibitXY();
    taskEXIT_CRITICAL();
    Logger::instance()->log("[Driver1Y] setup=%s uart=%s op=%u SGTHRS=20 TCOOLTHRS=1000\r\n",
        interlock.ready() ? "ready" : Driver1Y_FaultName(),
        bus.failure().reason ? bus.failure().reason : "ok", bus.failure().op);
    return interlock.ready();
}

bool Driver1Y_SearchOwned() { return search.owned; }
#if LC_DUAL_X
bool Driver1Y_XSearchActive() { return search.xAxis && search.owned; }
bool DualX_Checkout() {
    if (checkoutPassed || !installedBridgesDisabled() || !Driver1Y_Prepare()) return false;
    Driver1Y_PrepareShared();
    checkoutPassed = Driver1Y_Ready() && Driver1Y_SharedReady() && installedBridgesDisabled() && xRouteReady();
    return checkoutPassed;
}
#if LC_GANTRY_STALLGUARD
unsigned GantryGuard_TripMask() { return tripMask; }

bool GantryGuard_Verify() {
    if (checkoutPassed && Driver1Y_Ready() && Driver1Y_SharedReady() &&
        xRouteReady() && GantryUart::idle() && GantryUart::transfers == armedTransfers &&
        GantryUart::interrupts == armedInterrupts && Driver1Y_Ready()) return true;
    taskENTER_CRITICAL();
    observeXDiag();
    if (!interlock.faulted()) {
        setupFailure = "gantry checkout, EXTI or UART idle";
        if (interlock.begin()) interlock.finish(false);
        else interlock.failSharedSetup();
    }
    inhibitXY();
    taskEXIT_CRITICAL();
    return false;
}

#if LC_SIX_DRIVER_UART
bool SixDriver_Begin(bool regulators, bool live) {
    return sixGate.begin(regulators, installedBridgesDisabled() && GantryGuard_Verify(), live);
}
bool SixDriver_Allows(bool regulator) { return sixGate.allows(regulator); }

bool SixDriver_End(bool regulators) {
    const bool active = sixGate.allows(regulators);
    sixGate.close();
    // Never drop Z holding torque during 2019. P/R must be off in either case.
    return active && GantryGuard_Verify() && (regulators ? installedBridgesDisabled() :
        ((GPIOG->ODR & GPIOG->IDR & GPIO_PIN_2) && (GPIOF->ODR & GPIOF->IDR & GPIO_PIN_1)));
}

void SixDriver_Report(char *buffer, unsigned size, bool ok) {
    if (!ok) {
        snprintf(buffer, size, "kind=progress;stage=uart6_failed;last_socket=%u;tx=%u;trip_mask=%u",
                 counters.socket, unsigned(GantryUart::transfers), GantryGuard_TripMask());
        return;
    }
    auto pair = [](unsigned i) { return unsigned((counters.before[i] << 8) | counters.after[i]); };
    snprintf(buffer, size, "kind=progress;stage=uart6_ready;z=%u;y=%u;xr=%u;xl=%u;p=%u;r=%u;"
             "ms=%u;tx=%u;irq=%u;cycles=%u",
             pair(0), pair(1), pair(2), pair(3), pair(4), pair(5), unsigned(setupMs),
             unsigned(armedTransfers), unsigned(armedInterrupts), unsigned(GantryUart::irqCycles));
}
#endif

bool GantryGuard_Prepare() {
    // Never reconfigure a live bridge or reset a fault at a command boundary.
    if (!checkoutPassed && DualX_Checkout()) {
        armedTransfers = GantryUart::transfers;
        armedInterrupts = GantryUart::interrupts;
    }
    return GantryGuard_Verify();
}
#endif
bool DualX_ArmProof(unsigned selector) {
    if (!checkoutPassed || proofUsed || !Driver1Y_Ready() || !installedBridgesDisabled() ||
        !xRouteReady() || (selector != 2752 && selector != 2753)) return false;
    proofUsed = true;
    Bus r(rightPad, 0, configurationGuard);
    Bus l(leftPad, leftAddress, configurationGuard);
    const bool right = selector == 2752;
#if LC_GANTRY_UART
    Bus z(zPad, 0, configurationGuard), y(yPad, 0, configurationGuard);
    const char *failure = GantryUart::arm(z, y, r, l, verified, right) ? nullptr : "native counters or threshold";
#else
    const char *failure = DualX::configurePair(r, l, identity, right ? 255 : 0, right ? 0 : 255, true, leftAddress);
#endif
    if (failure || !Driver1Y_Ready() || !installedBridgesDisabled() || !GantryUart::idle()) {
        setupFailure = failure ? failure : "X proof arm";
        interlock.failSharedSetup();
        inhibitXY();
        return false;
    }
#if LC_GANTRY_UART
    armedTransfers = GantryUart::transfers;
    armedInterrupts = GantryUart::interrupts;
#endif
    Logger::instance()->log("[DualX] armed=%s right=%u left=%u\r\n",
        right ? "right" : "left", right ? 255u : 0u, right ? 0u : 255u);
    return true;
}
#endif
void Driver1Y_ClaimSearch(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
#if !LC_SIX_DRIVER_UART
    search.claim(seq, op, a, b, c);
#endif
}
bool Driver1Y_SearchMarker(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
    return search.marker(seq, op, a, b, c);
}
bool Driver1Y_SearchRetired(uint32_t completed, uint32_t retired, bool fault) {
    const bool cutoff = frame.used && frame.crossed && !interlock.diagTripped() && frameFailure &&
        !strcmp(frameFailure, "no DIAG at edge cap") &&
        (search.xAxis ? stoppedX : stoppedY) == measurement.raw + measurement.cutoff;
#if LC_DUAL_X
    if (search.xAxis && (conflictingSearchFault || (interlock.diagTripped() && !xTrip))) return false;
#endif
    return search.retired(completed, retired, fault, stoppedSeq, interlock.diagTripped() && !frameFailure && (frame.used || search.freeStop), cutoff);
}
bool Driver1Y_SearchAdmits(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c, uint32_t completed) {
    return search.allowed(seq, op, a, b, c) &&
        (completed+1 == seq || (!search.free && seq == search.last() && completed+2 == seq));
}
static bool setSearchThreshold(uint32_t threshold) {
    using Reg = Socket6::WriteReg;
    Bus bus(yPad);
    uint32_t before, count;
    return !search.canceled && Driver1Y_Ready() && bus.read(2, before) && before <= 255 &&
        bus.writeRegister(Reg::CoolThreshold, 0) && bus.read(2, count) && count == uint8_t(before+1) &&
        bus.writeRegister(Reg::StallThreshold, threshold) && bus.read(2, count) && count == uint8_t(before+2) &&
        bus.writeRegister(Reg::CoolThreshold, threshold ? 1000 : 0) &&
        bus.read(2, count) && count == uint8_t(before+3) && !search.canceled && Driver1Y_Ready();
}
bool Driver1Y_SearchBegin(uint32_t seq, uint32_t selector, uint32_t completed, uint32_t retired, bool gantryFault) {
    taskENTER_CRITICAL();
    const bool atSwitch = GPIOG->IDR & (search.xAxis ? GPIO_PIN_6 : GPIO_PIN_9);
    const bool ok = search.marker(seq, 0xfa, 1, 0, selector) && !diagAsserted() &&
        Driver1Y_SearchRetired(completed, retired, gantryFault || Driver1Y_Faulted()) &&
#if LC_DUAL_X
        (!search.xAxis || xRouteReady()) &&
#endif
        !(GPIOG->IDR & (search.xAxis ? GPIO_PIN_9 : GPIO_PIN_6)) && atSwitch == (search.number && !search.free && measurement.raw != 0);
    if (ok) {
        inhibitXY();
        search.begin(seq, selector);
        measurement = {};
#if LC_DUAL_X
        if (search.xAxis) {
            xTrip = 0;
            measurement.reference = DualX::ContactWindow::first;
            measurement.cutoff = DualX::ContactWindow::cutoff(search.fast);
        }
#endif
        frame = {}; frameFailure = nullptr; stoppedSeq = 0; activeEdges = speedSample = 0;
        interlock.startVerifiedTrial();
    }
    taskEXIT_CRITICAL();
    if (!ok || !installedBridgesDisabled() || !Driver1Y_Prepare() || (!search.xAxis && !setSearchThreshold(0))) {
        Driver1Y_CancelFrameSession();
        return false;
    }
    if (!shared.sent()) Driver1Y_PrepareShared();
    if (!shared.sent() || search.canceled || !Driver1Y_Ready()) return false;
    Logger::instance()->log("[%cSearch] trial=%lu seq=%lu threshold=%lu free=%u release=%u rate=%lu\r\n", search.xAxis ? 'X' : 'Y',
        (unsigned long)search.number, (unsigned long)seq, (unsigned long)search.threshold,
        unsigned(search.free), unsigned(search.release), (unsigned long)search.rate());
    return true;
}
#if LC_DUAL_X
static bool armXSearch() {
    inhibitXY();
    if (!xRouteReady() || !installedBridgesDisabled() || !Driver1Y_Ready()) return false;
    Bus r(rightPad, 0, configurationGuard);
    Bus l(leftPad, leftAddress, configurationGuard);
    const char *failure = DualX::configurePair(r, l, identity, search.threshold, search.threshold, true, leftAddress);
    if (failure || !xRouteReady() || !Driver1Y_Ready()) return false;
    Logger::instance()->log("[XSearch] pair=%lu right=%lu left=%lu counts=%lu,%lu/%lu,%lu/%lu,%lu ref=%lu cap=%lu\r\n",
        (unsigned long)search.number, (unsigned long)search.threshold, (unsigned long)search.threshold,
        (unsigned long)identity.before[0], (unsigned long)identity.before[1], (unsigned long)identity.afterRight[0],
        (unsigned long)identity.afterRight[1], (unsigned long)identity.afterLeft[0], (unsigned long)identity.afterLeft[1],
        (unsigned long)measurement.reference, (unsigned long)measurement.cutoff);
    return true;
}
#endif
bool Driver1Y_SearchDispatch(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
    if (!search.owned) return true;
    if (!search.allowed(seq, op, a, b, c)) return false;
    if ((seq == search.firstHome() || seq == search.measure()) &&
        ((GPIOG->IDR & (GPIO_PIN_6 | GPIO_PIN_9)) || diagAsserted())) return false;
    if (seq == search.measure()) {
#if LC_DUAL_X
        if (search.xAxis) {
            if (!armXSearch()) return false;
        } else
#endif
        if (!setSearchThreshold(search.threshold)) return false;
        Logger::instance()->log("[%cSearch] armed seq=%lu SGTHRS=%lu TCOOLTHRS=1000\r\n", search.xAxis ? 'X' : 'Y',
            (unsigned long)seq, (unsigned long)search.threshold);
    }
    return !search.canceled;
}
void Driver1Y_ReportClearDiagonal() {
    if (measuringDiagonal() && search.free && Driver1Y_Ready())
        Logger::instance()->log("[%cClear] seq=%lu hz=%lu\r\n", search.xAxis ? 'X' : 'Y', (unsigned long)moveSeq, (unsigned long)measurement.actualHz);
}
void Driver1Y_SampleSpeed() {
    if (!measuringDiagonal() || (!frame.active && !search.free) || speedSample ||
        activeEdges < 1800 || activeEdges > 2850) return;
#if LC_DUAL_X
    if (search.xAxis) {
        // Read only while moving. Writes still require disabled bridges.
        auto readSpeed = [](auto &bus, uint32_t &step) {
            uint32_t status;
            return bus.read(0x12, step) && step >= 1350000u/search.rate() && step <= 1650000u/search.rate() &&
                bus.read(0x6f, status) && (status & (1u << 30)) && !(status & 0xf3fu);
        };
        Bus right(rightPad), left(leftPad, leftAddress);
        uint32_t r = 0, l = 0;
        const bool rightOk = readSpeed(right, r);
        const bool leftOk = rightOk && readSpeed(left, l);
        if (!Driver1Y_Ready()) return;
        if (!leftOk) { failFrame("unverified X search speed"); return; }
        speedSample = r;
        Logger::instance()->log("[XSearch] speed seq=%lu right=%lu left=%lu stealth=1\r\n",
            (unsigned long)moveSeq, (unsigned long)r, (unsigned long)l);
        return;
    }
#endif
    Bus bus(yPad);
    uint32_t step, status;
    if (!bus.read(0x12, step) || step < 1350000u/search.rate() || step > 1650000u/search.rate() || !bus.read(0x6f, status) ||
        !(status & (1u << 30)) || (status & 0xf3fu) || !Driver1Y_Ready()) {
        failFrame("unverified search speed");
        return;
    }
    speedSample = step;
    Logger::instance()->log("[YSearch] speed seq=%lu TSTEP=%lu stealth=1\r\n",
        (unsigned long)moveSeq, (unsigned long)step);
}
#endif
