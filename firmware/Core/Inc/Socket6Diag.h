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
    const char *volatile timerStop = nullptr;
    volatile uint32_t stopInterval = 0;
    // The two timer/EXTI handlers serialize this first stop before task cleanup.
    void recordTimerStop(const char *cause, uint32_t interval = 0) {
        if (!timerStop) {
            stopInterval = interval;
            timerStop = cause;
        }
    }
    void recordStepStop(bool finished, bool timely, bool diagClear, uint32_t elapsed) {
        if (finished) recordTimerStop("budget", elapsed);
        else if (!timely) recordTimerStop("step_timing", elapsed);
        else if (!diagClear) recordTimerStop("diag_input", elapsed);
        else recordTimerStop("credit", elapsed);
    }
};
// Called with STEP preemption masked. The physical bridge and timer are cut
// first, even for a premature or repeated edge. Preserve the first witness.
template<class Train, class Cut> void latchDiagStop(Train &train, volatile bool &latched, Cut cut) {
    const uint32_t elapsed = cut();
    latched = true;
    auto &r = *train.diag;
    r.recordTimerStop("diag_irq");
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
    uint32_t baselineCount = UINT32_MAX, finalCount = UINT32_MAX;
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

// A write-only threshold has no readback. On the dedicated pilot socket,
// acknowledge each write (including config and cleanup) via the carrier's
// eight-bit counter. Record the observed count even after a failed write:
// cleanup can then be witnessed independently without turning failure into success.
template<class Bus> class DiagBus {
    Bus &bus;
    bool confirm(bool sent) {
        const auto before = count;
        uint32_t observed;
        count = bus.read(2, observed) && observed <= 255u ? observed : UINT32_MAX;
        return sent && before <= 255u && count == uint8_t(before + 1u);
    }
public:
    uint32_t count;
    DiagBus(Bus &io, uint32_t first) : bus(io), count(first) {}
    bool read(uint8_t reg, uint32_t &value) {
        return bus.read(reg, value) && (reg != 2 || value == count);
    }
    bool writeConfig(uint32_t value, bool chop = false) {
        return confirm(bus.writeConfig(value, chop));
    }
    bool writeRegister(WriteReg reg, uint32_t value) {
        return confirm(bus.writeRegister(reg, value));
    }
};
template<class Bus, class Fixture>
bool diagStop(Bus &bus, Fixture &fixture, DiagResult &result) {
    auto &motor = result.motor;
    motor.stage = "entry_gate";
    result.entryGate = fixture.entryGate();
    if (result.entryGate != 9u) return false;
    motor.stage = "gstat_read";
    if (!bus.read(1, result.firstGstat)) return false;
    // Preserve the first status read; the reset-history bit may be set or clear.
    motor.stage = "ifcnt_read";
    if (!bus.read(2, result.firstIfcnt)) return false;
    motor.stage = "driver_status";
    if (result.firstGstat & ~1u) return false;
    motor.stage = "initial_count";
    if (result.firstIfcnt > 255u) return false;
    DiagBus<Bus> checked(bus, result.firstIfcnt);
    const bool passed = configuredMotor(checked, fixture, motor, [&](auto) {
        motor.stage = "baseline_gate";
        if (!fixture.ready()) return false;
        motor.stage = "baseline_cool";
        bool ok = checked.writeRegister(WriteReg::CoolThreshold, 0);
        if (ok) {
            motor.stage = "baseline_sg";
            ok = fixture.ready() && checked.writeRegister(WriteReg::StallThreshold, 0);
        }
        if (ok) result.baselineCount = checked.count;
        for (unsigned i = 0; i < 2 && ok; ++i) {
            auto &leg = result.legs[i];
            motor.stage = i ? "sensitive" : "control";
            leg.threshold = i ? sensitiveThreshold : controlThreshold;
            ok = fixture.ready() && checked.writeRegister(WriteReg::StallThreshold, leg.threshold) &&
                fixture.diagRun(checked, leg, [&] { return checked.writeRegister(WriteReg::CoolThreshold, diagCool); }) &&
                validStop(leg) && bus.read(1, motor.global) && !(motor.global & 6u) &&
                bus.read(0x6f, motor.status) && !(motor.status & 0xf3fu);
            if (i == 0 && ok) ok = checked.writeRegister(WriteReg::CoolThreshold, 0);
        }
        fixture.disable();
        if (!fixture.disabled()) return false;
        const bool coolBack = checked.writeRegister(WriteReg::CoolThreshold, 0);
        const bool thresholdBack = checked.writeRegister(WriteReg::StallThreshold, 0);
        result.thresholdsRestored = coolBack && thresholdBack;
        return ok && result.thresholdsRestored;
    }, 9); // two baseline writes, five leg writes, two cleanup writes
    result.finalCount = checked.count;
    return passed;
}
}
