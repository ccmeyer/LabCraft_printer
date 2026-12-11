#pragma once
#include <cstdint>

namespace Driver1Y {
// CYCCNT at 180 MHz. A diagonal is shorter than one counter wrap.
struct Measurement {
    // LC-001: raw Y optical edge 3181 to witnessed frame contact at edge 3889.
    static constexpr uint32_t gap = 708, prompt = 64, limit = 128;
    static constexpr uint32_t contactTolerance = 20; // 0.2 mm at 100 active Y edges/mm
    uint32_t reference = gap, cutoff = gap + limit, tolerance = contactTolerance;
    uint32_t windowStart = 0, actualHz = 0, raw = 0, confirmed = 0;
    uint32_t rawTick = 0, contactTick = 0, stopTick = 0;
    bool windowStarted = false, reachedContact = false, stopped = false;
    static uint32_t us(uint32_t earlier, uint32_t later) { return (later-earlier)/180u; }
    static bool promptStop(uint32_t edges, uint32_t elapsedUs, uint32_t rate) {
        return edges <= prompt && elapsedUs <= (prompt*1000000u + rate-1)/rate;
    }
    const char *tick(uint32_t edges, uint32_t now, uint32_t rate, bool free,
                     bool yRaw, bool yConfirmed, bool xConfirmed, bool driverSpeed) {
        if (xConfirmed || (free && (yRaw || yConfirmed))) return "unexpected limit on search diagonal";
        if (edges == 2950 && !windowStarted) { windowStarted = true; windowStart = now; }
        if (edges == 3050 && !actualHz && windowStarted) {
            const uint32_t span = us(windowStart, now);
            if (span) actualHz = 100000000u/span;
        }
        if (edges >= 3050 && (!driverSpeed || actualHz < rate*95/100 || actualHz > rate*105/100))
            return "unverified search speed";
        if (free) return nullptr;
        if (!confirmed) {
            if (!yRaw) raw = 0;
            else if (!raw) {
                if (edges < 3104 || edges > 3296) return "unexpected raw Y crossing";
                raw = edges;
                rawTick = now;
            }
            if (yConfirmed) {
                if (!raw || us(rawTick, now) < 12000 || us(rawTick, now) > 22000)
                    return "unverified optical crossing";
                confirmed = edges;
            }
            if ((!raw && edges >= 3296) || (raw && us(rawTick, now) > 22000))
                return "missing optical crossing";
        }
        // A delayed timer must not extend the powered interval beyond the edge budget.
        if (confirmed && us(rawTick, now) > (cutoff*1000000u/rate)*106/100 + 1000)
            return "frame crossing timeout";
        if (confirmed && edges >= raw+cutoff) return "no DIAG at edge cap";
        return nullptr;
    }
    void emitted(uint32_t edges, uint32_t now) {
        if (reference && confirmed && !stopped && !reachedContact && edges == raw+reference) {
            contactTick = now;
            reachedContact = true;
        }
    }
    void stop(uint32_t now) { if (!stopped) { stopTick = now; stopped = true; } }
    bool promptHit(uint32_t y, uint32_t rate) const {
        if (!stopped || !confirmed || !raw || y < raw + reference - tolerance) return false;
        if (y < raw + reference) {
            // A trip on the near side has only the raw-crossing timestamp.
            const uint32_t expectedUs = (y - raw) * 1000000u / rate;
            const uint32_t elapsedUs = us(rawTick, stopTick);
            return !reachedContact && elapsedUs >= expectedUs * 94 / 100 &&
                   elapsedUs <= expectedUs * 106 / 100;
        }
        return reachedContact && promptStop(y - raw - reference, us(contactTick, stopTick), rate);
    }
};
}
