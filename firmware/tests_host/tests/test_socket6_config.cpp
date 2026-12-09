#include "CppUTest/TestHarness.h"
#include "Socket6Config.h"
#include "Socket6Uart.h"
#include "Socket6Sweep.h"
#include "Socket6Diag.h"
#include "Socket6YProfile.h"
#include "Socket6Progress.h"
#include "PressureCadence.h"
#include <initializer_list>

namespace {
struct UnloadedRig {
    uint32_t config = 0x183, chop = 0x30000053, counter = 254, phase = 256, fault = 0;
    unsigned writes = 0, legs = 0, ambiguousWrite = 0;
    bool off = true, badPhase = false, lostControl = false;
    bool read(uint8_t reg, uint32_t &value) {
        switch (reg) {
        case 0: value = config; break;
        case 1: value = 0; break;
        case 2: value = counter; break;
        case 6: value = 0x21000000u | off; break;
        case 0x6a: value = phase; break;
        case 0x6c: value = chop; break;
        case 0x6f: value = fault; break;
        default: return false;
        }
        return true;
    }
    bool writeConfig(uint32_t value, bool chopper = false) {
        CHECK(off);
        (chopper ? chop : config) = value;
        counter = (counter + 1) & 255u;
        return ++writes != ambiguousWrite;
    }
    void disable() { off = true; }
    bool disabled() const { return off; }
    bool ready() const { return off && !(lostControl && legs); }
    bool move(bool reverse, uint32_t &count) {
        CHECK_EQUAL(legs != 0, reverse);
        LONGS_EQUAL(0xc0, config & 0xcfu);
        LONGS_EQUAL(0x04020000, chop & 0x3f020000);
        ++legs;
        off = false;
        if (lostControl) { count = 1; return false; }
        count = 800;
        phase = (phase + (badPhase ? 511 : 512)) % 1024;
        disable();
        return true;
    }
};
TEST_GROUP(Socket6Unloaded) {};
TEST(Socket6Unloaded, TimerStopsAfterExactlyEightHundredRises) {
    using Action = Socket6::PulseTrain::Action;
    Socket6::PulseTrain train;
    for (unsigned i = 0; i < 40; ++i) CHECK(train.tick(true) == Action::Wait);
    for (unsigned n = 1; n <= 800; ++n) {
        train.credit = 40;
        CHECK(train.tick(true) == Action::Rise);
        LONGS_EQUAL(n, train.rises);
        CHECK(train.tick(true) == (n == 800 ? Action::Finish : Action::Fall));
    }
}
TEST(Socket6Unloaded, DiagOrMissingTaskStopsPulses) {
    using Action = Socket6::PulseTrain::Action;
    Socket6::PulseTrain train;
    train.settle = 0;
    for (unsigned i = 0; i < 40; ++i) train.tick(true);
    CHECK(train.tick(true) == Action::Abort); LONGS_EQUAL(20, train.rises);
    train.credit = 40;
    CHECK(train.tick(false) == Action::Abort); LONGS_EQUAL(20, train.rises);
}
TEST(Socket6Unloaded, UnexpectedEnabledBridgeIsDisabledBeforeAnyWrite) {
    UnloadedRig rig; rig.off = false;
    Socket6::MotorResult r;
    CHECK_FALSE(Socket6::unloaded(rig, rig, r));
    CHECK(rig.off); LONGS_EQUAL(0, rig.writes); LONGS_EQUAL(0, rig.legs);
}
TEST(Socket6Unloaded, QuarterTurnOutAndReturnRestoresBothRegisters) {
    UnloadedRig rig;
    Socket6::MotorResult r;
    CHECK(Socket6::unloaded(rig, rig, r));
    LONGS_EQUAL(2, rig.legs); LONGS_EQUAL(4, rig.writes);
    LONGS_EQUAL(0x183, rig.config); LONGS_EQUAL(0x30000053, rig.chop);
    CHECK(r.restored && r.disabled); LONGS_EQUAL(r.phase[0], r.phase[2]);
}
TEST(Socket6Unloaded, AmbiguousConfigurationWritesCannotStartMotion) {
    for (unsigned ambiguous : {1u, 2u}) {
        UnloadedRig rig; rig.ambiguousWrite = ambiguous;
        Socket6::MotorResult r;
        CHECK_FALSE(Socket6::unloaded(rig, rig, r));
        LONGS_EQUAL(0, rig.legs); CHECK(r.restored && r.disabled);
        LONGS_EQUAL(0x183, rig.config); LONGS_EQUAL(0x30000053, rig.chop);
    }
}
TEST(Socket6Unloaded, FaultLostLeaseOrWrongPhasePreventsNextLeg) {
    for (unsigned failure : {0u, 1u, 2u}) {
        UnloadedRig rig;
        rig.fault = failure == 0; rig.lostControl = failure == 1; rig.badPhase = failure == 2;
        Socket6::MotorResult r;
        CHECK_FALSE(Socket6::unloaded(rig, rig, r));
        LONGS_EQUAL(failure ? 1 : 0, rig.legs); CHECK(r.restored && r.disabled);
    }
}
TEST(Socket6Unloaded, AmbiguousRestorationFailsEvenWhenStillDisabled) {
    for (unsigned ambiguous : {3u, 4u}) {
        UnloadedRig rig; rig.ambiguousWrite = ambiguous;
        Socket6::MotorResult r;
        CHECK_FALSE(Socket6::unloaded(rig, rig, r)); LONGS_EQUAL(4, rig.writes);
        CHECK_FALSE(r.restored); CHECK(r.disabled);
    }
}
TEST(Socket6Unloaded, PhysicalEdgeCutsAnActiveTrainAndPreservesFirstWitness) {
    Socket6::DiagLeg leg;
    struct { Socket6::DiagLeg *diag; Socket6::PulseTrain pulse; bool done, ok; } train{&leg, {}, false, true};
    volatile bool latched = false;
    bool bridge = true, timer = true;
    unsigned cuts = 0;
    train.pulse.settle = 0;
    CHECK(train.pulse.tick(true) == Socket6::PulseTrain::Action::Rise);
    auto cut = [&] {
        bridge = false; timer = false;
        return ++cuts * 90u;
    };
    Socket6::latchDiagStop(train, latched, cut);
    CHECK(!bridge && !timer && latched && train.done && !train.ok);
    for (int i = 0; i < 400; ++i) CHECK(train.pulse.tick(!latched) == Socket6::PulseTrain::Action::Abort);
    Socket6::latchDiagStop(train, latched, cut);
    LONGS_EQUAL(1, train.pulse.rises); LONGS_EQUAL(1, leg.edgeAt);
    LONGS_EQUAL(90, leg.cutCycles); LONGS_EQUAL(2, cuts);
}
TEST(Socket6Unloaded, SpeedWindowArmsOnlyAfterTheWriteCrc) {
    uint8_t bytes[8]; Socket6::registerFrame(Socket6::WriteReg::CoolThreshold, 500, bytes);
    LONGS_EQUAL(0x94, bytes[2]); LONGS_EQUAL(1, bytes[5]); LONGS_EQUAL(244, bytes[6]);
    LONGS_EQUAL(Socket6::crc(bytes, 7), bytes[7]);
    struct { void drive(bool) {} void release() {} bool level() { return true; } } pin;
    Socket6::ClockedFrame frame(bytes, 8, false);
    for (unsigned tick = 0; tick <= 320; ++tick) {
        CHECK_EQUAL(tick == 316, frame.finishingSpeedEnable()); frame.tick(pin);
    }
    Socket6::registerFrame(Socket6::WriteReg::StallThreshold, 96, bytes);
    LONGS_EQUAL(0xc0, bytes[2]); LONGS_EQUAL(96, bytes[6]);
}
struct DiagRig : UnloadedRig {
    enum Fault { None, StatusFault, CountChanged, BadSpeed, NoSeparation, MissedEdge, EarlyEdge,
                 ControlEdge, LateEdge, ExtraPulse, CutSlow, LostLatch, WriteLost, RestoreLost, DriverFault };
    Fault failure = None;
    unsigned cool = 0, threshold = 0, speed = 0, resets = 0, countReads = 0;
    unsigned stallWrites = 0, failWrite = 0, mismatchedConfigWrite = 0;
    enum WriteFailure { Dropped, Ambiguous, ExtraIncrement, MissingRead };
    WriteFailure writeFailure = Dropped;
    uint32_t initialStatus = 1;
    bool unreadCounter = false;
    unsigned observedBeforeFirstMove = 0;
    bool trip = false;
    DiagRig() { counter = 0; }
    unsigned entryGate() const { return (off ? 1u : 0u) | 8u | (trip ? 32u : 0u); }
    bool ready() const { return off && !trip; }
    bool read(uint8_t reg, uint32_t &v) {
        if (reg == 1) { v = resets++ ? 0 : failure == StatusFault ? 5 : initialStatus; return true; }
        if (reg == 2) {
            ++countReads;
            if (unreadCounter) { unreadCounter = false; return false; }
            v = counter + (failure == CountChanged && countReads == 2);
            return true;
        }
        if (reg == 0x6f && !off) { v = 1u << 30; return true; }
        if (reg == 0x6f && failure == DriverFault && trip) { v = 1; return true; }
        if (reg == 0x12) { v = failure == BadSpeed ? 700 : 376; return true; }
        if (reg == 0x41) { v = failure == NoSeparation ? 192 + 2 : 160; return true; }
        return UnloadedRig::read(reg, v);
    }
    bool writeConfig(uint32_t value, bool chop = false) {
        const bool sent = UnloadedRig::writeConfig(value, chop);
        if (writes == mismatchedConfigWrite) counter = (counter + 1u) % 256u;
        return sent;
    }
    bool writeRegister(Socket6::WriteReg reg, unsigned v) {
        if (reg == Socket6::WriteReg::StallThreshold && v == 32) {
            CHECK(off); LONGS_EQUAL(0, cool); LONGS_EQUAL(0, threshold);
        }
        ++stallWrites;
        if (failWrite == stallWrites && writeFailure == Dropped) return true; // wire TX alone can succeed
        if (reg == Socket6::WriteReg::StallThreshold) {
            CHECK(off); CHECK(v == 0 || v == 32 || v == 96); threshold = v;
        } else {
            CHECK(reg == Socket6::WriteReg::CoolThreshold);
            CHECK(v == 0 ? off : !off && v == 500); cool = v;
        }
        if (failure == WriteLost && cool == 500) return false;
        counter = (counter + 1) & 255u;
        if (failWrite == stallWrites) {
            if (writeFailure == Ambiguous) return false;
            if (writeFailure == ExtraIncrement) counter = (counter + 1) & 255u;
            if (writeFailure == MissingRead) unreadCounter = true;
        }
        return !(failure == RestoreLost && legs && threshold == 0);
    }
    bool waitFor(unsigned n) { speed = n; return running(); }
    bool running() const { return !off && !trip; }
    unsigned position() const { return speed; }
    template<class Bus, class Arm> bool diagRun(Bus &bus, Socket6::DiagLeg &r, Arm arm) {
        CHECK(ready()); CHECK_EQUAL(0, cool); CHECK_EQUAL(r.threshold, threshold);
        if (!legs) observedBeforeFirstMove = stallWrites;
        ++legs; off = false;
        const bool prepared = Socket6::prepareDiag(bus, *this, r);
        const bool ok = prepared && arm();
        r.armed = ok && failure != EarlyEdge;
        if (ok) {
            bool signal = (threshold == 96 && failure != MissedEdge) || failure == ControlEdge;
            r.pulses = signal ? r.armAt + (failure == LateEdge ? 400 : 52) : 4000;
            if (signal) {
                r.edges = 1; r.captured = true; r.edgeAt = r.pulses; trip = failure != LostLatch;
                r.cutCycles = failure == CutSlow ? 46000 : 95;
            }
            r.observed = r.pulses + (failure == ExtraPulse);
        }
        r.latched = trip;
        disable(); r.off = off;
        return ok;
    }
};
TEST(Socket6Unloaded, TwoThresholdsOnePhysicalStopAndNoRearm) {
    DiagRig rig; Socket6::DiagResult r;
    CHECK(Socket6::diagStop(rig, rig, r));
    LONGS_EQUAL(2, rig.legs); LONGS_EQUAL(13, rig.counter); CHECK_FALSE(rig.ready());
    LONGS_EQUAL(4000, r.legs[0].pulses); LONGS_EQUAL(852, r.legs[1].pulses);
    LONGS_EQUAL(0, rig.cool); LONGS_EQUAL(0, rig.threshold);
    CHECK(r.thresholdsRestored && r.motor.disabled && r.motor.restored);
    Socket6::DiagResult again;
    CHECK_FALSE(Socket6::diagStop(rig, rig, again)); LONGS_EQUAL(2, rig.legs);
}
TEST(Socket6Unloaded, NonzeroAndRollingCountersWithRetainedThresholds) {
    for (unsigned start : {0u, 12u, 243u, 252u, 254u, 255u}) {
        for (unsigned status : {0u, 1u}) {
            DiagRig rig; Socket6::DiagResult r;
            rig.counter = start; rig.initialStatus = status;
            rig.cool = 900; rig.threshold = 200;
            CHECK(Socket6::diagStop(rig, rig, r));
            LONGS_EQUAL(start, r.firstIfcnt); LONGS_EQUAL(status, r.firstGstat);
            LONGS_EQUAL((start + 4) % 256, r.baselineCount);
            LONGS_EQUAL((start + 13) % 256, r.finalCount);
            LONGS_EQUAL(3, rig.observedBeforeFirstMove);
            LONGS_EQUAL(4000, r.legs[0].pulses); LONGS_EQUAL(852, r.legs[1].pulses);
            LONGS_EQUAL(0, rig.cool); LONGS_EQUAL(0, rig.threshold);
            CHECK(rig.off && r.thresholdsRestored && r.motor.restored);
        }
    }
}
TEST(Socket6Unloaded, RejectFaultOrInvalidOrChangingStartCountBeforeWrites) {
    for (unsigned i = 0; i < 3; ++i) {
        DiagRig rig; Socket6::DiagResult r;
        if (i == 0) rig.failure = DiagRig::StatusFault;
        if (i == 1) rig.counter = 256;
        if (i == 2) rig.failure = DiagRig::CountChanged;
        CHECK_FALSE(Socket6::diagStop(rig, rig, r));
        const char *stages[] = {"driver_status", "initial_count", "config_count"};
        STRCMP_EQUAL(stages[i], r.motor.stage);
        LONGS_EQUAL(0, rig.writes); LONGS_EQUAL(0, rig.stallWrites); LONGS_EQUAL(0, rig.legs);
    }
}
TEST(Socket6Unloaded, UnconfirmedBaselineNeverPermitsMotionAndAttemptsBothCleanupWrites) {
    for (unsigned index : {1u, 2u}) {
        for (auto fault : {DiagRig::Dropped, DiagRig::Ambiguous, DiagRig::ExtraIncrement, DiagRig::MissingRead}) {
            DiagRig rig; Socket6::DiagResult r;
            rig.counter = 12; rig.cool = 800; rig.threshold = 150;
            rig.failWrite = index; rig.writeFailure = fault;
            CHECK_FALSE(Socket6::diagStop(rig, rig, r));
            STRCMP_EQUAL(index == 1 ? "baseline_cool" : "baseline_sg", r.motor.stage);
            LONGS_EQUAL(0, rig.legs); LONGS_EQUAL(index + 2, rig.stallWrites);
            LONGS_EQUAL(0, rig.cool); LONGS_EQUAL(0, rig.threshold); CHECK(rig.off);
            CHECK(r.motor.restored); LONGS_EQUAL(UINT32_MAX, r.baselineCount);
        }
    }
}
TEST(Socket6Unloaded, ConfigAndRestoreWritesAlsoRequireSingleCounterIncrements) {
    for (unsigned index : {1u, 2u, 3u, 4u}) {
        DiagRig rig; Socket6::DiagResult r;
        rig.counter = 254; rig.mismatchedConfigWrite = index;
        CHECK_FALSE(Socket6::diagStop(rig, rig, r));
        LONGS_EQUAL(index <= 2 ? 0 : 2, rig.legs);
        if (index <= 2) LONGS_EQUAL(0, rig.stallWrites);
        else CHECK_FALSE(r.motor.restored);
        CHECK(rig.off);
    }
}
TEST(Socket6Unloaded, LostPerLegOrCleanupWriteFailsEvenAfterMotion) {
    for (unsigned index : {3u, 4u, 5u, 6u, 7u, 8u, 9u}) {
        DiagRig rig; Socket6::DiagResult r; rig.failWrite = index;
        rig.counter = 255;
        CHECK_FALSE(Socket6::diagStop(rig, rig, r));
        LONGS_EQUAL(index == 3 ? 0 : index <= 6 ? 1 : 2, rig.legs);
        CHECK(rig.off); CHECK(r.motor.restored);
        if (index >= 8) CHECK_FALSE(r.thresholdsRestored);
    }
}
TEST(Socket6Unloaded, RejectUnwitnessedConfigurationAndInvalidStops) {
    for (auto fault : {DiagRig::StatusFault, DiagRig::CountChanged, DiagRig::BadSpeed, DiagRig::NoSeparation,
                       DiagRig::MissedEdge, DiagRig::EarlyEdge, DiagRig::ControlEdge, DiagRig::LateEdge,
                       DiagRig::ExtraPulse, DiagRig::CutSlow, DiagRig::LostLatch, DiagRig::WriteLost,
                       DiagRig::RestoreLost, DiagRig::DriverFault}) {
        DiagRig rig; rig.failure = fault; Socket6::DiagResult r;
        CHECK_FALSE(Socket6::diagStop(rig, rig, r)); CHECK(rig.off);
        if (fault == DiagRig::StatusFault || fault == DiagRig::CountChanged) LONGS_EQUAL(0, rig.legs);
        if (fault == DiagRig::ControlEdge || fault == DiagRig::BadSpeed) LONGS_EQUAL(1, rig.legs);
        LONGS_EQUAL(0, rig.cool); LONGS_EQUAL(0, rig.threshold);
    }
}
namespace yp = Socket6::ProfileY;
struct SearchRig : UnloadedRig {
    bool blocked = false, drift = false, restoreFault = false;
    uint32_t cool = 0, threshold = 0;
    bool authorized() const { return true; }
    bool writeRegister(Socket6::WriteReg reg, unsigned value) {
        if (reg == Socket6::WriteReg::CoolThreshold) cool = value;
        else { threshold = value; if (restoreFault && !value) return false; }
        counter = uint8_t(counter + 1);
        return true;
    }
    template<class Bus> bool profileMove(Bus &bus, const yp::Schedule &plan, yp::Leg &, Socket6::DiagLeg *d) {
        CHECK(off && plan.count == 3000 && threshold == d->threshold && cool == 0);
        off = false;
        if (!bus.writeRegister(Socket6::WriteReg::CoolThreshold, 1000)) return false;
        d->armAt = 280; d->armed = true; d->status = 1u << 30; d->tstep = 750; d->sg = 84;
        d->pulses = blocked ? 1255 : plan.count;
        if (blocked) { d->edgeAt = d->pulses; d->captured = true; d->cutCycles = 410; d->edges = 1; }
        d->observed = d->pulses + drift; off = d->off = true;
        return true;
    }
};
TEST(Socket6Unloaded, YSearchConfirmsBoundedStopsAndNeutralizesThresholdsEvenOnFailure) {
    for (int i = 0; i < 4; ++i) {
        SearchRig rig; yp::Schedule plan; yp::Result r;
        rig.blocked = i != 0; rig.drift = i == 2; rig.restoreFault = i == 3;
        CHECK_EQUAL(i < 2, yp::search(rig, rig, plan, r, {1,24}));
        CHECK(rig.off && rig.cool == 0 && rig.threshold == 0 && r.motor.restored);
    }
}
struct FreeRig : SearchRig {
    int stopLeg = -1;
    bool corruptPhase = false, badWindow = false;
    template<class Bus> bool profileMove(Bus &, const yp::Schedule &plan, yp::Leg &leg, Socket6::DiagLeg *d) {
        CHECK(off && plan.free && cool == 1000 && threshold == 20);
        CHECK_EQUAL(yp::freeDistance(legs), plan.count);
        CHECK_EQUAL(bool(legs % 2), plan.reverse);
        CHECK_EQUAL(plan.count == 720 ? 7589u : 19595u, plan.peak);
        off = false;
        const bool trip = int(legs++) == stopLeg;
        leg.direction = unsigned(plan.reverse);
        leg.edges = trip ? 135 : plan.count;
        leg.motionCycles = plan.plannedCycles;
        d->tstep = badWindow ? 1020 : 270; d->status = 1u << 30;
        d->edges = trip; d->captured = trip; d->observed = leg.edges;
        leg.stage = trip ? "diag" : "speed_window";
        phase = (phase + (plan.reverse ? -8 : 8) * leg.edges + corruptPhase) & 1023u;
        off = d->off = true;
        return true;
    }
};
TEST(Socket6Unloaded, FreeYUsesNormalPlannerIntervalsInBothDirections) {
    for (const auto n : {yp::hopEdges, yp::longEdges}) for (const bool reverse : {false, true}) {
        yp::Schedule socket;
        CHECK(socket.prepare(n, reverse));
        LONGS_EQUAL(n == yp::hopEdges ? 32670648 : 84613368, socket.plannedCycles);
        CoordinatedXyPlanner::PlanRequest request{};
        request.deltaY = reverse ? -int(n) : int(n);
        request.yLimits = {40000, 140000};
        request.timer = {90000000, UINT32_MAX, 2000};
        CoordinatedXyPlanner::CoordinatedXyPlan production;
        CoordinatedXyPlanner::Cursor cursor;
        CHECK(CoordinatedXyPlanner::prepare(request, production) == CoordinatedXyPlanner::PlanStatus::Ready);
        CHECK(CoordinatedXyPlanner::begin(production, cursor) == CoordinatedXyPlanner::TraceStatus::Ready);
        for (unsigned i = 0; i < n; ++i) {
            CoordinatedXyPlanner::EdgeEvent event;
            CHECK(currentEvent(cursor, event) == CoordinatedXyPlanner::TraceStatus::Ready);
            const int error = int(socket.ticks[i]) * 4 - int(event.arr + 1);
            CHECK(error >= -2 && error <= 2);
            completeCurrentEdge(production, cursor);
        }
        CHECK(isComplete(cursor));
    }
}
TEST(Socket6Unloaded, FreeYAlternatesProductionProfilesAndStopsOnAnyFalseTrip) {
    for (int stop = -1; stop < int(yp::freeLegs); ++stop) {
        FreeRig rig; yp::Schedule plan; yp::Result result;
        rig.stopLeg = stop;
        CHECK_EQUAL(stop == -1, yp::freeMoves(rig, rig, plan, result));
        CHECK_EQUAL(stop == -1 ? yp::freeLegs : unsigned(stop+1), result.attempted);
        CHECK_EQUAL(result.attempted, rig.legs);
        CHECK(result.motor.restored && result.motor.disabled && result.neutral);
        CHECK(rig.off && rig.cool == 0 && rig.threshold == 0);
        if (stop != -1) {
            LONGS_EQUAL(135, result.free[stop].edges); LONGS_EQUAL(1, result.free[stop].irq);
            STRCMP_EQUAL("diag", result.free[stop].stage);
        } else LONGS_EQUAL(256, rig.phase);
    }
}
TEST(Socket6Unloaded, FreeYRejectsInactiveStallGuardPhaseLossAndMissingNeutralReceipt) {
    for (unsigned fault = 0; fault < 4; ++fault) {
        FreeRig rig; yp::Schedule plan; yp::Result result;
        rig.badWindow = fault == 0; rig.corruptPhase = fault == 1;
        rig.lostControl = fault == 2; rig.restoreFault = fault == 3;
        CHECK_FALSE(yp::freeMoves(rig, rig, plan, result));
        CHECK_EQUAL(fault < 3 ? 1u : yp::freeLegs, rig.legs);
        CHECK(rig.off && result.motor.restored);
        CHECK_EQUAL(fault != 3, result.neutral);
    }
}
TEST(Socket6Unloaded, YSearchConsumesOrdinalsOnceAndCapsEdgesAndTime) {
    yp::Admission sequence;
    for (unsigned i = 1; i <= yp::maxPulls; ++i) {
        auto p = yp::decode(yp::selectorBase + (i-1)*64 + 24);
        CHECK(!sequence.consume({i+1,24}) && !sequence.consume({i,0}) && !sequence.consume({i,49}));
        CHECK(sequence.consume(p)); CHECK(!sequence.consume(p)); sequence.completed(p);
    }
    CHECK(!sequence.consume({21,24}));
    yp::Schedule plan; CHECK(plan.prepare(3000));
    yp::TravelGuard guard; uint32_t tick = UINT32_MAX - 100;
    for (unsigned i = 0; i < plan.count; ++i) {
        tick += yp::timerDivider * plan.ticks[i]; CHECK(!guard.beforeEdge(i, tick, plan.count));
    }
    STRCMP_EQUAL("edge_cap", guard.beforeEdge(3000, tick, 3000));
    STRCMP_EQUAL("travel_timeout", guard.beforeEdge(10, guard.start + 1620u*180000, 3000));
    STRCMP_EQUAL("contact_timeout", guard.beforeEdge(901, guard.windowStart + 1100u*180000, 3000));
}
struct ProfileRig : UnloadedRig {
    enum Fault { Normal, Frozen, LateRead, BadSG, Timing, DriverFault, Cutoff };
    Fault failure = Normal;
    const yp::Schedule *plan = nullptr;
    unsigned pos = 0, reads = 0;
    uint32_t stampCycles = UINT32_MAX - 1000000u; // wrap during first leg
    int net = 0;
    bool writeRegister(Socket6::WriteReg reg, uint32_t value) {
        CHECK(off); CHECK_EQUAL(0u, value);
        CHECK(reg == Socket6::WriteReg::CoolThreshold || reg == Socket6::WriteReg::StallThreshold);
        counter = (counter + 1) % 256;
        return true;
    }
    void step() {
        stampCycles += yp::timerDivider * plan->ticks[pos++];
    }
    bool running() const { return !off && pos < plan->count && !(failure == Cutoff && reads); }
    bool waitFor(unsigned edge) {
        while (running() && pos < edge) step();
        return running();
    }
    yp::Stamp stamp() const { return {pos, stampCycles, stampCycles - (UINT32_MAX - 1000000u + yp::timerDivider * plan->ticks[0])}; }
    bool read(uint8_t reg, uint32_t &value) {
        if (off) return UnloadedRig::read(reg, value);
        const unsigned elapsed = failure == LateRead ? 16000000 : 6300000; // 35 ms nominal UART read
        const auto started = stampCycles;
        while (failure != Frozen && running() && stampCycles-started + yp::timerDivider * plan->ticks[pos] <= elapsed) step();
        if (failure == Timing) stampCycles += elapsed / 5;
        if (reg == 0x41) {
            ++reads;
            value = failure == BadSG ? 511 : 2u*reads;
        } else if (reg == 0x6f) {
            value = (1u << 30) | (failure == DriverFault ? 4u : 0u);
        } else return false;
        return true;
    }
    template<class Bus> bool profileMove(Bus &bus, const yp::Schedule &profile, yp::Leg &leg) {
        CHECK(off);
        LONGS_EQUAL(0x33020000, chop & 0x3f020000);
        LONGS_EQUAL(0xc0, config & 0x1cf);
        plan = &profile; pos = 0; off = false; ++legs;
        leg.direction = 0;
        bool ok = yp::sampleMove(bus, *this, profile, leg);
        while (ok && running()) step();
        leg.edges = pos;
        net += int(pos);
        phase = (phase + 8 * pos) & 1023u;
        disable();
        return ok;
    }
};
TEST(Socket6Unloaded, FoamPullSamplesBeforeContactThroughTheFinalCompression) {
    ProfileRig rig; yp::Schedule schedule; yp::Result result;
    CHECK(yp::run(rig, rig, schedule, result));
    LONGS_EQUAL(1, result.attempted); LONGS_EQUAL(1, rig.legs);
    LONGS_EQUAL(17, rig.reads); LONGS_EQUAL(2000, rig.net);
    const auto &leg = result.leg;
    LONGS_EQUAL(0, leg.direction); LONGS_EQUAL(2000, leg.edges);
    LONGS_EQUAL(2000, leg.peak); LONGS_EQUAL(25, leg.ramp); LONGS_EQUAL(17, leg.taken);
    uint32_t priorEnd = 0;
    for (unsigned j = 0; j < leg.taken; ++j) {
        const auto &s = leg.samples[j];
        LONGS_EQUAL(1, s.phase);
        LONGS_EQUAL(yp::sampleEdges[j], s.first);
        CHECK(s.startCycles >= priorEnd); priorEnd = s.startCycles + s.cycles;
        LONGS_EQUAL(s.cycles, s.plannedCycles); CHECK(s.last - s.first >= 32);
        if (s.phase == 1) LONGS_EQUAL(90000u*(s.last-s.first), s.cycles);
    }
    CHECK(leg.samples[2].last < 1000);
    CHECK(leg.samples[14].first > 1700 && leg.samples[16].last >= 1960);
    CHECK(rig.off && result.motor.restored && result.motor.disabled);
}
TEST(Socket6Unloaded, LastValidSamplesSurvivePowerCutAndThereIsNoReturnMove) {
    ProfileRig rig; rig.failure = ProfileRig::Cutoff; yp::Schedule plan; yp::Result result;
    CHECK_FALSE(yp::run(rig, rig, plan, result));
    LONGS_EQUAL(1, rig.legs); LONGS_EQUAL(1, result.leg.taken);
    CHECK(result.leg.samples[0].plannedCycles > 0);
    CHECK(rig.off && rig.net < 2000 && rig.net > 0);
}
TEST(Socket6Unloaded, YProfileRejectsLostMotionBadLoadAndMismeasuredSpeedBeforeNextLeg) {
    for (auto fault : {ProfileRig::Frozen, ProfileRig::LateRead, ProfileRig::BadSG, ProfileRig::Timing,
                       ProfileRig::DriverFault, ProfileRig::Cutoff}) {
        ProfileRig rig; rig.failure = fault; yp::Schedule schedule; yp::Result result;
        CHECK_FALSE(yp::run(rig, rig, schedule, result)); LONGS_EQUAL(1, result.attempted);
        CHECK(rig.off && result.motor.restored && result.motor.disabled);
    }
}

TEST(Socket6Unloaded, CushionTimerLimitsOutwardEdgesAndDurationWithoutUartOrDiag) {
    yp::Schedule plan;
    CHECK(plan.prepare());
    yp::TravelGuard guard;
    uint32_t now = UINT32_MAX - 123456u;
    for (unsigned i = 0; i < plan.count; ++i) {
        now += yp::timerDivider * plan.ticks[i];
        CHECK(guard.beforeEdge(i, now) == nullptr);
    }
    STRCMP_EQUAL("edge_cap", guard.beforeEdge(plan.count, now));
    CHECK(now - guard.windowStart < yp::windowMs * (yp::coreHz / 1000));
    CHECK(now - guard.start < yp::travelMs * (yp::coreHz / 1000));
    STRCMP_EQUAL("contact_timeout", guard.beforeEdge(yp::windowEdge + 1,
        guard.windowStart + yp::windowMs * (yp::coreHz / 1000)));
    STRCMP_EQUAL("travel_timeout", guard.beforeEdge(1, guard.start + yp::travelMs * (yp::coreHz / 1000)));
}

struct SweepRig : UnloadedRig {
    enum Fault { None, Late, NoSteps, SerialLoss, Standstill, SpreadCycle, DriverFault,
                 WrongSpeed, BadResult, LostLease, BadPhase };
    Fault failure = None;
    Socket6::PulseTrain train;
    unsigned hz = 0, reads = 0;
    bool paired = false, dropNeutral = false;
    Socket6::YLimitProof *physicalLimit = nullptr;
    int net = 0;
    bool writeRegister(Socket6::WriteReg reg, uint32_t value) {
        CHECK(off); LONGS_EQUAL(0, value);
        CHECK(reg == Socket6::WriteReg::CoolThreshold || reg == Socket6::WriteReg::StallThreshold);
        if (!dropNeutral) counter = (counter + 1) % 256;
        return true;
    }
    bool active = false;
    uint32_t position() const { return train.rises; }
    bool running() const { return active && !(failure == LostLease && reads >= 2) &&
                                  (!physicalLimit || physicalLimit->clear(false)); }
    void advance() {
        train.credit = 40;
        if (physicalLimit && legs == 2 && position() == 100) {
            physicalLimit->edge(true, 3000);
            physicalLimit->edge(false, 3001);
        }
        auto action = train.tick(running());
        if (action == Socket6::PulseTrain::Action::Finish || action == Socket6::PulseTrain::Action::Abort)
            active = false;
    }
    bool waitFor(unsigned target) {
        if (failure == Late) target += hz / 10;
        while (running() && position() < target) advance();
        return running();
    }
    bool read(uint8_t reg, uint32_t &value) {
        if (off) return UnloadedRig::read(reg, value);
        if (failure == SerialLoss || !running()) return false;
        // Simulate 30 ms of register traffic with the STEP timer still running.
        if (failure != NoSteps)
            for (unsigned n = 0; n < 2 * hz * 30 / 1000; ++n) advance();
        switch (reg) {
        case 0x12: value = failure == WrongSpeed ? 0xfffff : 12000000 / (hz * 16); break;
        case 0x6f:
            value = failure == SpreadCycle ? 0 : 1u << 30;
            if (failure == Standstill) value |= 1u << 31;
            if (failure == DriverFault) value |= 4;
            break;
        case 0x41: value = failure == BadResult ? 511 : (reads % 2 ? 510 : 0); ++reads; break;
        default: return false;
        }
        return true;
    }
    template<class Bus> bool plateau(Bus &bus, unsigned speed, Socket6::SpeedRecord &r, bool reverse) {
        CHECK(off); CHECK_EQUAL(Socket6::sweepHz[paired ? legs / 2 : legs], speed);
        CHECK_EQUAL(bool(paired && legs % 2), reverse); ++legs;
        hz = speed;
        active = true; off = false;
        train.rises = 0; train.high = false; train.settle = 0; train.limit = 2 * hz;
        bool ok = Socket6::collectLoad(bus, *this, hz, r);
        while (ok && running()) advance();
        r.pulses = position(); disable();
        int travel = int(r.pulses) * (reverse ? -1 : 1);
        net += travel;
        phase = (phase + travel * 16 + (failure == BadPhase)) & 1023u;
        return ok;
    }
};
TEST(Socket6Unloaded, RecordsOnlyMovingSamplesAtThreeFixedSpeeds) {
    SweepRig rig;
    Socket6::SweepResult r;
    CHECK(Socket6::sweep(rig, rig, r));
    LONGS_EQUAL(24, rig.reads); LONGS_EQUAL(4, rig.writes);
    for (unsigned leg = 0; leg < 3; ++leg) {
        auto &p = r.speeds[leg];
        LONGS_EQUAL(8, p.taken); LONGS_EQUAL(Socket6::sweepHz[leg] * 2, p.pulses);
        for (unsigned i = 0; i < 8; ++i) {
            LONGS_EQUAL(i % 2 ? 510 : 0, p.samples[i].sg);
            CHECK(p.samples[i].last > p.samples[i].first);
        }
    }
    CHECK(rig.off && r.motor.restored && r.motor.disabled);
}
TEST(Socket6Unloaded, InvalidAcquisitionStopsBeforeAnotherPlateauAndRestores) {
    for (auto fault : {SweepRig::Late, SweepRig::NoSteps, SweepRig::SerialLoss, SweepRig::Standstill,
                       SweepRig::SpreadCycle, SweepRig::DriverFault, SweepRig::WrongSpeed, SweepRig::BadResult,
                       SweepRig::LostLease, SweepRig::BadPhase}) {
        SweepRig rig;
        rig.failure = fault;
        Socket6::SweepResult r;
        CHECK_FALSE(Socket6::sweep(rig, rig, r)); LONGS_EQUAL(1, r.attempted);
        CHECK(rig.off && r.motor.restored && r.motor.disabled);
        LONGS_EQUAL(0x183, rig.config); LONGS_EQUAL(0x30000053, rig.chop);
    }
}
TEST(Socket6Unloaded, PairedYSweepMeasuresBothDirectionsAndRequiresNeutralThresholds) {
    SweepRig rig; rig.paired = true;
    Socket6::YSweep result;
    CHECK(Socket6::ySweep(rig, rig, result)); LONGS_EQUAL(6, result.attempted);
    LONGS_EQUAL(48, rig.reads); LONGS_EQUAL(0, rig.net); CHECK(rig.off);
    SweepRig stale; stale.paired = true; stale.dropNeutral = true;
    Socket6::YSweep failed;
    CHECK_FALSE(Socket6::ySweep(stale, stale, failed)); LONGS_EQUAL(0, failed.attempted); CHECK(stale.off);
}
TEST(Socket6Unloaded, YSwitchDuringFirstReturnCutsRemainingTravelAndSkipsFasterPairs) {
    Socket6::YLimitProof limit;
    limit.begin(false); limit.edge(true, 100); limit.edge(false, 300);
    CHECK(limit.arm(false, 600));
    SweepRig rig; rig.paired = true; rig.physicalLimit = &limit;
    Socket6::YSweep result;
    CHECK_FALSE(Socket6::ySweep(rig, rig, result));
    LONGS_EQUAL(2, result.attempted); LONGS_EQUAL(1000, result.speeds[0].pulses);
    LONGS_EQUAL(100, result.speeds[1].pulses); LONGS_EQUAL(0, result.speeds[2].pulses);
    CHECK(rig.off && result.motor.restored); CHECK_FALSE(limit.clear(false));
}
TEST(Socket6Unloaded, YRequiresDriverDirectionReadbackWithBridgeOff) {
    struct Pins {
        uint32_t input = 0x21000001u;
        bool read(uint8_t reg, uint32_t &value) { CHECK_EQUAL(6, reg); value = input; return true; }
    } bus;
    Socket6::SpeedRecord leg;
    CHECK(Socket6::checkYDirection(bus, false, leg)); LONGS_EQUAL(0, leg.direction);
    CHECK_FALSE(Socket6::checkYDirection(bus, true, leg));
    bus.input |= 1u << 9;
    CHECK(Socket6::checkYDirection(bus, true, leg)); LONGS_EQUAL(1, leg.direction);
    bus.input &= ~1u;
    CHECK_FALSE(Socket6::checkYDirection(bus, true, leg));
}
TEST(Socket6Unloaded, PhysicalYLimitMustBeExercisedAndLatchesEvenBetweenLegs) {
    Socket6::YLimitProof limit;
    limit.begin(true); CHECK_FALSE(limit.arm(false, 1000));
    limit.begin(false); limit.edge(true, 10); limit.edge(false, 16); // contact bounce
    CHECK_FALSE(limit.arm(false, 1000));
    limit.edge(true, 1010); limit.edge(false, 1300);
    CHECK_FALSE(limit.arm(false, 1301)); CHECK_FALSE(limit.arm(true, 1500));
    CHECK(limit.arm(false, 1500)); CHECK(limit.clear(false)); CHECK_FALSE(limit.clear(true));
    Socket6::PulseTrain train; train.settle = 0;
    CHECK(train.tick(limit.clear(false)) == Socket6::PulseTrain::Action::Rise);
    limit.edge(true, 1510); limit.edge(false, 1520);
    CHECK(train.tick(limit.clear(false)) == Socket6::PulseTrain::Action::Abort);
    CHECK_FALSE(limit.arm(false, 2010)); LONGS_EQUAL(1, train.rises);
}
struct Chip {
    uint32_t pins = 0x21000001, config = 0xc1;
    uint8_t counter = 255;
    unsigned writes = 0;
    bool missing = false, dropFirst = false, ambiguous = false, dropRestore = false, staleCount = false;
    bool read(uint8_t reg, uint32_t &value) {
        if (missing) return false;
        switch (reg) {
        case 6: value = pins; break;
        case 0: value = config; break;
        case 2: value = counter; break;
        default: return false;
        }
        return true;
    }
    bool writeConfig(uint32_t value) {
        ++writes;
        if (writes == 2 && dropRestore) return false;
        if (writes == 1 && dropFirst) return true;
        config = value;
        if (!staleCount) ++counter;
        return !(writes == 1 && ambiguous);
    }
};
}
TEST_GROUP(Socket6Config) { Chip chip; Socket6::Result result; };
TEST(Socket6Config, KnownDatagramsAndStrictReplyIdentity) {
    const uint8_t gconfRead[] = {5,0,0};
    BYTES_EQUAL(0x48, Socket6::crc(gconfRead, 3));
    uint8_t read[4], write[8];
    Socket6::readFrame(6, read); Socket6::configFrame(0x1c1, write);
    const uint8_t readExpected[] = {5,0,6,0x6f};
    const uint8_t writeExpected[] = {5,0,0x80,0,0,1,0xc1,0x7f};
    MEMCMP_EQUAL(readExpected, read, 4); MEMCMP_EQUAL(writeExpected, write, 8);
    uint8_t response[] = {5,255,6,0x21,0,0,1,0xc8};
    uint32_t value = 0;
    CHECK(Socket6::decode(response, 6, value));
    UNSIGNED_LONGS_EQUAL(0x21000001u, value);
    CHECK_FALSE(Socket6::decode(response, 2, value));
    response[1] = 0; response[7] = Socket6::crc(response, 7);
    CHECK_FALSE(Socket6::decode(response, 6, value));
    response[1] = 255; response[7] = Socket6::crc(response, 7) ^ 1;
    CHECK_FALSE(Socket6::decode(response, 6, value));
}
TEST(Socket6Config, VerifiesChangeWrapAndRestoresTheOriginalSettings) {
    CHECK(Socket6::check(chip, result));
    LONGS_EQUAL(0x1c1, result.observed); LONGS_EQUAL(0xc1, chip.config);
    LONGS_EQUAL(0, result.after); LONGS_EQUAL(1, result.finalCount);
    CHECK(result.restored); LONGS_EQUAL(2, chip.writes);
}
TEST(Socket6Config, AbsentWrongFamilyEnabledWrongAddressStepOrDiagPreventsWrites) {
    const uint32_t bad[] = {0x20000001, 0x21000000, 0x21000005, 0x21000009, 0x21000081, 0x21000011};
    for (auto pins : bad) {
        chip.pins = pins;
        CHECK_FALSE(Socket6::check(chip, result)); LONGS_EQUAL(0, chip.writes);
    }
    chip.missing = true; CHECK_FALSE(Socket6::check(chip, result)); LONGS_EQUAL(0, chip.writes);
}
TEST(Socket6Config, UnacceptedOrAmbiguousWriteFailsAndRestores) {
    chip.dropFirst = true; CHECK_FALSE(Socket6::check(chip, result)); CHECK(result.restored);
    chip = Chip(); chip.ambiguous = true;
    CHECK_FALSE(Socket6::check(chip, result)); CHECK(result.restored); LONGS_EQUAL(0xc1, chip.config);
}
TEST(Socket6Config, StaleCounterAndFailedRestoreCannotPass) {
    chip.staleCount = true; CHECK_FALSE(Socket6::check(chip, result));
    chip = Chip(); chip.dropRestore = true;
    CHECK_FALSE(Socket6::check(chip, result)); CHECK_FALSE(result.restored); LONGS_EQUAL(2, chip.writes);
}

namespace {
// Synthetic carrier clock is independent of the receiver's sampling phase.
// When both ends release the wire, the carrier pulldown reads LOW.
struct Wire {
    static constexpr uint32_t bit = 100;
    uint32_t clock = 0xffff0000u, claim = 0, handoff = 0;
    uint32_t delay = 8 * bit, peerBit = bit, failAt = 0, taskWakeDelay = 0;
    uint8_t reply[8] = {5, 255, 6, 0x21, 0, 0, 1, 0xc8};
    unsigned available = 8, count = 0;
    bool output = false, latch = false, released = false;
    bool highPreamble = false, shortLow = false, badStop = false;
    bool bits[80]{};
    uint32_t times[80]{};
    uint32_t now() const { return clock; }
    const char *pause(uint32_t duration) { clock += duration; return nullptr; }
    void startHigh() { CHECK_FALSE(output); claim = clock; output = latch = true; }
    void drive(bool high) {
        CHECK(output); CHECK(count < 80);
        times[count] = clock; bits[count++] = latch = high;
    }
    void release() { if (output) handoff = clock; released = true; output = false; }
    const char *clockFrame(Socket6::ClockedFrame &frame, uint32_t quarter, uint32_t &late) {
        for (unsigned i = 0; i < 1600; ++i, clock += quarter) {
            if (failAt && clock == failAt) {
                late = quarter;
                release();
                return frame.transmitting() ? "tx_time" : "rx_time";
            }
            if (frame.tick(*this)) { clock += taskWakeDelay; return nullptr; }
        }
        return "timer_timeout";
    }
    bool level() const {
        if (output) return latch && !shortLow;
        const uint32_t elapsed = clock - handoff;
        if (!released || elapsed < delay) return released && highPreamble;
        const unsigned pos = (elapsed - delay) / peerBit;
        if (pos >= 10 * available) return available == 8 && pos < 84;
        const unsigned b = pos % 10;
        if (b == 0) return false;
        if (b == 9) return !(badStop && pos == 29);
        return (reply[pos / 10] >> (b - 1)) & 1;
    }
    void verifyTx(const uint8_t *bytes, unsigned size) const {
        CHECK_FALSE(output); CHECK(released);
        UNSIGNED_LONGS_EQUAL(size * 10, count);
        CHECK(times[0] - claim >= 80 * bit);
        for (unsigned i = 0; i < count; ++i) {
            UNSIGNED_LONGS_EQUAL(i * bit, times[i] - times[0]);
            const unsigned frame = 0x200u | (unsigned(bytes[i / 10]) << 1);
            LONGS_EQUAL((frame >> (i % 10)) & 1, bits[i]);
        }
        UNSIGNED_LONGS_EQUAL(size * 10 * bit, handoff - times[0]);
    }
};
}
namespace {
struct PauseClock {
    const char *guard = nullptr;
    bool expire = false;
    mutable uint32_t cycles = 0xfffffff0u, ms = 0xfffffff0u;
    const char *service() const { return guard; }
    uint32_t now() const { return cycles++; }
    uint32_t millis() const {
        const uint32_t value = ms;
        if (expire) ms += 25;
        return value;
    }
};

struct FaultWire : Wire {
    unsigned failedWait = 0, lowSample = 0, waits = 0, samples = 0;
    PauseClock pauseClock;
    const char *pause(uint32_t duration) {
        if (++waits == failedWait) return Socket6::uartPause(pauseClock, duration);
        return Wire::pause(duration);
    }
    bool level() {
        if (output && ++samples == lowSample) return false;
        return Wire::level();
    }
};
}

TEST_GROUP(Socket6Uart) {};
namespace {
// Time in Wire's 100 units per 19,200-baud bit. TIM8 runs independently
// every 250 us. Start mid-leg, just before the TSTEP transaction.
struct SupervisedWire : Wire {
    static constexpr unsigned tickUnits = bit * 19200 / 4000;
    static constexpr unsigned unitsPerMs = tickUnits * 4;
    Socket6::PulseTrain train;
    Socket6::PendingProgress pending;
    unsigned elapsed = 0, remainder = 0, waits = 0, progressDelayMs = 8;
    bool stopped = false, deferred = false;
    SupervisedWire() {
        train.settle = 0;
        train.limit = Socket6::diagLimit;
        train.rises = 870;
        train.credit = 80;
        reply[2] = 0x12;
        reply[3] = reply[4] = 0;
        reply[5] = 1; reply[6] = 0x78; // TSTEP = 376
        reply[7] = Socket6::crc(reply, 7);
    }
    void advance(unsigned duration) {
        elapsed += duration;
        remainder += duration;
        while (remainder >= tickUnits) {
            remainder -= tickUnits;
            if (!stopped) stopped = train.tick(true) == Socket6::PulseTrain::Action::Abort;
        }
        clock += duration;
    }
    const char *pause(uint32_t duration) {
        // The 200 ms report comes due at the first HIGH check, just after
        // the 256-bit quiet wait. Hold the communications task off the wire
        // for the same delay in the deferred case.
        if (++waits == 2) {
            if (deferred) pending.post(42, 17, elapsed / unitsPerMs);
            else advance(progressDelayMs * unitsPerMs);
        }
        if (stopped) return "motion_off";
        train.credit = 80;
        advance(duration);
        return nullptr;
    }
    const char *clockFrame(Socket6::ClockedFrame &frame, uint32_t quarter, uint32_t &) {
        for (unsigned tick = 0; tick < 1600; ++tick) {
            if (tick % 76 == 0) { // Supervise about every millisecond while TIM11 clocks the UART.
                if (stopped) return "motion_done";
                train.credit = 80;
            }
            if (frame.tick(*this)) return nullptr;
            advance(quarter);
        }
        return "timer_timeout";
    }
};
}
TEST(Socket6Uart, InlineProgressOverlappingTstepQuietWaitExhaustsStepCredit) {
    SupervisedWire wire;
    Socket6::Uart<SupervisedWire> bus(wire, Wire::bit / 4);
    uint32_t value = 0;
    CHECK_FALSE(bus.read(0x12, value));
    STRCMP_EQUAL("motion_off", bus.firstFailure.reason);
    STRCMP_EQUAL("rise", bus.firstFailure.phase); LONGS_EQUAL(0x12, bus.firstFailure.op);
    CHECK(wire.stopped); LONGS_EQUAL(910, wire.train.rises);
    LONGS_EQUAL(0, wire.train.credit); LONGS_EQUAL(0, wire.count);
}
TEST(Socket6Uart, BusyStatusSenderDoesNotBlockTstepOrRefreshWatchdogCredit) {
    SupervisedWire wire;
    wire.deferred = true;
    Socket6::Uart<SupervisedWire> bus(wire, Wire::bit / 4);
    uint32_t value = 0;
    CHECK(bus.read(0x12, value)); LONGS_EQUAL(376, value); CHECK_FALSE(wire.stopped);

    // Simulate a 50 ms UART mutex hold from the start of the read. The
    // motor supervisor keeps running while the pending notice waits.
    while (wire.elapsed < 50 * wire.unitsPerMs) {
        CHECK(wire.pause(wire.unitsPerMs) == nullptr);
    }
    Socket6::ProgressNotice notice;
    CHECK(wire.pending.take(50, notice)); LONGS_EQUAL(42, notice.run);
    LONGS_EQUAL(17, notice.seq); LONGS_EQUAL(13, notice.tick);
    CHECK(!wire.pending.take(50, notice)); CHECK_FALSE(wire.stopped);

    // Lose the supervising task completely while the status task can still
    // transmit. No further credit comes from sending the pending report.
    const unsigned credit = wire.train.credit, before = wire.train.rises;
    uint8_t frame[100];
    CHECK(notice.encode(frame, sizeof(frame)) > 0);
    LONGS_EQUAL(credit, wire.train.credit);
    wire.advance((credit + 1) * wire.tickUnits);
    CHECK(wire.stopped); CHECK(wire.train.rises - before <= 40);
    const unsigned atStop = wire.train.rises;
    wire.advance(50 * wire.unitsPerMs); LONGS_EQUAL(atStop, wire.train.rises);
}
TEST(Socket6Uart, OnlyFreshRunBoundProgressCanSolicitLeaseRenewal) {
    Socket6::PendingProgress pending;
    Socket6::ProgressNotice notice;
    CHECK_FALSE(pending.take(1, notice));
    pending.post(42, 17, 10); pending.cancel();
    CHECK_FALSE(pending.take(11, notice));
    pending.post(42, 17, 100);
    CHECK_FALSE(pending.take(300, notice)); CHECK_FALSE(pending.take(301, notice));
    pending.post(42, 17, 310);
    pending.post(51, 19, 0xfffffffeu);
    CHECK(pending.take(3, notice));
    uint8_t payload[96], frame[100], expected[100];
    const size_t len = DiagnosticResultEmitter::buildResultPayload(payload, sizeof(payload),
        19, 51, 0, "selftest_progress", true, "kind=progress;stage=socket6_motor", 0xfffffffeu);
    const size_t frameLen = CommCodec::encodeFrame(payload, static_cast<uint8_t>(len), expected, sizeof(expected));
    LONGS_EQUAL(frameLen, notice.encode(frame, sizeof(frame)));
    MEMCMP_EQUAL(expected, frame, frameLen); CHECK_FALSE(pending.take(4, notice));

    // A queued or transmitted report alone cannot renew the Pi's lease.
    ServiceMotionLease lease;
    lease.begin(51, 0); lease.confirm(0);
    for (unsigned ms = 200; ms <= 1600; ms += 200) {
        pending.post(51, 19, ms);
        CHECK(pending.take(ms, notice));
        CHECK_EQUAL(ms < 1500, lease.live(ms));
    }
    lease.confirm(1600); CHECK_FALSE(lease.live(1600));
}
TEST(Socket6Uart, DeferredTstepReadLetsSensitiveLegArmAndAcceptSimulatedDiag) {
    struct Rig : DiagRig {
        SupervisedWire wire;
        bool read(uint8_t reg, uint32_t &value) {
            if (reg != 0x12 || legs != 2 || off) return DiagRig::read(reg, value);
            Socket6::Uart<SupervisedWire> uart(wire, Wire::bit / 4);
            const bool ok = uart.read(reg, value);
            speed = wire.train.rises;
            return ok;
        }
    };
    for (bool deferred : {false, true}) {
        Rig rig; rig.wire.deferred = deferred;
        Socket6::DiagResult result;
        CHECK_EQUAL(deferred, Socket6::diagStop(rig, rig, result));
        CHECK(Socket6::validStop(result.legs[0]));
        CHECK_EQUAL(deferred, result.legs[1].armed);
        LONGS_EQUAL(deferred ? 1 : 0, result.legs[1].edges);
        CHECK(result.thresholdsRestored && result.motor.restored && result.motor.disabled);
        LONGS_EQUAL(deferred ? 13 : 12, result.finalCount);
    }
}
TEST(Socket6Uart, TstepLowLineIsReportedOnlyAfterAnActualLowSample) {
    for (unsigned point : {1u, 2u}) {
        FaultWire wire; wire.lowSample = point;
        Socket6::Uart<FaultWire> bus(wire, 25);
        uint32_t value = 1234;
        CHECK_FALSE(bus.read(0x12, value));
        STRCMP_EQUAL("line_low", bus.firstFailure.reason);
        STRCMP_EQUAL(point == 1 ? "rise" : "hold", bus.firstFailure.phase);
        LONGS_EQUAL(0x12, bus.firstFailure.op); LONGS_EQUAL(1234, value);
        LONGS_EQUAL(point, wire.samples); LONGS_EQUAL(0, wire.count); CHECK(wire.released && !wire.output);
        CHECK(bus.writeConfig(0xc1)); // Ordinary cleanup cannot replace the first failure.
        STRCMP_EQUAL("line_low", bus.firstFailure.reason); LONGS_EQUAL(0x12, bus.firstFailure.op);
    }
}
TEST(Socket6Uart, GuardAndTimeLimitRetainTheirCauseWithoutSamplingTheLine) {
    const char *phases[] = {"quiet", "rise", "hold"};
    for (unsigned point : {1u, 2u, 3u}) {
        for (bool timing : {false, true}) {
            FaultWire wire; wire.failedWait = point;
            wire.pauseClock.expire = timing;
            wire.pauseClock.guard = timing ? nullptr : "motion_done";
            Socket6::Uart<FaultWire> bus(wire, 25);
            uint32_t value = 1234;
            CHECK_FALSE(bus.read(0x12, value));
            STRCMP_EQUAL(timing ? "wait_timeout" : "motion_done", bus.firstFailure.reason);
            STRCMP_EQUAL(phases[point-1], bus.firstFailure.phase); LONGS_EQUAL(0x12, bus.firstFailure.op);
            LONGS_EQUAL(point == 3 ? 1 : 0, wire.samples); LONGS_EQUAL(0, wire.count);
            LONGS_EQUAL(1234, value); CHECK_FALSE(wire.output); CHECK_EQUAL(point != 1, wire.released);
            CHECK(bus.writeConfig(0xc1)); STRCMP_EQUAL(phases[point-1], bus.firstFailure.phase);
        }
    }
    PauseClock healthy;
    CHECK(Socket6::uartPause(healthy, 40) == nullptr); // CYCCNT rolls over mid-wait.
}
TEST(Socket6Uart, SensitiveSpeedReadFailurePreservesControlAndCleanup) {
    struct Rig : DiagRig {
        FaultWire wire;
        Socket6::Uart<FaultWire> uart{wire, 25};
        bool read(uint8_t reg, uint32_t &v) {
            if (reg == 0x12 && legs == 2 && !off) return uart.read(reg, v);
            return DiagRig::read(reg, v);
        }
    };
    for (unsigned fault = 0; fault < 3; ++fault) {
        Rig rig; Socket6::DiagResult r; rig.counter = 12;
        if (fault == 0) rig.wire.lowSample = 2;
        else {
            rig.wire.failedWait = 3;
            rig.wire.pauseClock.expire = fault == 1;
            rig.wire.pauseClock.guard = fault == 2 ? "motion_done" : nullptr;
        }
        CHECK_FALSE(Socket6::diagStop(rig, rig, r));
        const char *causes[] = {"line_low", "wait_timeout", "motion_done"};
        STRCMP_EQUAL(causes[fault], rig.uart.firstFailure.reason);
        STRCMP_EQUAL("hold", rig.uart.firstFailure.phase); LONGS_EQUAL(0x12, rig.uart.firstFailure.op);
        CHECK(Socket6::validStop(r.legs[0])); CHECK_FALSE(r.legs[1].armed); LONGS_EQUAL(0, r.legs[1].edges);
        CHECK(r.thresholdsRestored && r.motor.restored && r.motor.disabled); LONGS_EQUAL(24, r.finalCount);
    }
}
TEST(Socket6Uart, StepTimerRecordsOnlyItsFirstStop) {
    const char *causes[] = {"budget", "step_timing", "diag_input", "credit"};
    for (unsigned i = 0; i < 4; ++i) {
        Socket6::DiagLeg leg;
        leg.recordStepStop(i == 0, i != 1, i != 2, 47000);
        leg.recordTimerStop("diag_irq");
        STRCMP_EQUAL(causes[i], leg.timerStop); LONGS_EQUAL(47000, leg.stopInterval);
    }
    Socket6::DiagLeg leg; leg.recordTimerStop("diag_irq");
    leg.recordStepStop(false, false, false, 70000);
    STRCMP_EQUAL("diag_irq", leg.timerStop); LONGS_EQUAL(0, leg.stopInterval);
}
TEST(Socket6Uart, ReadsPulledLowTurnaroundAndHighPreambleAtDifferentPhasesAndBauds) {
    const uint8_t request[] = {5,0,6,0x6f};
    for (bool preamble : {false, true}) for (unsigned delay : {8u, 120u})
        for (unsigned phase : {0u, 7u, 24u, 62u}) for (unsigned period : {99u, 100u, 101u}) {
            Wire wire;
            wire.clock = 0xffff8000u; // cross timer wrap during the transaction
            const uint32_t start = wire.clock;
            wire.highPreamble = preamble; wire.delay = delay * wire.bit + phase;
            wire.peerBit = period;
            wire.taskWakeDelay = 12 * wire.bit; // task wakes well after the interrupt capture
            Socket6::Uart<Wire> bus(wire, 25);
            uint32_t value = 0;
            CHECK(bus.read(6, value)); UNSIGNED_LONGS_EQUAL(0x21000001u, value);
            CHECK(wire.claim - start >= 256 * wire.bit);
            wire.verifyTx(request, sizeof(request));
            CHECK(wire.clock - wire.handoff >= wire.delay + 84 * period);
        }
}
TEST(Socket6Uart, WriteDrivesEveryBitAndReleasesAtTheFinalStop) {
    Wire wire;
    Socket6::Uart<Wire> bus(wire, 25);
    const uint8_t request[] = {5,0,0x80,0,0,1,0xc1,0x7f};
    CHECK(bus.writeConfig(0x1c1));
    wire.verifyTx(request, sizeof(request));
}
TEST(Socket6Uart, NextWriteWaitsOutAnAlreadyRequestedLateReply) {
    Wire wire;
    wire.delay = 120 * wire.bit;
    const uint32_t first = wire.now() + (256 + 80) * wire.bit + 25;
    wire.failAt = first + 40 * wire.bit + 25; // abort during reply acquisition
    Socket6::Uart<Wire> bus(wire, 25);
    uint32_t value = 0;
    CHECK_FALSE(bus.read(6, value)); CHECK_FALSE(wire.output);
    const uint32_t previousHandoff = wire.handoff;
    wire.count = 0;
    CHECK(bus.writeConfig(0xc1));
    STRCMP_EQUAL("rx_time", bus.firstFailure.reason);
    LONGS_EQUAL(6, bus.firstFailure.op);
    CHECK(wire.claim - previousHandoff > wire.delay + 84 * wire.peerBit);
    CHECK_FALSE(wire.output);
}
TEST(Socket6Uart, MissingTruncatedMisframedOrCorruptRepliesLeavePinReleased) {
    for (unsigned fault = 0; fault < 6; ++fault) {
        Wire wire;
        switch (fault) {
        case 0: wire.available = 0; break;
        case 1: wire.available = 4; break;
        case 2: wire.badStop = true; break;
        case 3: wire.reply[0] = 0; break;
        case 4: wire.reply[7] ^= 1; break;
        case 5: wire.reply[2] = 2; wire.reply[7] = Socket6::crc(wire.reply, 7); break;
        }
        Socket6::Uart<Wire> bus(wire, 25);
        uint32_t value = 0x1234u;
        CHECK_FALSE(bus.read(6, value)); UNSIGNED_LONGS_EQUAL(0x1234u, value);
        CHECK(bus.firstFailure.reason != nullptr);
        if (fault == 0) {
            STRCMP_EQUAL("no_sync", bus.firstFailure.reason);
            LONGS_EQUAL(0, bus.firstFailure.syncHigh);
            LONGS_EQUAL(528, bus.firstFailure.syncLow);
        }
        if (fault == 2) STRCMP_EQUAL("rx_stop", bus.firstFailure.reason);
        if (fault == 4) STRCMP_EQUAL("crc", bus.firstFailure.reason);
        if (fault == 5) STRCMP_EQUAL("header", bus.firstFailure.reason);
        CHECK_FALSE(wire.output);
        CHECK(wire.clock - wire.handoff < 300 * wire.bit);
    }
}
TEST(Socket6Uart, FailedHighOrMissedTimerTicksReleaseThePin) {
    for (unsigned fault = 0; fault < 5; ++fault) {
        Wire wire;
        const uint32_t first = wire.now() + (256 + 80) * wire.bit + 25;
        if (fault == 0) wire.shortLow = true;
        if (fault == 1) wire.failAt = first + 12 * wire.bit;
        if (fault == 2) wire.failAt = first + 39 * wire.bit;
        if (fault == 3) wire.failAt = first + 40 * wire.bit;
        if (fault == 4) wire.failAt = first + 40 * wire.bit + 25;
        Socket6::Uart<Wire> bus(wire, 25);
        uint32_t value = 0;
        CHECK_FALSE(bus.read(6, value)); CHECK(wire.released);
        const char *reasons[] = {"line_low","tx_time","tx_time","tx_time","rx_time"};
        STRCMP_EQUAL(reasons[fault], bus.firstFailure.reason);
        CHECK_FALSE(wire.output);
        if (wire.shortLow) LONGS_EQUAL(0, wire.count);
    }
}
