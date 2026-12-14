#pragma once
#include "MotorHardware.h"
#include <stdbool.h>
#include <stdint.h>

#if LC_SIX_DRIVER_UART
#ifdef __cplusplus
extern "C" {
#endif
void MotorGuard_Init(void);
void MotorGuard_DiagIRQ(void);
bool MotorGuard_Ready(void);
bool MotorGuard_Faulted(void);
const char *MotorGuard_FaultName(void);
unsigned MotorGuard_TripMask(void);
bool MotorGuard_Prepare(void);
bool MotorGuard_Verify(void);
bool SixDriver_Application(void);
bool SixDriver_OpenApplication(void);
void SixDriver_DisableApplication(void);
void MotorGuard_RegulatorFault(void);
void MotorGuard_ValveTimerFault(void);
bool SixDriver_Begin(bool regulators, bool live);
bool SixDriver_Allows(bool regulator);
bool SixDriver_End(bool regulators);
void SixDriver_Report(char *buffer, unsigned size, bool ok);
typedef enum { MOTOR_NO_XY_MOVE, MOTOR_DIRECT_Y, MOTOR_COORD_XY, MOTOR_DIRECT_X } MotorGuardMove;
void MotorGuard_BeginMoveWitness(MotorGuardMove path, uint32_t seq);
void MotorGuard_RecordStoppedEdges(MotorGuardMove path, uint32_t x, uint32_t y);
void MotorGuard_LogStoppedEdges(void);
#ifdef __cplusplus
}
#endif
#else
static inline bool MotorGuard_Faulted(void) { return false; }
#endif
