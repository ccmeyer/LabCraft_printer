#pragma once

#include <cstdint>

#ifndef LC_PRODUCTION_DIAGNOSTICS
#define LC_PRODUCTION_DIAGNOSTICS 1
#endif
#if LC_PRODUCTION_DIAGNOSTICS != 0 && LC_PRODUCTION_DIAGNOSTICS != 1
#error "Invalid LC_PRODUCTION_DIAGNOSTICS"
#endif

namespace DiagnosticProfile {
constexpr bool Developer = !LC_PRODUCTION_DIAGNOSTICS;
#if LC_GANTRY_TIMING
constexpr uint16_t ServiceSelector = 2097;
#else
constexpr uint16_t ServiceSelector = 2019;
#endif

// Check the complete request before entering the legacy default FULL sequence.
inline bool acceptsProduction(uint16_t selector, bool full, bool pressure) {
    switch (selector) {
    case 0: return full || !pressure;
    case 1054: case 2090: case 2210: return !full && !pressure;
    case 2101: case 2102: case 2103: case 2104: case 2110: return full && pressure;
    case ServiceSelector: return !pressure;
    case 2009: case 2298: case 2299: case 2499: case 2500: return full;
    default: return false;
    }
}
}
