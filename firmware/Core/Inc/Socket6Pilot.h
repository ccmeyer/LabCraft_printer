#pragma once
#include <stddef.h>
#include <stdbool.h>

#if defined(LC_SOCKET6_PILOT) && LC_SOCKET6_PILOT
#if !defined(LC_PRODUCTION_DIAGNOSTICS) || LC_PRODUCTION_DIAGNOSTICS != 0
#error "Socket 6 pilot requires the dedicated Developer build"
#endif
#ifdef __cplusplus
#include "Socket6Sweep.h"
#include "Socket6Diag.h"
bool Socket6_RunDiag(Socket6::DiagResult &result, char *metrics, size_t capacity,
                     bool (*live)(void *), void *context);
bool Socket6_RunSweep(Socket6::SweepResult &result, char *metrics, size_t capacity,
                      bool (*live)(void *), void *context);
extern "C" {
#endif
void Socket6_ReserveDebugPins(void);
void Socket6_Init(void);
void Socket6_DiagIRQ(void);
int Socket6_RunMotor(char *metrics, size_t capacity, bool (*live)(void *), void *context);
int Socket6_Check(char *metrics, size_t capacity);
#ifdef __cplusplus
}
#endif
#endif
