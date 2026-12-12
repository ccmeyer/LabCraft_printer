#pragma once
#include <stdbool.h>
#include <stdint.h>
#if LC_SIX_DRIVER_UART && (!LC_GANTRY_STALLGUARD || LC_GANTRY_TIMING)
#error "Six-driver qualification needs native StallGuard and service motion"
#endif
#if LC_GANTRY_STALLGUARD && (!LC_GANTRY_UART || !LC_DUAL_X || !LC_DRIVER1_Y || LC_Z_PROOF)
#error "Gantry StallGuard requires the four native UARTs and normal motion"
#endif

#if LC_DRIVER1_Y
#if LC_SOCKET6_PILOT || !LC_PRODUCTION_DIAGNOSTICS
#error "DRIVER1 Y requires its own Production-based qualification profile"
#endif
#ifdef __cplusplus
extern "C" {
#endif
void Driver1Y_Init(void);
#if LC_GANTRY_STALLGUARD
#if LC_SIX_DRIVER_UART
bool SixDriver_Begin(bool regulators, bool live);
bool SixDriver_Allows(bool regulator);
bool SixDriver_End(bool regulators);
void SixDriver_Report(char *buffer, unsigned size, bool ok);
#endif
bool GantryGuard_Prepare(void);
bool GantryGuard_Verify(void);
unsigned GantryGuard_TripMask(void);
#endif
#if LC_Z_PROOF
bool ZProof_Configure(bool sensitive);
bool ZProof_Move(uint32_t seq, unsigned dir, uint32_t distance, uint32_t rate);
bool ZProof_Ready(void);
bool ZProof_ConsumeStart(bool direction, uint32_t distance, uint32_t rate);
bool ZProof_Edge(void);
void ZProof_Abort(void);
void ZProof_LogStop(void);
#endif
void Driver1Y_DiagIRQ(void);
bool Driver1Y_Prepare(void);
void Driver1Y_PrepareShared(void);
bool Driver1Y_SharedReady(void);
bool Driver1Y_SharedSending(void);
typedef enum { DRIVER1_NO_TRIAL_MOVE, DRIVER1_DIRECT_Y, DRIVER1_COORD_XY, DRIVER_DIRECT_X } Driver1Move;
#if LC_DUAL_X
bool Driver1Y_XSearchActive(void);
bool DualX_Checkout(void);
bool DualX_ArmProof(unsigned selector);
#endif
void Driver1Y_BeginMoveWitness(Driver1Move path, uint32_t seq);
void Driver1Y_RecordStoppedEdges(Driver1Move path, uint32_t x, uint32_t y);
void Driver1Y_LogStoppedEdges(void);
void Driver1Y_FrameHello(uint32_t nonce);
void Driver1Y_FrameCommand(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c);
void Driver1Y_CancelFrameSession(void);
bool Driver1Y_FrameSpeedAllowed(uint32_t peak);
bool Driver1Y_ArmFrame(int32_t x, int32_t y, int32_t tx, int32_t ty, uint32_t peak, bool homed);
bool Driver1Y_FrameTick(uint32_t edges, bool ySwitch, bool xSwitch);
void Driver1Y_FrameEdgeEmitted(uint32_t yEdges, uint32_t cycles);
bool Driver1Y_SearchOwned(void);
void Driver1Y_ClaimSearch(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c);
bool Driver1Y_SearchMarker(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c);
bool Driver1Y_SearchRetired(uint32_t completed, uint32_t retired, bool fault);
bool Driver1Y_SearchAdmits(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c, uint32_t completed);
bool Driver1Y_SearchBegin(uint32_t seq, uint32_t selector, uint32_t completed, uint32_t retired, bool gantryFault);
bool Driver1Y_SearchDispatch(uint32_t seq, uint8_t op, uint32_t a, uint32_t b, uint32_t c);
void Driver1Y_SampleSpeed(void);
void Driver1Y_ReportClearDiagonal(void);
void Driver1Y_EndFrame(void);
const char *Driver1Y_FaultName(void);
bool Driver1Y_Faulted(void);
bool Driver1Y_Ready(void);
#ifdef __cplusplus
}
#endif
#else
static inline bool Driver1Y_Faulted(void) { return false; }
#endif
