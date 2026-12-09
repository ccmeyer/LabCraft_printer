#pragma once
#include <stdbool.h>

#if LC_DRIVER1_Y
#if LC_SOCKET6_PILOT || !LC_PRODUCTION_DIAGNOSTICS
#error "DRIVER1 Y requires its own Production-based qualification profile"
#endif
#ifdef __cplusplus
extern "C" {
#endif
void Driver1Y_Init(void);
void Driver1Y_DiagIRQ(void);
bool Driver1Y_Prepare(void);
const char *Driver1Y_FaultName(void);
bool Driver1Y_Faulted(void);
bool Driver1Y_Ready(void);
#ifdef __cplusplus
}
#endif
#else
static inline bool Driver1Y_Faulted(void) { return false; }
#endif
