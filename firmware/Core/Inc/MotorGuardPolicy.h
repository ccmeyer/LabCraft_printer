#pragma once
#include "CoordinatedXyExecutor.h"

namespace MotorGuard {
enum class State { Cold, Checking, Ready, DiagTrip, SetupFailed };

// Only reset clears a latched DIAG or setup failure.
class Interlock {
    volatile State state = State::Cold;
public:
    bool ready() const { return state == State::Ready; }
    bool faulted() const { return state == State::DiagTrip || state == State::SetupFailed; }
    bool diagTripped() const { return state == State::DiagTrip; }
    bool begin() {
        if (state != State::Cold) return false;
        state = State::Checking;
        return true;
    }
    void finish(bool verified) {
        if (state == State::Checking) state = verified ? State::Ready : State::SetupFailed;
    }
    void failVerification() {
        if (state == State::Ready) state = State::SetupFailed;
    }
    bool disarm() {
        if (!ready()) return false;
        state = State::Cold;
        return true;
    }
    template<class Inhibit> void trip(Inhibit inhibit) {
        if (state != State::Checking && state != State::Ready) return;
        state = State::DiagTrip;
        inhibit();
    }
};

// Runs on the command task both before dispatching a dequeued item and when
// idle. Report/drain once, but continue refusing dispatch on every subsequent
// call (including after CLEAR or a transport reconnect).
template<class Service> bool blockFaultedDispatch(bool tripped, bool &reported, Service service) {
    if (!tripped) return false;
    if (!reported) {
        reported = true;
        service();
    }
    return true;
}

// The timer owns the snapshot and the final low-going cleanup. The faulting
// IRQ has already inhibited the bridges. Only pre-trip edges count as travel.
template<class Snapshot, class Stop, class LowerStep, class Notify>
bool stopDirectIfBlocked(bool blocked, Snapshot &snapshot, int32_t position,
                         uint32_t emittedEdges, Stop stop, LowerStep lower, Notify notify) {
    if (!blocked) return false;
    snapshot.state = decltype(snapshot.state)::Faulted;
    snapshot.terminalReason = decltype(snapshot.terminalReason)::ProfileFault;
    snapshot.endPosition = position;
    snapshot.emittedEdges = emittedEdges;
    stop();
    lower();
    notify();
    return true;
}

// Use the same executor as production. If STEP is already high, finish only
// its low-going cleanup with the bridges disabled. Never consume a planned edge.
inline CoordinatedXyExecutor::TickStatus trippedXyTick(
        const CoordinatedXyPlanner::CoordinatedXyPlan &plan,
        CoordinatedXyExecutor::Cursor &cursor, CoordinatedXyExecutor::TickResult &tick) {
    using namespace CoordinatedXyExecutor;
    const auto status = forcePlannerFault(cursor, tick);
    return status == TickStatus::CleanupPending ? onTimerUpdate(plan, cursor, tick) : status;
}
}
