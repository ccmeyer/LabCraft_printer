#pragma once

#include <cstdint>

#ifndef LC_PRODUCTION_DIAGNOSTICS
#define LC_PRODUCTION_DIAGNOSTICS 1
#endif
#if LC_PRODUCTION_DIAGNOSTICS != 0 && LC_PRODUCTION_DIAGNOSTICS != 1
#error "Invalid LC_PRODUCTION_DIAGNOSTICS"
#endif
#ifndef LC_PRESSURE_QUALIFICATION
#define LC_PRESSURE_QUALIFICATION 0
#endif
#define LC_REDUCED_HOME (LC_PRESSURE_QUALIFICATION == 2)
#define LC_STAGED_LIMIT (LC_PRESSURE_QUALIFICATION == 3 || LC_PRESSURE_QUALIFICATION == 4)
#if LC_PRESSURE_QUALIFICATION != 0 && ((LC_PRESSURE_QUALIFICATION != 1 && !LC_REDUCED_HOME && !LC_STAGED_LIMIT) || !LC_PRODUCTION_DIAGNOSTICS)
#error "Pressure qualification requires the Production base"
#endif

// Record ordinary Production sessions and the original instrumented bench
// profile. This switch grants no test selectors or actuation permissions.
#define LC_PERFORMANCE_RECORDER (LC_PRODUCTION_DIAGNOSTICS && (LC_PRESSURE_QUALIFICATION == 0 || LC_PRESSURE_QUALIFICATION == 1))

namespace DiagnosticProfile {
constexpr bool Developer = !LC_PRODUCTION_DIAGNOSTICS;
constexpr bool Pressure = LC_PRESSURE_QUALIFICATION != 0;
constexpr bool OpenAir = Developer || Pressure;

// Check the complete request before entering the legacy default FULL sequence.
inline bool acceptsProduction(uint16_t selector, bool full, bool pressure) {
    switch (selector) {
    case 0: return full || !pressure;
    case 1054: case 2090: case 2210: return !full && !pressure;
    case 2101: case 2102: case 2103: case 2104: case 2110: return full && pressure;
    case 2019: return !pressure;
    case 2009: case 2298: case 2299: case 2499: case 2500: return full;
    default: return false;
    }
}

inline bool acceptsPressure(uint16_t selector, bool full, bool pressure) {
    // Only the existing probe and the attended, trace-enabled train are additional.
    if (selector == 2149) return full == pressure;
    if (LC_STAGED_LIMIT && (full || selector == 2019)) return false;
    return acceptsProduction(selector, full, pressure);
}
}
