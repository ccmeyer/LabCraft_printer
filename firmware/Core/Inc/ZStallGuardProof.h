#pragma once
#include <stdint.h>

// A single, free-space DRIVER0 check per boot. All distances are logical
// units (one active STEP edge per unit in the qualification profile).
namespace ZStallGuard {
constexpr uint32_t travel = 800, rate = 2000, tail = 50;
enum class Phase { Cold, Out, Back, Holding, Armed, Follower, Spent, Fault };
struct Proof {
    volatile Phase phase = Phase::Cold;
    volatile uint32_t seq = 0, edges = 0, limit = 0;
    volatile bool diag = false;
    volatile bool startPending = false;

    void fail() { phase = Phase::Fault; }
    void observe(bool asserted) {
        if (asserted && phase != Phase::Cold && phase != Phase::Fault) { diag = true; fail(); }
    }
    bool start(uint32_t id, unsigned dir, uint32_t distance, uint32_t speed) {
        const Phase next = phase == Phase::Out && dir == 1 && distance == travel ? Phase::Back :
            phase == Phase::Back && dir == 0 && distance == travel ? Phase::Holding :
            phase == Phase::Armed && dir == 1 && distance == travel ? Phase::Follower :
            phase == Phase::Follower && dir == 0 && distance == tail ? Phase::Spent : Phase::Fault;
        if (!id || speed != rate || next == Phase::Fault || (seq && edges != limit)) {
            fail();
            return false;
        }
        seq = id;
        edges = 0;
        limit = distance;
        phase = next;
        startPending = true;
        return true;
    }
    bool consumeStart(bool direction, uint32_t distance, uint32_t speed) {
        const bool positive = phase == Phase::Back || phase == Phase::Follower;
        if (!startPending || phase == Phase::Fault || direction != positive || distance != limit || speed != rate) {
            fail();
            return false;
        }
        startPending = false;
        return true;
    }
    // The target serializes this with EXTI1. Never lower STEP for cleanup
    // after DIAG: DEDGE would turn that transition into another motor step.
    template<class Toggle> bool edge(bool asserted, Toggle toggle) {
        observe(asserted);
        if (!seq || startPending || phase == Phase::Fault) return false;
        if (edges >= limit) { fail(); return false; }
        toggle();
        ++edges;
        return true;
    }
};
}
