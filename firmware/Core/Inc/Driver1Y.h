#pragma once
#include <stdbool.h>
#include <stdint.h>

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
void Driver1Y_PrepareShared(void);
bool Driver1Y_SharedReady(void);
bool Driver1Y_SharedSending(void);
typedef enum { DRIVER1_NO_TRIAL_MOVE, DRIVER1_DIRECT_Y, DRIVER1_COORD_XY } Driver1Move;
void Driver1Y_BeginMoveWitness(Driver1Move path, uint32_t seq);
void Driver1Y_RecordStoppedEdges(Driver1Move path, uint32_t x, uint32_t y);
void Driver1Y_LogStoppedEdges(void);
const char *Driver1Y_FaultName(void);
bool Driver1Y_Faulted(void);
bool Driver1Y_Ready(void);
#ifdef __cplusplus
}
#endif
#else
static inline bool Driver1Y_Faulted(void) { return false; }
#endif
