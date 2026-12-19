#ifndef INC_SELFTESTCOMMANDPOLICY_H_
#define INC_SELFTESTCOMMANDPOLICY_H_

#include <cstdint>
#include <cstring>
#include "CommCodec.h"
#include "Diagnostics.h"

namespace SelfTestCommandPolicy {

// Exact, selector-free collector frames only. The ordinary decoder ignores
// TAG_PROFILE and accepts extensions, so decoded P1 alone cannot prove SAFE.
inline bool identityFrame(const uint8_t* data, uint8_t len) {
    using namespace CommCodec;
    static constexpr uint8_t hello[] = {0xF3, 1, TAG_SEQ32, 4};
    static constexpr uint8_t start[] = {
        0xFA, 2, TAG_SEQ32, 4, 1, 0, 0, 0, TAG_P1, 1, 0, TAG_P2, 1, 0,
        TAG_PROFILE, 1, 0, TAG_RUN_ID, 4
    };
    return data && ((len == 8 && std::memcmp(data, hello, sizeof hello) == 0) ||
                    (len == 29 && std::memcmp(data, start, sizeof start) == 0 &&
                     data[23] == TAG_TIMEOUT_MS && data[24] == 4));
}

// One attempt per retained-fault boot. ISR owns observe/request. The task
// takes the request under the UART interrupt lock. Never store a work item.
class RetainedSafe {
    enum class State : uint8_t { Off, Waiting, Armed, Pending, Running };
    volatile State state = State::Off;
public:
    void restored() { state = State::Waiting; }
    bool pending() const { return state == State::Pending; }
    void close() { state = State::Off; }
    // Any interleaved command cancels admission, or aborts an active check.
    bool observe(bool hello, bool start) {
        if (state == State::Off) return false;
        if (hello && (state == State::Waiting || state == State::Armed)) {
            state = State::Armed;
            return false;
        }
        if (start && state == State::Armed) return false;
        const bool running = state == State::Running;
        close();
        return running;
    }
    bool request(uint32_t helloRun, uint32_t run, bool idle) {
        if (state != State::Armed) return false;
        if (!idle || !run || run != helloRun) {
            close();
            return false;
        }
        state = State::Pending;
        return true;
    }
    bool take(uint32_t helloRun, bool idle, DiagnosticsRequest& out) {
        if (!pending()) return false;
        close();
        if (!idle || !helloRun) return false;
        out = DiagnosticsRequest{};
        out.seq8 = 2;
        out.runId = helloRun;
        state = State::Running;
        return true;
    }
};

inline uint32_t resolveRunId(bool hasRunId, uint32_t runId, bool hasSeq32, uint32_t seq32, uint32_t fallbackCurrentCmd) {
    if (hasRunId) {
        return runId;
    }
    if (hasSeq32) {
        return seq32;
    }
    return fallbackCurrentCmd;
}

inline uint32_t resolveTimeoutMs(bool hasTimeoutMs, uint32_t timeoutMs) {
    return hasTimeoutMs ? timeoutMs : 0u;
}

} // namespace SelfTestCommandPolicy

#endif // INC_SELFTESTCOMMANDPOLICY_H_
