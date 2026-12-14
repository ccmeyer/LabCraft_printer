#pragma once

// The upgraded machine uses six isolated, address-zero UARTs. Legacy wiring
// must be selected at build time. There is no run-time discovery or fallback.
#ifndef LC_SIX_DRIVER_UART
#if defined(LC_BOARD_LEGACY) || defined(UNIT_TEST)
#define LC_SIX_DRIVER_UART 0
#else
#define LC_SIX_DRIVER_UART 1
#endif
#endif
#ifndef LC_LEASED_DRIVERS
#define LC_LEASED_DRIVERS 0
#endif
#ifndef LC_GANTRY_TIMING
#define LC_GANTRY_TIMING 0
#endif
#ifndef LC_XY_HOME_REPEAT
#define LC_XY_HOME_REPEAT 0
#endif
#if LC_XY_HOME_REPEAT && !LC_GANTRY_TIMING
#error "Repeat homes require the leased six-driver 2097 build"
#endif
#if (LC_SIX_DRIVER_UART != 0 && LC_SIX_DRIVER_UART != 1) || (LC_LEASED_DRIVERS != 0 && LC_LEASED_DRIVERS != 1)
#error "Invalid motor hardware or fixture selection"
#endif
#if (LC_LEASED_DRIVERS && !LC_SIX_DRIVER_UART) || (LC_GANTRY_TIMING && !LC_LEASED_DRIVERS) || (defined(LC_BOARD_LEGACY) && LC_SIX_DRIVER_UART)
#error "Incompatible motor hardware and diagnostic fixture"
#endif
#if LC_SOCKET6_PILOT || LC_DRIVER1_Y || LC_DUAL_X || LC_Z_PROOF || LC_GANTRY_STALLGUARD || LC_GANTRY_UART || LC_SOCKET6_Y_SWEEP || LC_SOCKET6_DIAG_STOP
#error "Archived fixture. Use the original revision for historical analysis only."
#endif
