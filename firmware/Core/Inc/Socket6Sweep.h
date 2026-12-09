#pragma once
#include "Socket6Motor.h"
#include "Socket6Diag.h"

namespace Socket6 {
constexpr unsigned sweepHz[] = {500, 1000, 2000};
constexpr unsigned sweepSamples = 8;
struct LoadSample {
    uint32_t first = 0, last = 0, sg = 0, tstep = 0, status = 0;
};
struct SpeedRecord {
    LoadSample samples[sweepSamples]{};
    const char *stage = "start";
    unsigned direction = 2; // 0/1 after a confirmed TMC2209 IOIN.DIR read
    uint32_t taken = 0, pulses = 0, phaseBefore = 0, phaseAfter = 0;
};
// Observe the physical active-high home switch after SAFE, then latch any
// subsequent PG9 edge during the sweep, including between paired moves.
struct YLimitProof {
    enum State { Waiting, Released, Pressed, Witnessed, Moving, Tripped };
    volatile State state = Waiting;
    volatile uint32_t changed = 0;
    void begin(bool high) { if (state == Waiting && !high) state = Released; }
    void edge(bool high, uint32_t now) {
        if (state == Moving) { state = Tripped; return; }
        if (high && (state == Released || state == Witnessed)) { changed = now; state = Pressed; }
        if (!high && state == Pressed) {
            state = now - changed >= 100 ? Witnessed : Released;
            changed = now;
        }
    }
    bool arm(bool highOrPending, uint32_t now) {
        if (state != Witnessed || highOrPending || now - changed < 100) return false;
        state = Moving;
        return true;
    }
    bool clear(bool highOrPending) const { return state == Moving && !highOrPending; }
};
template<class Bus> bool checkYDirection(Bus &bus, bool reverse, SpeedRecord &record) {
    uint32_t pins;
    record.stage = "direction";
    if (!bus.read(6, pins) || !validPins(pins)) return false;
    record.direction = (pins >> 9) & 1u;
    return record.direction == unsigned(reverse);
}
template<unsigned N> struct SweepRecords {
    MotorResult motor;
    SpeedRecord speeds[N]{};
    unsigned attempted = 0;
};

using UnloadedSweep = SweepRecords<3>;
using YSweep = SweepRecords<6>;
#if LC_SOCKET6_Y_SWEEP
using SweepResult = YSweep;
#else
using SweepResult = UnloadedSweep;
#endif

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

template<bool paired, class Bus, class Fixture, unsigned N, class Prepare>
bool sweepLegs(Bus &bus, Fixture &fixture, SweepRecords<N> &result, Prepare prepare, unsigned extraWrites) {
    static_assert(N == (paired ? 6 : 3), "sweep storage must match fixed fixture");
    auto &motor = result.motor;
    return configuredMotor(bus, fixture, motor, [&](auto healthy) {
        auto before = motor.phase[0];
        if (!prepare()) return false;
        for (unsigned leg = 0; leg < N; ++leg) {
            const unsigned hz = sweepHz[paired ? leg / 2 : leg];
            const bool reverse = paired && (leg % 2);
            auto &r = result.speeds[result.attempted++];
            r.phaseBefore = before;
            motor.stage = "sweep";
            if (!fixture.plateau(bus, hz, r, reverse) || r.taken != sweepSamples || r.pulses != 2 * hz ||
                !healthy() || !bus.read(0x6a, r.phaseAfter)) return false;
            r.stage = "phase";
            const auto delta = 16u * r.pulses;
            if (r.phaseAfter != ((before + delta) & 1023u) &&
                r.phaseAfter != ((before - delta) & 1023u)) return false;
            if (reverse && r.phaseAfter != result.speeds[leg - 1].phaseBefore) return false;
            before = r.phaseAfter;
            r.stage = "ok";
        }
        return true;
    }, extraWrites);
}
template<class Bus, class Fixture> bool sweep(Bus &bus, Fixture &fixture, UnloadedSweep &result) {
    return sweepLegs<false>(bus, fixture, result, [] { return true; }, 0);
}
template<class Bus, class Fixture> bool ySweep(Bus &bus, Fixture &fixture, YSweep &result) {
    uint32_t first;
    if (!fixture.ready() || !bus.read(2, first) || first > 255) return false;
    DiagBus<Bus> checked(bus, first);
    return sweepLegs<true>(checked, fixture, result, [&] {
        result.motor.stage = "neutral";
        return fixture.ready() && checked.writeRegister(WriteReg::CoolThreshold, 0) &&
               fixture.ready() && checked.writeRegister(WriteReg::StallThreshold, 0);
    }, 2);
}
}
