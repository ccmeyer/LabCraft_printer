#pragma once
#include <cstdint>

namespace Driver1Y {
// A search boot accepts only the native recipe. The marker uses the existing
// FULL selected-test packet. No transport control can restart a consumed run.
struct Search {
    volatile bool eligible = false, owned = false;
    volatile bool canceled = false;
    uint32_t base = 0, number = 0, threshold = 0;
    bool free = false, release = false;
    static constexpr uint32_t freeBase = 0xa000, contactBase = 0x9000;
    uint32_t firstHome() const { return base + 1 + unsigned(release); }
    uint32_t measure() const { return firstHome() + 5 + unsigned(free); }
    uint32_t last() const { return measure() + (free ? 3 : 1); }
    void claim(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) {
        if (!eligible) return;
        eligible = false;
        owned = !canceled && seq == 1 && op == 0xfa && a == 1 && b == 0 && c == contactBase + 24;
    }
    bool retired(uint32_t completed, uint32_t frontier, bool fault, uint32_t stopped,
                 bool diag, bool cutoff) const {
        if (canceled) return false;
        if (!number) return !fault && completed == 0 && frontier == 0;
        if (frontier != last()) return false;
        if (free) return !fault && completed == frontier;
        return fault && completed == measure()-1 && stopped == measure() && (diag != cutoff);
    }
    bool marker(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) const {
        if (!owned || canceled || number >= 20 || seq != (number ? last() + 1 : 1) ||
            op != 0xfa || a != 1 || b != 0) return false;
        const uint32_t word = c - (c >= freeBase ? freeBase : contactBase);
        return word / 64 == number && word % 64 >= 1 && word % 64 <= 48 &&
               (number || c == contactBase + 24);
    }
    void begin(uint32_t seq, uint32_t selector) {
        release = number && !free;
        free = selector >= freeBase;
        threshold = (selector - (free ? freeBase : contactBase)) % 64;
        base = seq;
        ++number;
    }
    bool allowed(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c) const {
        if (canceled || !number) return false;
        if (release && seq == base+1) return op == 3 && a == 1 && b == 2400 && c == 1000;
        const uint32_t offset = seq - firstHome();
        switch (offset) {
        case 0: case 1: return op == (offset ? 5 : 6) && a == 3000 && b == 1000 && c == 1000;
        case 2: case 3: return op == 0x40 && a == offset-2 && b == 2000 && c == 0;
        case 4: return op == 0x0e && a == 8000 && b == 3200 && c == 2000;
        default: break;
        }
        if (!free) {
            if (offset == 5) return op == 0x0e && a == 7744 && b == uint32_t(-1960) && c == 2000;
            return offset == 6 && op == 3 && a == 1 && b == 50 && c == 2000;
        }
        if (offset == 5) return op == 0x40 && a == 1 && b == 40000 && c == 0;
        constexpr uint32_t y[] = {3920, 3200, 8000, 3200};
        return offset >= 6 && offset <= 9 && op == 0x0e && a == 8000 && b == y[offset-6] && c == 40000;
    }
};
}
