#pragma once
#include "Socket6Diag.h"
#include "CoordinatedXyPlanner.h"
#include "MotionUnitScale.h"

namespace Socket6 { namespace ProfileY {
constexpr unsigned travelEdges = 2000, cruiseHz = 2000;
constexpr unsigned coreHz = 180000000, timerDivider = 8, timerHz = coreHz / timerDivider;
// Arm at nominal 9 mm, before the 10 mm gap closes. Both deadlines run in TIM8.
constexpr unsigned windowEdge = 900, windowMs = 600, travelMs = 1120;
struct TravelGuard {
    uint32_t start = 0, windowStart = 0;
    const char *beforeEdge(unsigned emitted, uint32_t now) {
        if (emitted >= travelEdges) return "edge_cap";
        if (!emitted) start = now;
        if (emitted == windowEdge) windowStart = now;
        if (now - start >= travelMs * (coreHz / 1000)) return "travel_timeout";
        if (emitted >= windowEdge && now - windowStart >= windowMs * (coreHz / 1000)) return "contact_timeout";
        return nullptr;
    }
};
constexpr unsigned acceleration = 140000;
static_assert(TMC2208Configuration::kMres == 3 && TMC2208Configuration::buildValues().doubleEdge &&
              TMC2208Configuration::preservesMres2PhysicalAcceleration(acceleration) &&
              MotionUnitScale::logicalUnitsPerCoordinatedActiveEdge() == 1,
              "Review the socket6 profile if production STEP semantics change");

// Trigger positions leave room for one 35 ms UART transaction inside each phase.
constexpr unsigned sampleEdges[] = {100, 450, 770, 850, 930, 1010, 1090, 1170, 1250, 1330, 1410, 1490, 1570, 1650, 1730, 1810, 1890};
constexpr unsigned sampleCount = sizeof(sampleEdges) / sizeof(sampleEdges[0]);
struct Sample {
    unsigned phase = 0, first = 0, last = 0;
    uint32_t sg = 0, cycles = 0, plannedCycles = 0, startCycles = 0;
};
struct Leg {
    Sample samples[sampleCount]{};
    unsigned direction = 2, taken = 0, edges = 0, peak = 0, ramp = 0;
    uint32_t m0 = 0, m1 = 0, status = 0, windowCycles = 0, motionCycles = 0;
    const char *stage = "prepare";
};
struct Result {
    MotorResult motor;
    Leg leg{};
    unsigned attempted = 0;
};
struct Stamp { uint32_t edge, cycle, sinceFirstEdge; };

// Compile the exact production planner's intervals before enabling the bridge.
// The slower TIM8 tick fits the 400 edges/s starting interval in its 16-bit counter.
struct Schedule {
    uint16_t ticks[travelEdges]{};
    unsigned count = 0, ramp = 0, peak = 0;
    bool prepare() {
        using namespace CoordinatedXyPlanner;
        PlanRequest request{};
        request.deltaY = travelEdges;
        request.yLimits = {40000, acceleration};
        request.requestedMasterRateHz = cruiseHz;
        request.timer = {timerHz, UINT32_MAX, 2000};
        CoordinatedXyPlan plan;
        Cursor cursor;
        if (CoordinatedXyPlanner::prepare(request, plan) != PlanStatus::Ready ||
            plan.yEdges != travelEdges || plan.xEdges || plan.accelerationEdges != 25 || plan.masterRateHz != cruiseHz ||
            begin(plan, cursor) != TraceStatus::Ready) return false;
        count = travelEdges; ramp = plan.accelerationEdges; peak = plan.masterRateHz;
        for (unsigned i = 0; i < count; ++i) {
            EdgeEvent event;
            if (currentEvent(cursor, event) != TraceStatus::Ready || event.mask != EdgeMask::Y ||
                event.masterEdgeIndex != i || event.arr >= UINT16_MAX || event.arr + 1 < timerHz / cruiseHz ||
                completeCurrentEdge(plan, cursor) != (i+1 == count ? TraceStatus::Complete : TraceStatus::Ready)) return false;
            ticks[i] = uint16_t(event.arr + 1);
        }
        return isComplete(cursor);
    }
    unsigned start(unsigned phase) const { return phase == 0 ? 0 : phase == 1 ? ramp : count-ramp; }
    unsigned end(unsigned phase) const { return phase == 0 ? ramp : phase == 1 ? count-ramp : count; }
    bool validate(Sample &s) const {
        if (s.phase > 2 || s.first <= start(s.phase) || s.last >= end(s.phase) ||
            s.first >= s.last || s.last - s.first < 32 || s.sg > 510 || (s.sg & 1)) return false;
        // Edges are numbered after emission. From first to last the intervals are [first,last).
        uint32_t expected = 0;
        for (unsigned i = s.first; i < s.last; ++i) expected += timerDivider*ticks[i];
        s.plannedCycles = expected;
        return s.cycles >= expected - expected/20 && s.cycles <= expected + expected/20;
    }
};

template<class Bus, class Motion>
bool sampleMove(Bus &bus, Motion &motion, const Schedule &plan, Leg &leg) {
    for (const unsigned due : sampleEdges) {
        const unsigned phase = due < plan.ramp ? 0 : due < plan.count-plan.ramp ? 1 : 2;
        leg.stage = "sample";
        if (!motion.waitFor(due)) return false;
        auto &s = leg.samples[leg.taken];
        const auto before = motion.stamp();
        if (!bus.read(0x41, s.sg)) return false;
        const auto after = motion.stamp();
        s.phase = phase; s.first = before.edge; s.last = after.edge;
        s.startCycles = before.sinceFirstEdge;
        s.cycles = after.cycle - before.cycle;
        if (s.first < due || s.first - due > 6 || !plan.validate(s)) return false;
        ++leg.taken; // Preserve valid windows even if power or the lease is lost later.
        if (!motion.running()) return false;
        if (due == sampleEdges[0]) {
            leg.stage = "status";
            if (!bus.read(0x6f, leg.status) || (leg.status & 0xc0000f3fu) != 0x40000000u ||
                !motion.running()) return false;
        }
    }
    return true;
}

template<class Bus, class Fixture>
bool run(Bus &bus, Fixture &fixture, Schedule &plan, Result &result) {
    uint32_t counter;
    if (!fixture.ready() || !bus.read(2, counter) || counter > 255) return false;
    DiagBus<Bus> checked(bus, counter);
    return configuredMotor(checked, fixture, result.motor, [&](auto healthy) {
        result.motor.stage = "neutral";
        if (!fixture.ready() || !checked.writeRegister(WriteReg::CoolThreshold, 0) ||
            !fixture.ready() || !checked.writeRegister(WriteReg::StallThreshold, 0)) return false;
        auto &leg = result.leg;
        leg.m0 = result.motor.phase[0];
        result.motor.stage = "pull";
        if (!fixture.ready() || !plan.prepare()) return false;
        ++result.attempted;
        leg.peak = plan.peak; leg.ramp = plan.ramp;
        if (!fixture.profileMove(checked, plan, leg) || leg.direction != 0 ||
            leg.edges != plan.count || leg.taken != sampleCount || !healthy() ||
            !checked.read(0x6a, leg.m1)) return false;
        leg.stage = "phase";
        const unsigned delta = 8 * leg.edges;
        if (leg.m1 != ((leg.m0 + delta) & 1023u) && leg.m1 != ((leg.m0 - delta) & 1023u)) return false;
        leg.stage = "ok";
        return true;
    }, 2, true);
}
} }
