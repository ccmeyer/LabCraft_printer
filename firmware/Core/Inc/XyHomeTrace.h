#pragma once

#include <cstdint>

// Guarded 2097 only. All positions use the firmware's signed logical units.
namespace XyHomeTrace {
constexpr uint32_t limit = 25;

struct FineSeek {
    uint32_t generation = 0;
    int32_t raw = 0;
    int32_t confirmed = 0;
    bool timed = false;
    bool valid = false;

    // Keep the first assertion even when the input bounces during debounce.
    void assertion(uint32_t move, int32_t position) {
        if (move && generation != move) {
            generation = move;
            raw = position;
            timed = valid = false;
        }
    }
    void confirmation(uint32_t move, int32_t position) {
        if (move && move == generation && !timed) {
            confirmed = position;
            timed = true;
        }
    }
    void finish(uint32_t move, bool handled, int32_t stopped) {
        valid = handled && timed && generation == move && raw >= confirmed && confirmed >= stopped;
    }
};

struct Reading {
    int32_t x = 0;
    int32_t y = 0;
};

inline uint32_t distance(int32_t a, int32_t b) {
    return a > b ? uint32_t(a) - uint32_t(b) : uint32_t(b) - uint32_t(a);
}

inline bool within(const Reading& a, const Reading& b) {
    return distance(a.x, b.x) <= limit && distance(a.y, b.y) <= limit;
}

// Home-only 2097 uses the same guarded workers and fine-seek snapshots.
// Cycle zero establishes the origin. It must release correctly, but its
// arbitrary starting coordinate cannot be compared to subsequent stops.
constexpr unsigned repeats = 10;

struct RepeatAxis {
    uint32_t generation = 0;

    template<typename Snapshot>
    bool accept(const Snapshot& s, bool settling, int32_t position) {
        if (!s.success || !s.fine.valid || s.fine.generation <= generation ||
            s.trace.initial || s.trace.finalRaw || s.trace.saturated || !s.trace.fineSeen ||
            s.moveTimeoutCount || s.moveStartFailureCount ||
            (!settling && s.startPositionSteps != position) ||
            s.finalBackoffPositionSteps != position || s.endPositionSteps != position)
            return false;
        generation = s.fine.generation;
        return true;
    }
};

template<typename Home, typename Result>
bool repeat(Home home, Result result) {
    Reading low{}, high{}, sample{};
    if (!home(0u, sample)) return false;
    for (unsigned seq = 1; seq <= repeats; ++seq) {
        if (!home(seq, sample)) return false;
        if (seq == 1) low = high = sample;
        if (sample.x < low.x) low.x = sample.x;
        if (sample.x > high.x) high.x = sample.x;
        if (sample.y < low.y) low.y = sample.y;
        if (sample.y > high.y) high.y = sample.y;
        const bool pass = within(low, high);
        if (!pass || seq == repeats)
            return result(distance(high.x, low.x), distance(high.y, low.y), pass) && pass;
    }
    return false;
}

// Each measured home re-zeroes the axes. Compare stopped positions against
// the original reference, never against a potentially displaced travel run.
// The final return and its no-travel repeat are a single measurement pair.
template<typename Home, typename Anchor, typename Pair, typename Result>
bool run(Home home, Anchor anchor, Pair pair, Result result) {
    Reading reference{}, second{}, third{}, after{}, repeat{};
    auto compare = [&](const Reading& a, const Reading& b) {
        if (within(a, b)) return true;
        result(distance(a.x, b.x), distance(a.y, b.y), false);
        return false;
    };
    if (!home(1, reference) || !home(2, second) || !compare(reference, second) ||
        !home(3, third) || !compare(reference, third) || !compare(second, third)) return false;
    for (unsigned i = 0; i < 3; ++i) {
        if (!anchor() || !pair(i) || !home(4 + i, after) || !compare(reference, after))
            return false;
    }
    if (!anchor() || !pair(0) || !pair(1) || !pair(2) ||
        !home(7, after) || !home(8, repeat)) return false;
    const bool pass = within(reference, after) && within(reference, repeat);
    return result(distance(reference.x, after.x), distance(reference.y, after.y), pass) && pass;
}
}  // namespace XyHomeTrace
