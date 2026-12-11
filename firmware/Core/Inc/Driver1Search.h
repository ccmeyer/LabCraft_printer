#pragma once
#include <cstdint>

namespace Driver1Y {
// A search boot accepts only the native recipe. The marker uses the existing
// FULL selected-test packet. No transport control can restart a consumed run.
struct Search {
    volatile bool eligible = false, owned = false;
    volatile bool canceled = false;
    uint32_t base = 0, number = 0, threshold = 0;
    bool xAxis = false;
    bool free = false, release = false, fast = false;
    uint32_t freeStop = 0, slowHits = 0;
    bool screened = false;
    static constexpr uint32_t contactBase = 0x9000, freeBase = 0xa000, fastOffset = 0x2000;
    static constexpr uint32_t slowRate = 2000, hopRate = 7589;
    uint32_t firstSetting() const { return xAxis ? 24u : 30u; }
    bool permitsSetting(uint32_t setting) const {
        return xAxis ? setting >= 1 && setting <= 48 : setting == 30 || setting == 35 || setting == 40;
    }
    int32_t contactTarget() const { return xAxis ? -2960 : -1960; }
    uint32_t freeTarget() const { return uint32_t(8000 - (3200 - contactTarget())); }
    uint32_t releaseDistance() const { return xAxis ? 3200u : 2400u; }
    uint32_t rate() const { return fast ? hopRate : slowRate; }
    uint32_t firstHome() const { return base + 1 + unsigned(release); }
    uint32_t measure() const { return firstHome() + 5; }
    uint32_t last() const { return freeStop ? freeStop : measure() + (free ? 6 : 1); }
    bool freeMove(uint32_t seq) const {
        return free && seq >= measure() && seq <= measure()+6 && seq != measure()+2;
    }
    void claim(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
        if (!eligible) return;
        eligible = false;
        owned = !canceled && seq == 1 && op == 0xfa && a == 1 && b == 0 && c == freeBase + firstSetting();
    }
    bool retired(uint32_t completed, uint32_t frontier, bool fault, uint32_t stopped,
                 bool diag, bool cutoff) const {
        if (canceled) return false;
        if (!number) return !fault && completed == 0 && frontier == 0;
        if (frontier != last()) return false;
        if (freeStop) return free && fault && diag && !cutoff && stopped == freeStop && completed+1 == stopped;
        if (free) return !fault && completed == frontier;
        return fault && completed == measure()-1 && stopped == measure() && (diag != cutoff);
    }
    bool marker(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) const {
        if (!owned || canceled || number >= 20 || seq != (number ? last() + 1 : 1) ||
            op != 0xfa || a != 1 || b != 0) return false;
        const uint32_t mode = c & 0xf000u;
        const bool nextFast = mode == contactBase+fastOffset || mode == freeBase+fastOffset;
        const bool nextFree = mode == freeBase || mode == freeBase+fastOffset;
        const uint32_t setting = c % 64;
        if (c > 0xffff || (!nextFast && !nextFree && mode != contactBase) ||
            (c & 0xfffu)/64 != number || !permitsSetting(setting)) return false;
        if (!number) return c == freeBase + firstSetting();
        if (xAxis && freeStop) return nextFree && !nextFast && setting < threshold;
        if (nextFast && (setting != threshold || slowHits < (xAxis ? 1u : 5u))) return false;
        return nextFree || (setting == threshold && nextFast == fast && !freeStop && (free || screened));
    }
    void begin(uint32_t seq, uint32_t selector) {
        const uint32_t mode = selector & 0xf000;
        const uint32_t setting = selector % 64;
        if (setting != threshold) slowHits = 0;
        release = number && !free;
        free = mode == freeBase || mode == freeBase+fastOffset;
        fast = mode == contactBase+fastOffset || mode == freeBase+fastOffset;
        screened = !free; // Admission required a completed control for this speed and setting.
        freeStop = 0;
        threshold = setting;
        base = seq;
        ++number;
    }
    bool allowed(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) const {
        if (canceled || !number) return false;
        // The same bounded recipe in physical X/Y coordinates. The primary
        // axis is homed first, makes the major diagonal and owns the retreat.
        const uint8_t releaseOp = xAxis ? 2 : 3;
        const uint8_t primaryHome = xAxis ? 5 : 6, secondaryHome = xAxis ? 6 : 5;
        const uint32_t major = xAxis ? a : b, minor = xAxis ? b : a;
        if (release && seq == base+1) return op == releaseOp && a == 1 && b == releaseDistance() && c == 1000;
        const uint32_t offset = seq - firstHome();
        switch (offset) {
        case 0: case 1: return op == (offset ? secondaryHome : primaryHome) && a == 3000 && b == 1000 && c == 1000;
        case 2: case 3: return op == 0x40 && a == offset-2 && b == rate() && c == 0;
        case 4: return op == 0x0e && minor == 8000 && major == (free ? 8000u : 3200u) && c == 2000;
        default: break;
        }
        if (!free) {
            if (offset == 5) return op == 0x0e && minor == 7744 && major == uint32_t(contactTarget()) && c == rate();
            return offset == 6 && op == releaseOp && a == 1 && b == 50 && c == 2000;
        }
        if (offset == 5) return op == 0x0e && minor == 7744 && major == freeTarget() && c == rate();
        if (offset == 6) return op == 0x0e && minor == 8000 && major == 3200 && c == 2000;
        if (offset == 7) return op == 0x40 && a == (xAxis ? 0u : 1u) && b == 40000 && c == 0;
        constexpr uint32_t positions[] = {3920, 3200, 8000, 3200};
        return offset >= 8 && offset <= 11 && op == 0x0e && minor == 8000 && major == positions[offset-8] && c == 40000;
    }
};
}
