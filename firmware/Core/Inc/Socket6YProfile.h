#pragma once
#include "Socket6Diag.h"
#include "CoordinatedXyPlanner.h"
#include "MotionUnitScale.h"

namespace Socket6 { namespace ProfileY {
constexpr unsigned travelEdges = 2000, cruiseHz = 2000;
constexpr unsigned coreHz = 180000000, timerDivider = 8, timerHz = coreHz / timerDivider;
// Arm at nominal 9 mm, before the 10 mm gap closes. Both deadlines run in TIM8.
constexpr unsigned windowEdge = 900, windowMs = 600, travelMs = 1120;
constexpr unsigned searchEdges = 3000, searchWindowMs = 1100, searchTravelMs = 1620;
constexpr unsigned freeLegs = 16, hopEdges = 720, longEdges = 4800;
constexpr unsigned freeThreshold = 20, freeCool = 1000;
inline unsigned freeDistance(unsigned leg) { return leg % 4 < 2 ? hopEdges : longEdges; }
constexpr unsigned maxPulls = 20, maxThreshold = 48, selectorBase = 0x9000;
struct Pull {
    unsigned number, threshold;
    bool valid() const { return number >= 1 && number <= maxPulls && threshold >= 1 && threshold <= maxThreshold; }
};
inline Pull decode(unsigned selector) {
    if (selector < selectorBase) return {0, 0};
    const auto word = selector - selectorBase;
    return {1 + word / 64, word % 64};
}
// One uninterrupted sequence per boot. Consume before actuation and poison on any failed pull.
struct Admission {
    unsigned next = 1;
    bool consume(Pull pull) {
        if (!pull.valid() || pull.number != next) return false;
        next = 0;
        return true;
    }
    void completed(Pull pull) { next = pull.number + 1; }
};
struct TravelGuard {
    uint32_t start = 0, windowStart = 0;
    const char *beforeEdge(unsigned emitted, uint32_t now, unsigned limit = travelEdges) {
        const bool search = limit == searchEdges;
        if (emitted >= limit) return "edge_cap";
        if (!emitted) start = now;
        if (emitted == windowEdge) windowStart = now;
        if (now - start >= (search ? searchTravelMs : travelMs) * (coreHz / 1000)) return "travel_timeout";
        if (emitted >= windowEdge && now - windowStart >= (search ? searchWindowMs : windowMs) * (coreHz / 1000)) return "contact_timeout";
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
struct FreeLeg {
    unsigned direction = 2, edges = 0, peak = 0, m0 = 0, m1 = 0, irq = 0;
    uint32_t tstep = 0, driver = 0, cycles = 0, planned = 0;
    uint32_t stopDriver = UINT32_MAX, stopGlobal = UINT32_MAX;
    const char *stage = "prepare";
};
struct Result {
    MotorResult motor;
    DiagLeg stop;
    bool neutral = false;
    Leg leg{};
    FreeLeg free[freeLegs]{};
    unsigned attempted = 0;
};
struct Stamp { uint32_t edge, cycle, sinceFirstEdge; };

// Compile the exact production planner's intervals before enabling the bridge.
// The slower TIM8 tick fits the 400 edges/s starting interval in its 16-bit counter.
struct Schedule {
    uint16_t ticks[longEdges]{};
    unsigned count = 0, ramp = 0, peak = 0;
    bool free = false, reverse = false;
    uint32_t plannedCycles = 0;
    bool prepare(unsigned length = travelEdges, bool returning = false) {
        free = length == hopEdges || length == longEdges;
        if (!free && (returning || (length != travelEdges && length != searchEdges))) return false;
        reverse = returning;
        using namespace CoordinatedXyPlanner;
        PlanRequest request{};
        request.deltaY = reverse ? -int(length) : int(length);
        request.yLimits = {40000, acceleration};
        request.requestedMasterRateHz = free ? 0 : cruiseHz;
        // Compile free moves at the gantry's native 90 MHz. Round each interval
        // to TIM8's 22.5 MHz clock (at most two production ticks of error).
        const unsigned scale = free ? 4u : 1u;
        request.timer = {timerHz * scale, UINT32_MAX, 2000};
        CoordinatedXyPlan plan;
        Cursor cursor;
        if (CoordinatedXyPlanner::prepare(request, plan) != PlanStatus::Ready ||
            plan.yEdges != length || plan.xEdges || (!free && (plan.accelerationEdges != 25 || plan.masterRateHz != cruiseHz)) ||
            begin(plan, cursor) != TraceStatus::Ready) return false;
        count = length; ramp = plan.accelerationEdges; peak = plan.masterRateHz;
        plannedCycles = 0;
        for (unsigned i = 0; i < count; ++i) {
            EdgeEvent event;
            if (currentEvent(cursor, event) != TraceStatus::Ready || event.mask != EdgeMask::Y ||
                event.masterEdgeIndex != i ||
                completeCurrentEdge(plan, cursor) != (i+1 == count ? TraceStatus::Complete : TraceStatus::Ready)) return false;
            const unsigned interval = (event.arr + 1 + scale / 2) / scale;
            if (interval > UINT16_MAX || interval < timerHz / (free ? 40000 : cruiseHz)) return false;
            ticks[i] = uint16_t(interval);
            if (i) plannedCycles += timerDivider * interval; // first to last STEP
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

// Keep the comparator enabled across reversals; its on-chip speed gate
// handles acceleration and deceleration. Stop the entire sequence on any
// incomplete leg, even if its return would normally be next.
template<class Bus, class Fixture>
bool freeMoves(Bus &bus, Fixture &fixture, Schedule &plan, Result &r) {
    uint32_t initial;
    if (!fixture.ready() || !bus.read(2, initial) || initial > 255) return false;
    DiagBus<Bus> checked(bus, initial);
    return configuredMotor(checked, fixture, r.motor, [&](auto healthy) {
        r.motor.stage = "free_setup";
        bool ok = checked.writeRegister(WriteReg::CoolThreshold, 0) &&
                  checked.writeRegister(WriteReg::StallThreshold, freeThreshold) &&
                  checked.writeRegister(WriteReg::CoolThreshold, freeCool);
        uint32_t phase = r.motor.phase[0];
        for (unsigned i = 0; ok && i < freeLegs; ++i) {
            r.motor.stage = "free_move";
            auto &leg = r.free[r.attempted++];
            leg.m0 = phase;
            const bool reverse = (i % 2) != 0;
            ok = fixture.ready() && plan.prepare(freeDistance(i), reverse);
            if (!ok) break;
            leg.peak = plan.peak;
            leg.planned = plan.plannedCycles;
            auto &motion = r.leg;  // Static diagnostics storage, including the unused foam sample array.
            motion.direction = 2; motion.edges = 0; motion.motionCycles = 0;
            motion.stage = "prepare";
            DiagLeg witness;
            const bool moved = fixture.profileMove(checked, plan, motion, &witness);
            leg.edges = motion.edges; leg.direction = motion.direction; leg.cycles = motion.motionCycles;
            leg.irq = witness.edges; leg.tstep = witness.tstep; leg.driver = witness.status;
            leg.stage = motion.stage;
            if ((leg.irq || witness.captured) && fixture.disabled()) {
                uint32_t value;
                if (checked.read(1, value)) leg.stopGlobal = value;
                if (checked.read(0x6f, value)) leg.stopDriver = value;
            }
            ok = moved && !leg.irq && !witness.captured && witness.off && witness.observed == leg.edges &&
                 leg.direction == unsigned(reverse) && leg.edges == plan.count &&
                 leg.tstep > 0 && leg.tstep <= freeCool && (leg.driver & 0xc0000f3fu) == 0x40000000u &&
                 leg.cycles >= leg.planned - leg.planned/20 && leg.cycles <= leg.planned + leg.planned/20 &&
                 healthy() && checked.read(0x6a, phase) && phase < 1024;
            leg.m1 = phase;
            const unsigned delta = 8 * leg.edges;
            ok = ok && (phase == ((leg.m0 + delta) & 1023u) || phase == ((leg.m0 - delta) & 1023u)) &&
                 (!reverse || phase == r.free[i-1].m0);
            if (ok) leg.stage = "ok";
        }
        fixture.disable();
        if (!fixture.disabled()) return false;
        const bool cool = checked.writeRegister(WriteReg::CoolThreshold, 0);
        const bool sg = checked.writeRegister(WriteReg::StallThreshold, 0);
        r.neutral = cool && sg;
        return ok && r.neutral;
    }, 5, true);
}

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

inline bool validSearchStop(const DiagLeg &d) {
    if (!d.armed || !d.off || d.observed != d.pulses || d.armAt < 100 || d.armAt > 500 ||
        d.tstep < 600 || d.tstep > 900 || (d.status & 0xc0000f3fu) != 0x40000000u ||
        d.sg > 510 || (d.sg & 1)) return false;
    if (!d.captured) return !d.edges && d.pulses == searchEdges && !d.cutCycles;
    return d.edges == 1 && d.edgeAt == d.pulses && d.edgeAt > d.armAt &&
           d.edgeAt < searchEdges && d.cutCycles && d.cutCycles <= 45000;
}

template<class Bus, class Fixture>
bool search(Bus &bus, Fixture &fixture, Schedule &plan, Result &r, Pull pull) {
    uint32_t initial;
    if (!pull.valid() || !fixture.ready() || !bus.read(2, initial) || initial > 255) return false;
    DiagBus<Bus> checked(bus, initial);
    return configuredMotor(checked, fixture, r.motor, [&](auto) {
        r.motor.stage = "search";
        r.stop.threshold = pull.threshold;
        bool ok = plan.prepare(searchEdges) && checked.writeRegister(WriteReg::CoolThreshold, 0) &&
            checked.writeRegister(WriteReg::StallThreshold, pull.threshold) && fixture.ready();
        if (ok) {
            ++r.attempted;
            ok = fixture.profileMove(checked, plan, r.leg, &r.stop) && validSearchStop(r.stop);
        }
        fixture.disable();
        if (!fixture.disabled()) return false;
        const bool cool = checked.writeRegister(WriteReg::CoolThreshold, 0);
        const bool sg = checked.writeRegister(WriteReg::StallThreshold, 0);
        r.neutral = cool && sg;
        return ok && r.neutral && fixture.authorized() && bus.read(1, r.motor.global) &&
            !(r.motor.global & 6u) && bus.read(0x6f, r.motor.status) && !(r.motor.status & 0xf3fu);
    }, 5, true); // two setup writes, one moving speed-enable, two neutral writes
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
