#pragma once
#include "Socket6Motor.h"

namespace Socket6 {
constexpr unsigned sweepHz[] = {500, 1000, 2000};
constexpr unsigned sweepSamples = 8;
struct LoadSample {
    uint32_t first = 0, last = 0, sg = 0, tstep = 0, status = 0;
};
struct SpeedRecord {
    LoadSample samples[sweepSamples]{};
    const char *stage = "start";
    uint32_t taken = 0, pulses = 0, phaseBefore = 0, phaseAfter = 0;
};
struct SweepResult {
    MotorResult motor;
    SpeedRecord speeds[3]{};
    unsigned attempted = 0;
};

// STEP continues throughout the three UART transactions. Bracket the entire
// read window by emitted rising edges, independently of the UART task clock.
template<class Bus, class Clock> bool collectLoad(Bus &bus, Clock &clock, unsigned hz, SpeedRecord &r) {
    const unsigned nominalTstep = 12000000u / (16u * hz);
    for (unsigned i = 0; i < sweepSamples; ++i) {
        const unsigned due = hz * (2u + i) / 5u; // 400 ms, then every 200 ms
        r.stage = "window";
        if (!clock.waitFor(due)) return false;
        auto &s = r.samples[i];
        s.first = clock.position();
        if (s.first < due || s.first > due + hz / 20 ||
            (i && s.first < r.samples[i-1].last + 16)) return false;
        r.stage = "driver";
        if (!bus.read(0x6f, s.status) || (s.status & 0xc0000f3fu) != 0x40000000u) return false;
        r.stage = "speed";
        if (!bus.read(0x12, s.tstep) || s.tstep < nominalTstep * 8 / 10 ||
            s.tstep > nominalTstep * 12 / 10) return false;
        r.stage = "sg";
        if (!bus.read(0x41, s.sg) || s.sg > 510 || (s.sg & 1u)) return false;
        r.stage = "moving";
        if (!clock.running()) return false;
        s.last = clock.position();
        if (s.last <= s.first || s.last >= due + hz / 5) return false;
        ++r.taken;
    }
    r.stage = "travel";
    return true;
}

template<class Bus, class Fixture> bool sweep(Bus &bus, Fixture &fixture, SweepResult &result) {
    auto &motor = result.motor;
    return configuredMotor(bus, fixture, motor, [&](auto healthy) {
        auto before = motor.phase[0];
        for (const auto hz : sweepHz) {
            auto &r = result.speeds[result.attempted++];
            r.phaseBefore = before;
            motor.stage = "sweep";
            if (!fixture.plateau(bus, hz, r) || r.taken != sweepSamples || r.pulses != 2 * hz ||
                !healthy() || !bus.read(0x6a, r.phaseAfter)) return false;
            r.stage = "phase";
            const auto delta = 16u * r.pulses;
            if (r.phaseAfter != ((before + delta) & 1023u) &&
                r.phaseAfter != ((before - delta) & 1023u)) return false;
            before = r.phaseAfter;
            r.stage = "ok";
        }
        return true;
    });
}
}
