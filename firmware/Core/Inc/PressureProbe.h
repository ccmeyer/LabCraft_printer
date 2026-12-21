#pragma once

#include "DiagnosticProfile.h"

// Only the standard Pressure image. The staged profiles and Production
// compile out the calls, data, extra queue timestamps and log export.
#if LC_PRESSURE_QUALIFICATION == 1
#include "PressureShutdown.h"
struct PressureAdmission;
struct PressureControlSample;

namespace PressureProbe {
using PressurePerformance::Stamp;
using PressurePerformance::Section;
using PressurePerformance::Hold;

struct Tx {
  Stamp start;
  uint32_t generation;
};

Stamp now();
void begin(uint32_t id, bool adjacentIdentityHello);
void shutdown();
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
