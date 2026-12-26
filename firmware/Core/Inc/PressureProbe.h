#pragma once

#include "DiagnosticProfile.h"

// Production and Pressure share passive observations. The staged and
// Developer builds omit the recorder, queue timestamps and log export.
#if LC_PERFORMANCE_RECORDER
#include "PressureShutdown.h"
struct PressureAdmission;
struct PressureControlSample;

namespace PressureProbe {
using PressurePerformance::Stamp;
using PressurePerformance::Section;
using PressurePerformance::Hold;

void exitBoot(uint32_t boot);
void exitBegin(uint32_t ms, uint32_t sessionId, uint32_t sequence, uint32_t fence,
               int32_t prior, int32_t saved, const PressureControlSample& sample);
void exitStart(uint32_t serial);
void exitRead(uint32_t serial, uint32_t ms, bool vacuum, const PressureControlSample& sample);
void exitSwitch(uint32_t serial, uint32_t ms);
void exitOpen(bool high);
void exitArm(uint32_t ms, int32_t pos, uint32_t hz, uint32_t timeout);
void exitObserve(int32_t goal, int32_t pos, uint32_t wanted, uint32_t actual);
void exitClose(uint32_t serial, bool shut, uint8_t reason);
void exitSettle(uint8_t waits, uint32_t elapsed, bool ok);
void exitPublish(uint32_t serial, int32_t target, uint32_t executed, uint32_t done);
void exitFailure(uint8_t flags, uint32_t fault, bool travel);

struct Tx {
  Stamp start;
  uint32_t generation;
};

Stamp now();
void begin(uint32_t id, bool adjacentIdentityHello);
void shutdown();
#if !LC_PRESSURE_QUALIFICATION
bool requestSnapshot(uint32_t sequence, bool reset, bool full);
bool snapshotPending();
void pumpSnapshot();
#endif
enum class TracePoint : uint8_t { Idle, BeforeExport, AfterExport };
void tracePoint(TracePoint point);
void retiringFlashTask(void* handle);
void latency(bool ack, Stamp queued);
void statusPaused(bool paused);
Tx attempt(uint8_t chunk);
void result(uint8_t chunk, Tx tx, bool success);
void loop(uint8_t port, bool restart = false);
void armShutdown();
void ventCommand(uint8_t port, bool opening);
void sensor(uint8_t port, const PressureControlSample& sample, PressureShutdown::Pin pin,
            bool selectFailed, uint8_t halStatus, uint32_t halError);
void denied(uint8_t port, Hold reason);
void newTrain(unsigned peakPairs);
void missedFreshness(uint8_t port);
void poll(uint8_t port, const PressureAdmission& sample, bool ready);
void started(uint8_t port, const PressureAdmission& sample, uint32_t tick, uint32_t us);
void finished(uint8_t port, bool done);
void pulse(uint8_t port, uint32_t startUs);
void section(Section site, uint32_t startUs);
}

#define LC_PROBE_START() const uint32_t probeStartUs = TIM5->CNT
#define LC_PROBE_END(site) PressureProbe::section(PressurePerformance::site, probeStartUs)
#else
#define LC_PROBE_START() ((void)0)
#define LC_PROBE_END(site) ((void)0)
#endif
