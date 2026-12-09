#pragma once
#include <stddef.h>
#include <stdbool.h>

#ifdef __cplusplus
namespace Socket6 { constexpr unsigned yFreeSelector = 0x8fff; }
#endif
#if defined(LC_SOCKET6_PILOT) && LC_SOCKET6_PILOT
#if !defined(LC_PRODUCTION_DIAGNOSTICS) || (LC_PRODUCTION_DIAGNOSTICS != 0 && !LC_SOCKET6_Y_SWEEP)
#error "Socket 6 requires a dedicated qualification build"
#endif
#ifdef __cplusplus
#include "Socket6Sweep.h"
#include "Socket6Diag.h"
#if LC_SOCKET6_Y_SWEEP
#include "Socket6YProfile.h"
bool Socket6_RunYProfile(unsigned selector, Socket6::ProfileY::Result &, char *, size_t, bool (*)(void *), void *);
#endif
bool Socket6_RunDiag(Socket6::DiagResult &result, char *metrics, size_t capacity,
                     bool (*live)(void *), void *context);
bool Socket6_RunSweep(Socket6::SweepResult &result, char *metrics, size_t capacity,
                      bool (*live)(void *), void *context);
extern "C" {
#endif
void Socket6_ReserveDebugPins(void);
void Socket6_Init(void);
#if LC_SOCKET6_Y_SWEEP
void Socket6_YLimitIRQ(void);
void Socket6_BeginYProof(void);
#endif
void Socket6_DiagIRQ(void);
int Socket6_RunMotor(char *metrics, size_t capacity, bool (*live)(void *), void *context);
int Socket6_Check(char *metrics, size_t capacity);
#ifdef __cplusplus
}
#endif
#endif
