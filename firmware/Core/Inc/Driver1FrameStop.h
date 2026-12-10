#pragma once
#include <cstdint>

namespace Driver1Y {
// Measured optical crossing to frame contact, in active Y edges. The signed
// endpoint includes reserve for switch repeatability and a missed DIAG.
struct FrameStop {
    static constexpr int32_t startX = 8000, startY = 3200, endX = 7744;
    static constexpr uint32_t rate = 2000, switchTolerance = 96, margin = 1000;
    static constexpr uint32_t minGap = 800, maxGap = 1800;
    static constexpr uint32_t endpointReserve = margin + switchTolerance + 64;
    bool used = false, active = false;
    uint32_t crossed = 0, gap = 0, started = 0;
    uint32_t nextSetup = 1;

    // These are existing native commands. Only this exact setup in the current
    // HELLO session can admit the negative absolute target.
    void observe(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
        bool matches = seq == nextSetup;
        switch (seq) {
            case 1: case 2:
                matches &= op == (seq == 1 ? 0x05 : 0x06) && a == 3000 && b == 1000 && c == 1000;
                break;
            case 3: case 4:
                matches &= op == 0x40 && a == seq - 3 && b == rate && c == 0;
                break;
            case 5:
                matches &= op == 0x0e && a == startX && b == startY && c == rate;
                break;
            case 6:
                matches &= op == 0x0e && a == endX && c == rate;
                break;
            default: matches = false;
        }
        nextSetup = matches ? seq + 1 : 0;
    }

    bool arm(int32_t x, int32_t y, int32_t targetX, int32_t targetY,
             uint32_t peak, bool qualified, uint32_t now, uint32_t requiredRate = rate) {
        if (used || !qualified || x != startX || y != startY || targetX != endX ||
            targetY > -int32_t(minGap + endpointReserve) ||
            targetY < -int32_t(maxGap + endpointReserve) ||
            targetY % 2 || peak != requiredRate || (requiredRate != rate && requiredRate != 7589)) return false;
        gap = uint32_t(-targetY) - endpointReserve;
        started = now;
        used = active = true;
        return true;
    }

    // Called before the next edge. Consume only a debounced crossing in its
    // expected window. The local bounds also apply when the host disappears.
    const char *beforeEdge(uint32_t edges, bool ySwitch, bool xSwitch, uint32_t now) {
        if (xSwitch) return "unexpected X limit";
        if (now - started >= 4000) return "frame pull timeout";
        if (ySwitch && !crossed) {
            if (edges < startY - switchTolerance || edges > startY + switchTolerance)
                return "unexpected Y crossing";
            crossed = edges;
        }
        if (!crossed && edges >= startY + switchTolerance) return "missing Y crossing";
        if (crossed && edges - crossed >= gap + margin) return "no DIAG at edge cap";
        return nullptr;
    }
};
}
