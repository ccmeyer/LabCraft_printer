#include "Socket6Pilot.h"
#if defined(LC_SOCKET6_PILOT) && LC_SOCKET6_PILOT
#include "Socket6Uart.h"
#include "Socket6Sweep.h"
#include "main.h"
#include "FreeRTOS.h"
#include "task.h"
#include <stdio.h>

namespace {
constexpr uint32_t swd = GPIO_PIN_13 | GPIO_PIN_14;
constexpr uint32_t uart = GPIO_PIN_1;
volatile uint32_t edges = 0;
volatile bool motorTripLatched = false;
#if LC_SOCKET6_Y_SWEEP
Socket6::YLimitProof yLimit;
bool yInput() { return (GPIOG->IDR & GPIO_PIN_9) || (EXTI->PR & GPIO_PIN_9); }
bool yClear() { return yLimit.clear(yInput()); }
#else
constexpr bool yClear() { return true; }
#endif

// PE1 belongs exclusively to socket 6. Set the latch before connecting its
// push-pull output. All register mode changes below affect PE1 only.
class UartPin {
    static constexpr uint32_t mode = GPIO_MODER_MODER1;
public:
    const char *(*motionGuard)(void *) = nullptr;
    void *motionContext = nullptr;
    const char *service() const { return motionGuard ? motionGuard(motionContext) : nullptr; }
    uint32_t millis() const { return HAL_GetTick(); }
    uint32_t now() const { return DWT->CYCCNT; }
    bool level() const { return (GPIOE->IDR & uart) != 0; }
    void drive(bool high) { GPIOE->BSRR = high ? uart : uart << 16; }
    void startHigh() {
        drive(true);
        MODIFY_REG(GPIOE->MODER, mode, GPIO_MODER_MODER1_0);
    }
    void release() { CLEAR_BIT(GPIOE->MODER, mode); }
    const char *clockFrame(Socket6::ClockedFrame &frame, uint32_t quarter, uint32_t &late);
    const char *pause(uint32_t cycles) const { return Socket6::uartPause(*this, cycles); }
};

// Only the socket 6 build owns TIM11 and its otherwise unused vector. All
// other test and safety tasks continue to run while a frame is on the wire.
constexpr IRQn_Type uartIRQ = TIM1_TRG_COM_TIM11_IRQn;
Socket6::ClockedFrame *volatile activeFrame = nullptr;
volatile bool frameDone = false;
Socket6::DiagLeg *volatile pendingArm = nullptr;
volatile uint32_t missedCycles = 0;
uint32_t previousTick = 0, quarterCycles = 0;
bool firstTick = false;

// TIM11 gives the motor a finite pulse budget independent of task scheduling.
struct MotorTrain {
    Socket6::PulseTrain pulse;
    volatile bool done = false, ok = false;
    uint32_t beforeEdges = 0;
};
MotorTrain *volatile activeTrain = nullptr;
void bridgeOff() {
    GPIOD->BSRR = GPIO_PIN_4;
#if LC_SOCKET6_Y_SWEEP
    // A falling STEP is also active in this fixture. Assert EN_N before returning STEP low.
    __DSB();
    if (!(GPIOD->IDR & GPIO_PIN_4)) return;
#endif
    GPIOE->BSRR = GPIO_PIN_2 << 16;
}
void motorTick(MotorTrain &train) {
    using Action = Socket6::PulseTrain::Action;
    switch (train.pulse.tick(edges == train.beforeEdges && !(GPIOG->IDR & GPIO_PIN_15))) {
    case Action::Wait: return;
    case Action::Rise: GPIOE->BSRR = GPIO_PIN_2; return;
    case Action::Fall: GPIOE->BSRR = GPIO_PIN_2 << 16; return;
    case Action::Finish: train.ok = true; break;
    case Action::Abort: break;
    }
    bridgeOff();
    TIM11->CR1 = 0;
    TIM11->DIER = 0;
    __DMB();
    train.done = true;
}
void uartTimerIRQ() {
    if (activeTrain && (TIM11->SR & TIM_SR_UIF)) {
        TIM11->SR = 0;
        motorTick(*activeTrain);
        return;
    }
    auto *frame = activeFrame;
    if (!frame || !(TIM11->SR & TIM_SR_UIF)) return;
    TIM11->SR = 0;
    UartPin pin;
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
        const bool arming = pendingArm && frame->finishingSpeedEnable();
        const bool done = frame->tick(pin);
        if (arming && !pendingArm->captured && !(EXTI->PR & GPIO_PIN_15) && !(GPIOG->IDR & GPIO_PIN_15))
            pendingArm->armed = true;
        if (!done) return;
    }
    TIM11->CR1 = 0;
    TIM11->DIER = 0;
    __DMB();
    frameDone = true;
}

const char *UartPin::clockFrame(Socket6::ClockedFrame &frame, uint32_t quarter, uint32_t &late) {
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
        guardStop = service();
        if (guardStop) break;
        vTaskDelay(1);
    }

    NVIC_DisableIRQ(uartIRQ);
    __DSB(); __ISB();
    TIM11->CR1 = 0;
    TIM11->DIER = 0;
    release();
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

class MotorFixture {
    bool (*live)(void *);
    void *context;
    const uint32_t initialEdges;
public:
    MotorFixture(bool (*guard)(void *), void *data) : live(guard), context(data), initialEdges(edges) {}
    void disable() { bridgeOff(); }
    bool disabled() const { return (GPIOD->IDR & GPIO_PIN_4) && !(GPIOE->IDR & GPIO_PIN_2); }
    bool authorized() const { return live(context); }
    unsigned entryGate() const {
        const bool grant = authorized();
        return unsigned(bool(GPIOD->IDR & GPIO_PIN_4)) | (unsigned(bool(GPIOE->IDR & GPIO_PIN_2)) << 1) |
               (unsigned(bool(GPIOG->IDR & GPIO_PIN_15)) << 2) | (unsigned(grant) << 3) |
               (unsigned(edges != initialEdges) << 4) | (unsigned(motorTripLatched) << 5);
    }
    bool intact() const { return yClear() && !motorTripLatched && authorized() && edges == initialEdges && !(GPIOG->IDR & GPIO_PIN_15); }
    bool ready() const { return disabled() && intact(); }
    bool move(bool reverse, uint32_t &count) {
        if (!ready() || activeFrame || activeTrain || __HAL_RCC_TIM11_IS_CLK_ENABLED() ||
            NVIC_GetEnableIRQ(uartIRQ) || NVIC_GetPendingIRQ(uartIRQ) ||
            (TIM1->DIER & (TIM_DIER_TIE | TIM_DIER_COMIE)) || SystemCoreClock != 180000000u ||
            (RCC->CFGR & RCC_CFGR_PPRE2) != RCC_CFGR_PPRE2_DIV2) return false;
        const auto priority = NVIC_GetPriority(uartIRQ);
        __HAL_RCC_TIM11_CLK_ENABLE();
        __HAL_RCC_TIM11_FORCE_RESET();
        __HAL_RCC_TIM11_RELEASE_RESET();
        TIM11->PSC = 1;
        TIM11->ARR = 44999; // 180 MHz / 2 / 45000 = 2000 timer ticks per second
        TIM11->EGR = TIM_EGR_UG;
        TIM11->SR = 0;
        MotorTrain train;
        train.beforeEdges = initialEdges;
        GPIOE->BSRR = reverse ? GPIO_PIN_3 : GPIO_PIN_3 << 16;
        activeTrain = &train;
        __DMB();
        NVIC_SetPriority(uartIRQ, 4);
        NVIC_EnableIRQ(uartIRQ);
        if (ready()) {
            GPIOD->BSRR = GPIO_PIN_4 << 16;
            TIM11->DIER = TIM_DIER_UIE;
            TIM11->CR1 = TIM_CR1_CEN;
            const auto start = HAL_GetTick();
            while (!train.done && live(context) && HAL_GetTick() - start < 950u) {
                train.pulse.credit = 40; // Cut bridge enable within 20 ms if the task stalls.
                vTaskDelay(1);
            }
        }
        NVIC_DisableIRQ(uartIRQ);
        __DSB(); __ISB();
        disable();
        TIM11->CR1 = 0;
        TIM11->DIER = 0;
        TIM11->SR = 0;
        activeTrain = nullptr;
        NVIC_ClearPendingIRQ(uartIRQ);
        NVIC_SetPriority(uartIRQ, priority);
        __HAL_RCC_TIM11_CLK_DISABLE();
        count = train.pulse.rises;
        return train.done && train.ok && ready();
    }
};

// TIM8 has no printer client. Use its dedicated CC vector, with all timer
// output channels disconnected. TIM11 continues to service UART in parallel.
struct SweepTrain {
    Socket6::PulseTrain pulse;
    Socket6::DiagLeg *diag = nullptr;
    uint32_t edgeBase = 0, periodCycles = 0, previous = 0;
    bool first = true;
    volatile bool done = false, ok = false;
};
SweepTrain *volatile activeSweep = nullptr;

void sweepIRQ() {
    auto *train = activeSweep;
    if (!train || !(TIM8->SR & TIM_SR_CC1IF)) return;
    TIM8->SR = 0;
    const uint32_t now = DWT->CYCCNT, elapsed = now - train->previous;
    const bool timely = train->first || (elapsed >= train->periodCycles * 3 / 4 &&
                                         elapsed <= train->periodCycles * 5 / 4);
    train->first = false;
    train->previous = now;
    using Action = Socket6::PulseTrain::Action;
    const bool diagClear = !motorTripLatched && !(EXTI->PR & GPIO_PIN_15) &&
                           edges == train->edgeBase && !(GPIOG->IDR & GPIO_PIN_15);
    switch (train->pulse.tick(timely && diagClear && yClear())) {
    case Action::Wait: return;
    case Action::Rise: GPIOE->BSRR = GPIO_PIN_2; return;
    case Action::Fall: GPIOE->BSRR = GPIO_PIN_2 << 16; return;
    case Action::Finish: train->ok = true; break;
    case Action::Abort: break;
    }
    bridgeOff();
    TIM8->CR1 = 0;
    TIM8->DIER = 0;
    if (train->diag) train->diag->recordStepStop(train->ok, timely, diagClear, elapsed);
    __DMB();
    train->done = true;
}

class SweepFixture : public MotorFixture {
    UartPin &line;
    SweepTrain *train = nullptr;
    unsigned credit = 0;
    uint32_t started = 0;
public:
    SweepFixture(UartPin &io, bool (*guard)(void *), void *ctx) : MotorFixture(guard, ctx), line(io) {}
    uint32_t position() const { return train->pulse.rises; }
    const char *refreshMotion() {
        const char *stop = nullptr;
        if (train->done) stop = "motion_done";
        else if (HAL_GetTick() - started >= 2300u) stop = "motion_timeout";
        else if (!intact()) stop = "motion_fixture";
        else if (GPIOD->IDR & GPIO_PIN_4) stop = "motion_off";
        if (stop) {
            train->pulse.credit = 0;
            bridgeOff();
        } else {
            train->pulse.credit = credit;
        }
        return stop;
    }
    bool running() { return refreshMotion() == nullptr; }
    bool waitFor(unsigned target) {
        while (position() < target) {
            if (!running()) return false;
            vTaskDelay(1);
        }
        return running();
    }

    const char *serviceUart() {
        const char *stop = refreshMotion();
        if (stop && train->diag && train->diag->captured && disabled() && authorized()) return nullptr;
        return stop;
    }
    template<class Collect> bool runTrain(unsigned hz, uint32_t &pulses, Socket6::DiagLeg *diag, Collect collect, bool reverse = false) {
        if (!ready() || activeSweep || activeTrain || activeFrame || __HAL_RCC_TIM8_IS_CLK_ENABLED() ||
            NVIC_GetEnableIRQ(TIM8_CC_IRQn) || NVIC_GetPendingIRQ(TIM8_CC_IRQn) ||
            SystemCoreClock != 180000000u || (RCC->CFGR & RCC_CFGR_PPRE2) != RCC_CFGR_PPRE2_DIV2) return false;
        const auto priority = NVIC_GetPriority(TIM8_CC_IRQn);
        const unsigned halfUs = 500000u / hz;
        __HAL_RCC_TIM8_CLK_ENABLE();
        __HAL_RCC_TIM8_FORCE_RESET();
        __HAL_RCC_TIM8_RELEASE_RESET();
        TIM8->PSC = 179;
        TIM8->ARR = halfUs - 1;
        TIM8->CCR1 = halfUs / 2;
        TIM8->EGR = TIM_EGR_UG;
        TIM8->SR = 0;
        SweepTrain state;
        credit = 2 * hz / 50; // 20 ms task watchdog at every selected speed
        state.pulse.limit = hz * 2;
        state.pulse.credit = credit;
        state.pulse.settle = 2 * hz * 160 / 1000; // StealthChop standstill settling before each run.
        state.periodCycles = halfUs * 180;
        state.edgeBase = edges;
        state.diag = diag;
        train = &state;
        activeSweep = &state;
        GPIOE->BSRR = reverse ? GPIO_PIN_3 : GPIO_PIN_3 << 16;
        __DMB();
        // Like TIM11, this bounded handler uses no kernel API and runs through RTOS critical sections.
        NVIC_SetPriority(TIM8_CC_IRQn, 4);
        NVIC_EnableIRQ(TIM8_CC_IRQn);
        bool collected = false;
        bool start = ready();
        const auto mask = __get_PRIMASK();
        __disable_irq();
        start = start && yClear() && bool(GPIOE->IDR & GPIO_PIN_3) == reverse && !motorTripLatched && state.edgeBase == edges &&
                !(EXTI->PR & GPIO_PIN_15) && !(GPIOG->IDR & GPIO_PIN_15);
        if (start) {
            started = HAL_GetTick();
            GPIOD->BSRR = GPIO_PIN_4 << 16;
            TIM8->DIER = TIM_DIER_CC1IE;
            TIM8->CR1 = TIM_CR1_CEN;
        }
        __set_PRIMASK(mask);
        if (start) {
            line.motionContext = this;
            line.motionGuard = [](void *ctx) { return static_cast<SweepFixture*>(ctx)->serviceUart(); };
            collected = collect();
            while (collected && !state.done && running()) vTaskDelay(1);
            line.motionGuard = nullptr;
            line.motionContext = nullptr;
        }
        if (diag && collected && state.done) {
            // Observe the actual stop before the generic teardown touches the timer or bridge.
            pulses = state.pulse.rises;
            diag->off = disabled() && !(TIM8->CR1 & TIM_CR1_CEN) && !TIM8->DIER;
            if (diag->off) vTaskDelay(pdMS_TO_TICKS(100));
            diag->observed = state.pulse.rises;
            diag->off = diag->off && disabled() && !(TIM8->CR1 & TIM_CR1_CEN) && !TIM8->DIER;
        }
        NVIC_DisableIRQ(TIM8_CC_IRQn);
        __DSB(); __ISB();
        disable();
        TIM8->DIER = 0;
        TIM8->CR1 = 0;
        TIM8->SR = 0;
        NVIC_ClearPendingIRQ(TIM8_CC_IRQn);
        activeSweep = nullptr;
        train = nullptr;
        NVIC_SetPriority(TIM8_CC_IRQn, priority);
        __HAL_RCC_TIM8_CLK_DISABLE();
        pulses = state.pulse.rises;
        if (diag) {
            diag->edges = edges - state.edgeBase;
            diag->latched = motorTripLatched;
            if (!diag->off || pulses != diag->observed || !authorized()) return false;
            if (diag->captured) return collected && state.done && !state.ok && !ready();
        }
        return collected && state.done && state.ok && ready();
    }
    template<class Bus> bool plateau(Bus &bus, unsigned hz, Socket6::SpeedRecord &record, bool reverse) {
#if LC_SOCKET6_Y_SWEEP
        if (!ready()) return false;
        GPIOE->BSRR = reverse ? GPIO_PIN_3 : GPIO_PIN_3 << 16;
        if (!Socket6::checkYDirection(bus, reverse, record)) return false;
#endif
        return runTrain(hz, record.pulses, nullptr, [&] { return Socket6::collectLoad(bus, *this, hz, record); }, reverse);
    }
    template<class Bus, class Arm> bool diagRun(Bus &bus, Socket6::DiagLeg &r, Arm arm) {
        return runTrain(Socket6::diagHz, r.pulses, &r, [&] {
            if (!Socket6::prepareDiag(bus, *this, r)) return false;
            pendingArm = &r;
            const bool accepted = arm();
            pendingArm = nullptr;
            return accepted;
        });
    }
};

#if LC_SOCKET6_Y_SWEEP
// Private socket STEP only. Schedule each compare from the previous compare on a free-running
// 16-bit counter. No RTOS or planner work runs in this interrupt alongside the UART bit timer.
struct YTrain {
    const Socket6::ProfileY::Schedule &plan;
    uint32_t baseEdges;
    volatile unsigned emitted = 0;
    volatile uint32_t lastEdge = 0, serviced = 0;
    uint32_t previous = 0, firstEdge = 0;
    Socket6::ProfileY::TravelGuard guard;
    Socket6::DiagLeg *diag = nullptr;
    unsigned interval = Socket6::ProfileY::timerHz / 2000, settle = 320; // 160 ms energized standstill
    volatile bool done = false, ok = false;
    const char *volatile stop = "timer";
    YTrain(const Socket6::ProfileY::Schedule &p, uint32_t base) : plan(p), baseEdges(base) {}
    void finish(const char *reason) {
        bridgeOff();
        TIM8->DIER = 0; TIM8->CR1 = 0;
        stop = reason;
        ok = reason == nullptr;
        __DMB();
        done = true;
    }
};
YTrain *volatile activeY = nullptr;
void yTimerIRQ(YTrain &t) {
    if (t.done || !(TIM8->SR & TIM_SR_CC1IF)) return;
    TIM8->SR = 0;
    const uint32_t now = DWT->CYCCNT;
    const uint32_t elapsed = now - t.previous, nominal = Socket6::ProfileY::timerDivider * t.interval;
    t.previous = now;
    if (elapsed < nominal - nominal/4 || elapsed > nominal + nominal/4) { t.finish("timing"); return; }
    if ((EXTI->PR & GPIO_PIN_15) || (GPIOG->IDR & GPIO_PIN_15)) { t.finish("diag_input"); return; }
    if (!yClear() || motorTripLatched || edges != t.baseEdges ||
        (GPIOD->IDR & GPIO_PIN_4)) { t.finish("fixture"); return; }
    if (now - t.serviced >= Socket6::ProfileY::coreHz / 50) { t.finish("task_credit"); return; }
    if (t.settle) {
        --t.settle;
    } else {
        // Both limits run in TIM8 before writing STEP, independently of UART and DIAG.
        if (t.plan.free) {
            if (!t.emitted) t.guard.start = now;
            if (t.emitted >= t.plan.count || now - t.guard.start > t.plan.plannedCycles + t.plan.plannedCycles/10 + 3600000u) {
                t.finish("travel_guard"); return;
            }
        } else if (const char *reason = t.guard.beforeEdge(t.emitted, now, t.plan.count)) { t.finish(reason); return; }
        // Even lengths finish naturally at STEP low in both-edge mode.
        GPIOE->BSRR = (t.emitted & 1u) ? GPIO_PIN_2 << 16 : GPIO_PIN_2;
        t.lastEdge = DWT->CYCCNT;
        if (!t.emitted) t.firstEdge = t.lastEdge;
        ++t.emitted;
        if (t.emitted == t.plan.count) { t.finish(nullptr); return; }
    }
    t.interval = t.settle ? Socket6::ProfileY::timerHz / 2000 : t.plan.ticks[t.emitted];
    TIM8->CCR1 = uint16_t(TIM8->CCR1 + t.interval);
}

class YFixture : public MotorFixture {
    UartPin &line;
    YTrain *train = nullptr;
    uint32_t started = 0;
public:
    YFixture(UartPin &io, bool (*guard)(void *), void *ctx) : MotorFixture(guard, ctx), line(io) {}
    bool running() {
        if (train->done) return false;
        if (!intact() || HAL_GetTick()-started >= (train->diag ? 1850u : 1350u) || (GPIOD->IDR & GPIO_PIN_4)) {
            const auto mask = __get_PRIMASK();
            __disable_irq();
            if (!train->done) train->finish("motion_guard");
            __set_PRIMASK(mask);
            return false;
        }
        train->serviced = DWT->CYCCNT;
        return true;
    }
    bool waitFor(unsigned edge) {
        while (train->emitted < edge) { if (!running()) return false; vTaskDelay(1); }
        return running();
    }
    Socket6::ProfileY::Stamp stamp() const {
        const auto mask = __get_PRIMASK();
        __disable_irq();
        Socket6::ProfileY::Stamp value{train->emitted, train->lastEdge, train->lastEdge - train->firstEdge};
        __set_PRIMASK(mask);
        return value;
    }
    template<class Bus> bool profileMove(Bus &bus, const Socket6::ProfileY::Schedule &plan,
                                          Socket6::ProfileY::Leg &leg, Socket6::DiagLeg *diag = nullptr) {
        leg.stage = "direction";
        if (!ready() || activeY || activeSweep || activeTrain || activeFrame ||
            __HAL_RCC_TIM8_IS_CLK_ENABLED() || NVIC_GetEnableIRQ(TIM8_CC_IRQn) ||
            NVIC_GetPendingIRQ(TIM8_CC_IRQn) || SystemCoreClock != Socket6::ProfileY::coreHz ||
            (RCC->CFGR & RCC_CFGR_PPRE2) != RCC_CFGR_PPRE2_DIV2) return false;
        GPIOE->BSRR = plan.reverse ? GPIO_PIN_3 : GPIO_PIN_3 << 16;
        uint32_t pins;
        if (!bus.read(6, pins) || !Socket6::validPins(pins)) return false;
        leg.direction = (pins >> 9) & 1u;
        if (leg.direction != unsigned(plan.reverse) || !ready()) return false;
        const auto priority = NVIC_GetPriority(TIM8_CC_IRQn);
        __HAL_RCC_TIM8_CLK_ENABLE();
        __HAL_RCC_TIM8_FORCE_RESET();
        __HAL_RCC_TIM8_RELEASE_RESET();
        YTrain state(plan, edges);
        state.diag = diag;
        TIM8->PSC = Socket6::ProfileY::timerDivider - 1; TIM8->ARR = 65535; TIM8->CCR1 = state.interval;
        TIM8->EGR = TIM_EGR_UG; TIM8->SR = 0;
        activeY = train = &state;
        NVIC_SetPriority(TIM8_CC_IRQn, 4);
        NVIC_EnableIRQ(TIM8_CC_IRQn);
        const bool admitted = ready();
        const auto mask = __get_PRIMASK();
        __disable_irq();
        const bool start = admitted && yClear() && edges == state.baseEdges && !motorTripLatched &&
            !(EXTI->PR & GPIO_PIN_15) && !(GPIOG->IDR & GPIO_PIN_15);
        if (start) {
            started = HAL_GetTick();
            GPIOD->BSRR = GPIO_PIN_4 << 16;
            state.serviced = state.previous = DWT->CYCCNT;
            TIM8->DIER = TIM_DIER_CC1IE; TIM8->CR1 = TIM_CR1_CEN;
        }
        __set_PRIMASK(mask);
        bool collected = false;
        if (start) {
            line.motionContext = this;
            line.motionGuard = [](void *c) -> const char * {
                auto &self = *static_cast<YFixture*>(c);
                if (self.running()) return nullptr;
                const auto *d = self.train->diag;
                return d && d->captured && self.disabled() && yClear() && self.authorized() ? nullptr : "motion_off";
            };
            if (plan.free && diag) {
                leg.stage = "speed_window";
                collected = waitFor(plan.count / 8) && bus.read(0x12, diag->tstep) &&
                    bus.read(0x6f, diag->status) && running() && diag->tstep > 0 &&
                    diag->tstep <= Socket6::ProfileY::freeCool && (diag->status & 0xc0000f3fu) == 0x40000000u;
            } else if (!diag) collected = Socket6::ProfileY::sampleMove(bus, *this, plan, leg);
            else if (waitFor(100) && bus.read(0x6f, diag->status) && bus.read(0x12, diag->tstep) &&
                     bus.read(0x41, diag->sg) && running() && diag->tstep >= 600 && diag->tstep <= 900 &&
                     (diag->status & 0xc0000f3fu) == 0x40000000u && diag->sg <= 510 && !(diag->sg & 1u)) {
                diag->armAt = state.emitted;
                if (diag->armAt <= 500) {
                    pendingArm = diag;
                    collected = bus.writeRegister(Socket6::WriteReg::CoolThreshold, 1000);
                    pendingArm = nullptr;
                }
            }
            while (collected && !state.done && running()) vTaskDelay(1);
            line.motionGuard = nullptr; line.motionContext = nullptr;
        }
        if (diag && state.done && (collected || plan.free)) {
            diag->pulses = state.emitted;
            diag->off = disabled() && !TIM8->DIER && !(TIM8->CR1 & TIM_CR1_CEN);
            if (diag->off) vTaskDelay(pdMS_TO_TICKS(100));
            diag->observed = state.emitted;
            diag->edges = edges - state.baseEdges;
            diag->off = diag->off && disabled() && !TIM8->DIER && !(TIM8->CR1 & TIM_CR1_CEN);
        }
        NVIC_DisableIRQ(TIM8_CC_IRQn);
        __DSB(); __ISB();
        disable();
        TIM8->DIER = 0; TIM8->CR1 = 0; TIM8->SR = 0;
        NVIC_ClearPendingIRQ(TIM8_CC_IRQn);
        activeY = train = nullptr;
        NVIC_SetPriority(TIM8_CC_IRQn, priority);
        __HAL_RCC_TIM8_CLK_DISABLE();
        leg.edges = state.emitted;
        if (leg.edges) leg.motionCycles = state.lastEdge - state.guard.start;
        if (leg.edges > Socket6::ProfileY::windowEdge) leg.windowCycles = state.lastEdge - state.guard.windowStart;
        if (state.done && state.stop) leg.stage = state.stop;
        if (diag) return collected && state.done && (state.ok || diag->captured) && authorized() && yClear();
        return collected && state.done && state.ok && ready();
    }
};
#endif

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

extern "C" void TIM8_CC_IRQHandler(void) {
#if LC_SOCKET6_Y_SWEEP
    if (auto *t = activeY) {
        const auto mask = __get_PRIMASK();
        __disable_irq();
        yTimerIRQ(*t);
        __set_PRIMASK(mask);
        return;
    }
#endif
    sweepIRQ();
}
extern "C" void TIM1_TRG_COM_TIM11_IRQHandler(void) { uartTimerIRQ(); }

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

#if LC_SOCKET6_Y_SWEEP
void Socket6_BeginYProof(void) {
    const auto mask = __get_PRIMASK();
    __disable_irq();
    yLimit.begin(yInput());
    __set_PRIMASK(mask);
}
void Socket6_YLimitIRQ(void) {
    if (EXTI->PR & GPIO_PIN_9) {
        yLimit.edge(GPIOG->IDR & GPIO_PIN_9, HAL_GetTick());
        if (yLimit.state == Socket6::YLimitProof::Tripped) {
            if (activeY && !activeY->done) activeY->finish("y_limit");
            else bridgeOff();
        }
        // The normal Y handler owns acknowledgment and debounce.
    }
}
#endif

void Socket6_DiagIRQ(void) {
    if (__HAL_GPIO_EXTI_GET_IT(GPIO_PIN_15)) {
        const auto entry = DWT->CYCCNT;
        const auto mask = __get_PRIMASK();
        __disable_irq();
#if LC_SOCKET6_Y_SWEEP
        if (auto *y = activeY) {
            if (!y->done) {
                y->finish("diag");
                __DSB();
                if (auto *d = y->diag) {
                    d->cutCycles = DWT->CYCCNT - entry;
                    d->edgeAt = y->emitted;
                    d->captured = true;
                }
            }
        }
#endif
        auto *train = activeSweep;
        if (train && train->diag) {
            Socket6::latchDiagStop(*train, motorTripLatched, [&] {
                TIM8->DIER = 0;
                TIM8->CR1 = 0;
                bridgeOff();
                __DSB();
                return DWT->CYCCNT - entry;
            });
        }
        __HAL_GPIO_EXTI_CLEAR_IT(GPIO_PIN_15);
        ++edges;
        __set_PRIMASK(mask);
    }
}

int Socket6_RunMotor(char *metrics, size_t capacity, bool (*live)(void *), void *context) {
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    UartPin line;
    Socket6::Uart<UartPin> bus(line, SystemCoreClock / (19200 * 4));
    Socket6::MotorResult result;
    const bool irq = checkInterruptRoute();
    MotorFixture fixture(live, context);
    const bool ok = irq && Socket6::unloaded(bus, fixture, result);
    fixture.disable();
    GPIOE->BSRR = GPIO_PIN_3 << 16;
    if (!ok) {
        const auto &f = bus.firstFailure;
        snprintf(metrics, capacity, "stage=%s;uart=%s;op=%u;io=%lu;g=%lu;drv=%lu;n0=%lu;n1=%lu;m0=%lu;m1=%lu;m2=%lu;back=%u;irq=%u",
            result.stage, f.reason ? f.reason : "ok", f.op, (unsigned long)result.io, (unsigned long)result.global,
            (unsigned long)result.status, (unsigned long)result.pulses[0], (unsigned long)result.pulses[1],
            (unsigned long)result.phase[0], (unsigned long)result.phase[1], (unsigned long)result.phase[2],
            unsigned(result.restored), unsigned(irq));
        return false;
    }
    snprintf(metrics, capacity, "stage=%s;n0=%lu;n1=%lu;m0=%lu;m1=%lu;m2=%lu;restore=%u;off=%u;irq=%u",
        result.stage, (unsigned long)result.pulses[0], (unsigned long)result.pulses[1],
        (unsigned long)result.phase[0], (unsigned long)result.phase[1], (unsigned long)result.phase[2],
        unsigned(result.restored), unsigned(result.disabled), unsigned(irq));
    return ok;
}

#if LC_SOCKET6_Y_SWEEP
bool Socket6_RunYProfile(unsigned selector, Socket6::ProfileY::Result &result, char *metrics, size_t capacity,
                         bool (*live)(void *), void *context) {
    static Socket6::ProfileY::Schedule plan;
    static bool used = false; // One attempt per candidate boot, including a failed admission.
#else
bool Socket6_RunSweep(Socket6::SweepResult &result, char *metrics, size_t capacity,
                      bool (*live)(void *), void *context) {
#endif
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    UartPin line;
    Socket6::Uart<UartPin> bus(line, SystemCoreClock / (19200 * 4));
    const bool irq = checkInterruptRoute();
#if LC_SOCKET6_Y_SWEEP
    YFixture fixture(line, live, context);
    const auto mask = __get_PRIMASK();
    __disable_irq();
    const bool route = ((SYSCFG->EXTICR[2] >> 4) & 15u) == 6 &&
        (EXTI->IMR & EXTI->RTSR & EXTI->FTSR & GPIO_PIN_9) && NVIC_GetEnableIRQ(EXTI9_5_IRQn);
    const bool witnessed = route && (yLimit.clear(yInput()) || yLimit.arm(yInput(), HAL_GetTick()));
    __set_PRIMASK(mask);
    static Socket6::ProfileY::Admission sequence;
    const bool free = selector == Socket6::yFreeSelector;
    const bool search = selector != 2750 && !free;
    const auto pull = Socket6::ProfileY::decode(selector);
    const bool admitted = !used && (search ? sequence.consume(pull) : sequence.next == 1);
    if (!search) used = true;
    const bool ok = admitted && witnessed && irq && (free ?
        Socket6::ProfileY::freeMoves(bus, fixture, plan, result) : search ?
        Socket6::ProfileY::search(bus, fixture, plan, result, pull) :
        Socket6::ProfileY::run(bus, fixture, plan, result)) && yClear();
    if (ok && search) sequence.completed(pull);
    if (!witnessed) result.motor.stage = "y_switch_proof";
    else if (!yClear()) result.motor.stage = "y_limit";
#else
    SweepFixture fixture(line, live, context);
    const bool ok = irq && Socket6::sweep(bus, fixture, result);
#endif
    fixture.disable();
    snprintf(metrics, capacity, "stage=%s;legs=%u;restore=%u;off=%u;irq=%u;uart=%s;op=%u",
             result.motor.stage, result.attempted, unsigned(result.motor.restored),
             unsigned(result.motor.disabled), unsigned(irq),
             bus.firstFailure.reason ? bus.firstFailure.reason : "ok", bus.firstFailure.op);
    return ok;
}

bool Socket6_RunDiag(Socket6::DiagResult &result, char *metrics, size_t capacity,
                     bool (*live)(void *), void *context) {
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    UartPin line;
    Socket6::Uart<UartPin> bus(line, SystemCoreClock / (19200 * 4));
    const bool irq = !motorTripLatched && checkInterruptRoute();
    SweepFixture fixture(line, live, context);
    result.motor.stage = "irq_route";
    const bool ok = irq && Socket6::diagStop(bus, fixture, result);
    fixture.disable();
    if (!ok) {
        const auto &failure = bus.firstFailure;
        const auto &leg = result.legs[result.legs[1].threshold ? 1 : 0];
        snprintf(metrics, capacity, "stage=%s;uart=%s;phase=%s;op=%u;timer=%s;dt=%u;gate=%u;gs=%u;ic=%u;io=%u;ch=%u;cc=%u;base=%u;end=%u;irq=%u;off=%u",
                 result.motor.stage, failure.reason ? failure.reason : "ok", failure.phase, failure.op,
                 leg.timerStop ? leg.timerStop : "none", unsigned(leg.stopInterval),
                 unsigned(result.entryGate), unsigned(result.firstGstat),
                 unsigned(result.firstIfcnt), unsigned(result.motor.io), unsigned(result.motor.startChop),
                 unsigned(result.motor.startCount), unsigned(result.baselineCount), unsigned(result.finalCount),
                 unsigned(irq), unsigned(fixture.disabled()));
        return false;
    }
    snprintf(metrics, capacity, "stage=%s;restore=%u;thresholds=%u;off=%u;irq=%u;uart=%s;op=%u;ic=%u;base=%u;end=%u",
             result.motor.stage, unsigned(result.motor.restored), unsigned(result.thresholdsRestored),
             unsigned(result.motor.disabled), unsigned(irq),
             bus.firstFailure.reason ? bus.firstFailure.reason : "ok", bus.firstFailure.op,
             unsigned(result.firstIfcnt), unsigned(result.baselineCount), unsigned(result.finalCount));
    return ok;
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
