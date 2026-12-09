#pragma once
#include "DiagnosticResultEmitter.h"
#include "CommCodec.h"

namespace Socket6 {
constexpr uint32_t progressPeriodMs = 200;

struct ProgressNotice {
    uint32_t run = 0, tick = 0;
    uint8_t seq = 0;

    size_t encode(uint8_t *frame, size_t capacity) const {
        uint8_t payload[96];
        const auto len = DiagnosticResultEmitter::buildResultPayload(
            payload, sizeof(payload), seq, run, 0, "selftest_progress", true,
            "kind=progress;stage=socket6_motor", tick);
        return len ? CommCodec::encodeFrame(payload, static_cast<uint8_t>(len), frame, capacity) : 0;
    }
};

// The supervisor can post only a timestamp and identity. The status task owns
// transmission. Callers serialize these small value copies in task context.
class PendingProgress {
    ProgressNotice latest;
public:
    void post(uint32_t run, uint8_t seq, uint32_t tick) { latest = {run, tick, seq}; }
    void cancel() { latest.run = 0; }
    bool take(uint32_t now, ProgressNotice &notice) {
        if (!latest.run) return false;
        notice = latest;
        cancel();
        return now - notice.tick < progressPeriodMs;
    }
};
}
