#pragma once
#include "Socket6Diag.h"
#include "CoordinatedXyPlanner.h"
#include "MotionUnitScale.h"

namespace Socket6 { namespace ProfileY {
constexpr unsigned shortTravel = 720, longTravel = 4800;
constexpr unsigned timerHz = 90000000, coreHz = 180000000;
constexpr unsigned acceleration = 140000;
static_assert(TMC2208Configuration::kMres == 3 && TMC2208Configuration::buildValues().doubleEdge &&
              TMC2208Configuration::preservesMres2PhysicalAcceleration(acceleration) &&
              MotionUnitScale::logicalUnitsPerCoordinatedActiveEdge() == 1,
              "Review the socket6 profile if production STEP semantics change");

struct Sample {
    unsigned phase = 0, first = 0, last = 0;
    uint32_t sg = 0, cycles = 0, plannedCycles = 0;
};
struct Leg {
    Sample samples[3]{};
    unsigned direction = 2, taken = 0, edges = 0, peak = 0, ramp = 0;
    uint32_t m0 = 0, m1 = 0, status = 0;
    const char *stage = "prepare";
};
struct Result {
    MotorResult motor;
    Leg legs[4]{};
    unsigned attempted = 0;
};
struct Stamp { uint32_t edge, cycle; };

// Compile the exact production planner's intervals before enabling the bridge.
// TIM8 uses the same 90 MHz tick as the gantry. Its ISR only consumes this bounded table.
struct Schedule {
    uint16_t ticks[longTravel]{};
    unsigned count = 0, ramp = 0, peak = 0;
    bool prepare(unsigned distance, bool reverse) {
        using namespace CoordinatedXyPlanner;
        if (distance != shortTravel && distance != longTravel) return false;
        PlanRequest request{};
        request.deltaY = reverse ? -int(distance) : int(distance);
        request.yLimits = {40000, acceleration};
        request.requestedMasterRateHz = distance == shortTravel ? 0u : 10000u;
        request.timer = {timerHz, UINT32_MAX, 2000};
        CoordinatedXyPlan plan;
        Cursor cursor;
        if (CoordinatedXyPlanner::prepare(request, plan) != PlanStatus::Ready ||
            plan.yEdges != distance || plan.xEdges || begin(plan, cursor) != TraceStatus::Ready) return false;
        count = distance; ramp = plan.accelerationEdges; peak = plan.masterRateHz;
        for (unsigned i = 0; i < count; ++i) {
            EdgeEvent event;
            if (currentEvent(cursor, event) != TraceStatus::Ready || event.mask != EdgeMask::Y ||
                event.masterEdgeIndex != i || event.arr >= UINT16_MAX || event.arr + 1 < timerHz / 10000 ||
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
        for (unsigned i = s.first; i < s.last; ++i) expected += 2u*ticks[i];
        s.plannedCycles = expected;
        return s.cycles >= expected - expected/20 && s.cycles <= expected + expected/20;
    }
};

template<class Bus, class Motion>
bool sampleMove(Bus &bus, Motion &motion, const Schedule &plan, Leg &leg) {
    for (unsigned phase = 0; phase < 3; ++phase) {
        const auto first = plan.start(phase), end = plan.end(phase);
        if (first == end) continue;
        // SG_RESULT updates once per full step. Sample away from standstill and phase boundaries.
        const auto due = first + (end-first)/5;
        leg.stage = "sample";
        if (!motion.waitFor(due)) return false;
        auto &s = leg.samples[leg.taken];
        s.phase = phase;
        const auto before = motion.stamp();
        if (!bus.read(0x41, s.sg)) return false;
        const auto after = motion.stamp();
        s.first = before.edge; s.last = after.edge; s.cycles = after.cycle - before.cycle;
        if (s.first < due || s.first >= end || s.last >= end || s.last <= s.first ||
            s.last-s.first < 32 || s.sg > 510 || (s.sg & 1u) || !motion.running()) return false;
        ++leg.taken;
        if (phase == 0) {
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
        auto phase = result.motor.phase[0];
        for (unsigned i = 0; i < 4; ++i) {
            const bool reverse = (i % 2) != 0;
            auto &leg = result.legs[result.attempted++];
            leg.m0 = phase;
            result.motor.stage = "profile";
            if (!fixture.ready() || !plan.prepare(i < 2 ? shortTravel : longTravel, reverse)) return false;
            leg.peak = plan.peak; leg.ramp = plan.ramp;
            if (!fixture.profileMove(checked, plan, reverse, leg) || leg.direction != unsigned(reverse) ||
                leg.edges != plan.count || leg.taken != (plan.count == shortTravel ? 2u : 3u) || !healthy() ||
                !checked.read(0x6a, leg.m1)) return false;
            leg.stage = "speed";
            for (unsigned k = 0; k < leg.taken; ++k) if (!plan.validate(leg.samples[k])) return false;
            leg.stage = "phase";
            const unsigned delta = 8u * leg.edges; // MRES=3, both STEP transitions active
            if (leg.m1 != ((phase + delta) & 1023u) && leg.m1 != ((phase - delta) & 1023u)) return false;
            if (reverse && leg.m1 != result.legs[i-1].m0) return false;
            phase = leg.m1;
            leg.stage = "ok";
        }
        return true;
    }, 2, true);
}
} }
