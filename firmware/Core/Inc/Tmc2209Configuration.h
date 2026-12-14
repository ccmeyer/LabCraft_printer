#pragma once
#include "Tmc2209Frames.h"
#include "MotorStepMode.h"

namespace Tmc2209 {
// Preserve the qualified edge mode and current ceiling.
// SGTHRS and TCOOLTHRS are write-only. IFCNT must advance for each write.
template<class Bus> const char *configure(Bus &bus, uint8_t address = 0, uint8_t sensitivity = 20, bool stallEnabled = true) {
    using Reg = Tmc2209::WriteReg;
    uint32_t io, oldGconf, oldChop, count, value;
    if (!bus.read(6, io) || !Tmc2209::validPins(io, address)) return "identity/straps/ENN/STEP/DIAG";
    if (!bus.read(0, oldGconf) || !bus.read(0x6c, oldChop) || !(oldChop & 15u) ||
        !bus.read(2, count) || count > 255u) return "register baseline";
    constexpr uint32_t stepMode = 0x3fu << 24;
    const uint32_t gconf = (oldGconf & ~0x10fu) | 0xc0u | (uint32_t(MotorStepMode::multistepFilter) << 8);
    const uint32_t chop = (oldChop & ~stepMode) | MotorStepMode::chopBits | (1u << 17);
    auto write = [&](Reg reg, uint32_t v) {
        count = uint8_t(count + 1u);
        return bus.writeRegister(reg, v) && bus.read(2, value) && value == count;
    };
    if (!write(Reg::CoolThreshold, 0) || !write(Reg::Config, gconf) ||
        !bus.read(0, value) || value != gconf || !write(Reg::Chop, chop) ||
        !bus.read(0x6c, value) || value != chop) return "chopper/edge mode";
    if (!write(Reg::HoldRunCurrent, 0x00081f08u) || !write(Reg::StallThreshold, sensitivity) ||
        !write(Reg::CoolThreshold, stallEnabled ? 1000 : 0)) return "current/threshold";
    if (!bus.read(1, value) || (value & 6u) || !bus.read(0x6f, value) ||
        (value & 0xf3fu) || !bus.read(6, io) || !Tmc2209::validPins(io, address)) return "driver health";
    return nullptr;
}
}
