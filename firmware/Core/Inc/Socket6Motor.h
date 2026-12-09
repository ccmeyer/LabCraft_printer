#pragma once
#include "Socket6Config.h"
#include "TMC2208Configuration.h"

namespace Socket6 {
constexpr unsigned quarterTurn = 800; // 200 full steps/rev at 16 microsteps
struct PulseTrain {
    volatile uint32_t rises = 0, credit = 40;
    unsigned settle = 40, limit = quarterTurn;
    bool high = false;
    enum class Action { Wait, Rise, Fall, Finish, Abort };
    Action tick(bool intact) {
        if (!intact || !credit) return Action::Abort;
        --credit;
        if (settle) { --settle; return Action::Wait; }
        high = !high;
        if (high) { ++rises; return Action::Rise; }
        return rises == limit ? Action::Finish : Action::Fall;
    }
};
struct MotorResult {
    uint32_t phase[3]{}, pulses[2]{}, status = 0, global = 0, io = 0;
    uint32_t startChop = UINT32_MAX, startCount = UINT32_MAX;
    bool restored = false, disabled = false;
    const char *stage = "identity";
};

template<class Bus, class Fixture, class Run>
bool configuredMotor(Bus &bus, Fixture &fixture, MotorResult &r, Run run, unsigned extraWrites = 0, bool productionEdges = false) {
    uint32_t config;
    auto &chop = r.startChop;
    auto &firstCount = r.startCount;
    r.stage = "bridge";
    if (!fixture.disabled()) { fixture.disable(); return false; }
    r.stage = "fixture";
    if (!fixture.ready()) return false;
    r.stage = "ioin";
    if (!bus.read(6, r.io) || !validPins(r.io)) return false;
    r.stage = "gconf";
    if (!bus.read(0, config)) return false;
    r.stage = "chopconf";
    if (!bus.read(0x6c, chop) || !(chop & 15u)) return false;
    r.stage = "config_count";
    if (!bus.read(2, firstCount) || firstCount > 255) return false;
    // Internal full-scale reference, external sense resistors, StealthChop.
    // VSENSE=1: <= 0.98 A RMS with the BTT v1.3 carrier's 110 mOhm resistors.
    constexpr auto production = TMC2208Configuration::buildValues();
    constexpr uint32_t stepBits = 0x3fu << 24; // MRES, INTPOL, DEDGE
    constexpr uint32_t filter = 1u << 8;
    uint32_t runConfig = (config & ~0x0fu) | 0xc0u;
    if (productionEdges) runConfig = (runConfig & ~filter) | (production.gconf & filter);
    const uint32_t stepMode = productionEdges ? production.chopconf & stepBits : 4u << 24;
    const uint32_t runChop = (chop & ~stepBits) | stepMode | (1u << 17);
    auto equals = [&](uint8_t reg, uint32_t expected) {
        uint32_t value;
        return bus.read(reg, value) && value == expected;
    };
    auto healthy = [&] {
        return bus.read(1, r.global) && !(r.global & 6u) && bus.read(0x6f, r.status) &&
               !(r.status & 0xf3fu) && fixture.ready();
    };
    r.stage = "config";
    bool ok = bus.writeConfig(runConfig) && bus.writeConfig(runChop, true) &&
        equals(0, runConfig) && equals(0x6c, runChop) && equals(2, uint8_t(firstCount + 2)) &&
        healthy() && bus.read(0x6a, r.phase[0]) && r.phase[0] < 1024;
    if (ok) ok = run(healthy);
    fixture.disable();
    if (ok) r.stage = "restore";
    // A timed-out write can still have reached the carrier. Attempt both
    // original values with the bridge disabled even after a partial setup.
    const bool chopBack = bus.writeConfig(chop, true) && equals(0x6c, chop);
    const bool configBack = bus.writeConfig(config) && equals(0, config);
    r.restored = chopBack && configBack;
    r.disabled = fixture.disabled() && bus.read(6, r.io) && validPins(r.io);
    return ok && r.restored && r.disabled && equals(2, uint8_t(firstCount + 4 + extraWrites));
}

template<class Bus, class Fixture> bool unloaded(Bus &bus, Fixture &fixture, MotorResult &r) {
    return configuredMotor(bus, fixture, r, [&](auto healthy) {
        for (unsigned leg = 0; leg < 2; ++leg) {
            r.stage = leg ? "return" : "out";
            if (!fixture.move(leg != 0, r.pulses[leg]) || r.pulses[leg] != quarterTurn ||
                !healthy() || !bus.read(0x6a, r.phase[leg+1]) ||
                r.phase[leg+1] != ((r.phase[leg] + 512u) & 1023u)) return false;
        }
        return true;
    });
}
}
