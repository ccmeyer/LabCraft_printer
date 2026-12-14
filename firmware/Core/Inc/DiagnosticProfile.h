#pragma once
#include "MotorHardware.h"
#include <cstdint>

#ifndef LC_PRODUCTION_DIAGNOSTICS
#define LC_PRODUCTION_DIAGNOSTICS 1
#endif
#if (LC_PRODUCTION_DIAGNOSTICS != 0 && LC_PRODUCTION_DIAGNOSTICS != 1) || (LC_LEASED_DRIVERS && !LC_PRODUCTION_DIAGNOSTICS)
#error "Invalid diagnostic profile"
#endif

namespace DiagnosticProfile {
constexpr bool Developer = !LC_PRODUCTION_DIAGNOSTICS;
constexpr bool OpenAir = LC_SIX_DRIVER_UART ? (LC_LEASED_DRIVERS && !LC_GANTRY_TIMING) : Developer;
constexpr uint16_t ServiceSelector = LC_GANTRY_TIMING ? 2097 : 2019;

// Retired probes and threshold markers must never fall through to default FULL.
constexpr bool retired(uint16_t id) {
    return id == 1096 || id == 2196 || id == 2710 || id == 2740 ||
           (id >= 2750 && id <= 2755) || id >= 0x8fff;
}

inline bool acceptsSixDriver(uint16_t selector, bool full, bool pressure, bool timing = false) {
    return !pressure && ((timing ? selector == 2097 : selector == 2019 || selector == 2149) ||
                         (!full && (selector == 0 || selector == 1054 || selector == 2210)));
}

inline bool acceptsProduction(uint16_t selector, bool full, bool pressure, bool native = LC_SIX_DRIVER_UART) {
    if (LC_LEASED_DRIVERS) return acceptsSixDriver(selector, full, pressure, LC_GANTRY_TIMING);
    switch (selector) {
    case 0: return native ? !full && !pressure : full || !pressure;
    case 2090: return !native && !full && !pressure;
    case 1054: case 2210: return !full && !pressure;
    case 2101: case 2102: case 2103: case 2104: case 2110: return full && pressure;
    case ServiceSelector: return !pressure;
    case 2009: case 2298: case 2299: case 2499: case 2500: return full;
    default: return false;
    }
}

// Only named native diagnostics are eligible. In particular, a retired
// selector must never fall through to the old combined FULL sequence.
inline bool acceptsNative(uint16_t id, bool full, bool pressure, bool developer) {
    if (retired(id)) return false;
    if (acceptsProduction(id, full, pressure, true)) return true;
    if (!developer || LC_LEASED_DRIVERS) return false;
    switch (id) {
    case 1038: case 1039: case 1049: return !pressure;
    case 2002: return !pressure;
    case 2029: case 2039: case 2096: case 2109: case 2498: case 2599: return full;
    case 2301: case 2302: case 2303: case 2304: return full && pressure;
    default: return false;
    }
}

// Passive probes and the service leases never open the application motor gate.
inline bool requiresApplication(uint16_t id, bool full, bool pressure, bool developer = Developer) {
    if (!full || LC_LEASED_DRIVERS || id == ServiceSelector || id == 2149 ||
        id == 1038 || id == 1039 || id == 1049 || id == 2039) return false;
    return acceptsNative(id, full, pressure, developer);
}
}
