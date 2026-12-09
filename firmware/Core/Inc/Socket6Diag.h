#pragma once
#include "Socket6Motor.h"

namespace Socket6 {
constexpr unsigned diagHz = 2000, diagLimit = 4000, diagCool = 500;
constexpr unsigned controlThreshold = 32, sensitiveThreshold = 96;
struct DiagLeg {
    uint32_t threshold = 0, sg = 0, tstep = 0, status = 0, armAt = 0, pulses = 0, observed = 0;
    volatile uint32_t edgeAt = 0, cutCycles = 0;
    uint32_t edges = 0;
    volatile bool armed = false, captured = false;
    bool latched = false, off = false;
};
// Called with STEP preemption masked. The physical bridge and timer are cut
// first, even for a premature or repeated edge. Preserve the first witness.
template<class Train, class Cut> void latchDiagStop(Train &train, volatile bool &latched, Cut cut) {
    const uint32_t elapsed = cut();
    latched = true;
    auto &r = *train.diag;
    if (!r.captured) {
        r.edgeAt = train.pulse.rises;
        r.cutCycles = elapsed;
        r.captured = true;
    }
    train.ok = false;
    train.done = true;
}
struct DiagResult {
    MotorResult motor;
    DiagLeg legs[2];
    uint32_t entryGate = UINT32_MAX, firstGstat = UINT32_MAX, firstIfcnt = UINT32_MAX;
    bool thresholdsRestored = false;
};
inline bool validWindow(const DiagLeg &r) {
    return r.tstep >= 300 && r.tstep <= 450 && (r.status & 0xc0000f3fu) == 0x40000000u &&
           r.sg > 2 * controlThreshold && r.sg <= 2 * sensitiveThreshold && !(r.sg & 1u);
}
template<class Bus, class Clock> bool prepareDiag(Bus &bus, Clock &clock, DiagLeg &r) {
    if (!clock.waitFor(800) || !bus.read(0x6f, r.status) || !bus.read(0x12, r.tstep) ||
        !bus.read(0x41, r.sg) || !clock.running() || !validWindow(r)) return false;
    r.armAt = clock.position();
    return r.armAt >= 800 && r.armAt <= 1200;
}
inline bool validStop(const DiagLeg &r) {
    if (!validWindow(r) || !r.armed || r.armAt < 800 || r.armAt > 1200 ||
        !r.off || r.observed != r.pulses) return false;
    if (r.threshold == controlThreshold)
        return r.pulses == diagLimit && !r.edges && !r.captured && !r.latched;
    return r.threshold == sensitiveThreshold && r.edges == 1 && r.captured && r.latched &&
           r.edgeAt > r.armAt && r.edgeAt <= r.armAt + 200 && r.edgeAt == r.pulses &&
           r.cutCycles > 0 && r.cutCycles <= 45000;
}

// SGTHRS and TCOOLTHRS are write-only. Require reset provenance, verify
// every accepted write via IFCNT, and restore both reset values on exit.
template<class Bus, class Fixture>
bool diagStop(Bus &bus, Fixture &fixture, DiagResult &result) {
    auto &motor = result.motor;
    motor.stage = "entry_gate";
    result.entryGate = fixture.entryGate();
    if (result.entryGate != 9u) return false;
    motor.stage = "gstat_read";
    if (!bus.read(1, result.firstGstat)) return false;
    // Preserve the first GSTAT read. IFCNT is read-only and helps distinguish
    // retained carrier state even when the reset witness is missing.
    motor.stage = "ifcnt_read";
    if (!bus.read(2, result.firstIfcnt)) return false;
    motor.stage = "reset_flag";
    if (result.firstGstat != 1u) return false;
    motor.stage = "initial_count";
    if (result.firstIfcnt != 0u) return false;
    return configuredMotor(bus, fixture, motor, [&](auto) {
        uint32_t expected = 2;
        auto write = [&](WriteReg reg, unsigned value) {
            ++expected;
            uint32_t actual;
            return bus.writeRegister(reg, value) && bus.read(2, actual) && actual == expected;
        };
        bool ok = true;
        for (unsigned i = 0; i < 2 && ok; ++i) {
            auto &leg = result.legs[i];
            motor.stage = i ? "sensitive" : "control";
            leg.threshold = i ? sensitiveThreshold : controlThreshold;
            ok = fixture.ready() && write(WriteReg::StallThreshold, leg.threshold) &&
                fixture.diagRun(bus, leg, [&] { return write(WriteReg::CoolThreshold, diagCool); }) &&
                validStop(leg) && bus.read(1, motor.global) && !(motor.global & 6u) &&
                bus.read(0x6f, motor.status) && !(motor.status & 0xf3fu);
            if (i == 0 && ok) ok = write(WriteReg::CoolThreshold, 0);
        }
        fixture.disable();
        const bool coolBack = write(WriteReg::CoolThreshold, 0);
        const bool thresholdBack = write(WriteReg::StallThreshold, 0);
        result.thresholdsRestored = coolBack && thresholdBack;
        return ok && result.thresholdsRestored;
    }, 7);
}
}
