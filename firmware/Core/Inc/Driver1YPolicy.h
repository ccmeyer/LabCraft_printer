#pragma once
#include "CoordinatedXyExecutor.h"
#include "Socket6Config.h"
#include "TMC2208Configuration.h"

namespace Driver1Y {
enum class State { Cold, Checking, Ready, DiagTrip, SetupFailed };

// A short rising pulse stays latched. Only the exclusive, numbered search can
// re-arm after a verified trial boundary. The target serializes this against EXTI.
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
    void failSharedSetup() {
        if (state == State::Ready) state = State::SetupFailed;
    }
    void startVerifiedTrial() { state = State::Cold; }
    template<class Inhibit> void trip(Inhibit inhibitXY) {
        if (state != State::Checking && state != State::Ready) return;
        state = State::DiagTrip;
        inhibitXY();
    }
};

// One broadcast per boot, on the first X-capable command after Y's live
// handshake. The shared 2208 bus has no per-driver acknowledgment.
class SharedDriverSetup {
    enum class Phase { Cold, Sending, Sent, Failed };
    volatile Phase phase = Phase::Cold;
public:
    bool sent() const { return phase == Phase::Sent; }
    bool sending() const { return phase == Phase::Sending; }

    template<class Driver, class SafeToWrite>
    bool apply(Driver *driver, SafeToWrite safeToWrite) {
        if (phase != Phase::Cold) return sent();
        phase = Phase::Sending;
        const bool ok = driver && safeToWrite() && driver->writeGCONF()
            && safeToWrite() && driver->writeCHOPCONF()
            && safeToWrite() && driver->writePWMCONF()
            && safeToWrite() && driver->writeTPWMTHRS() && safeToWrite();
        phase = ok ? Phase::Sent : Phase::Failed;
        return ok;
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

// Use the qualified socket 6 edge mode and current ceiling on the same carrier.
// SGTHRS and TCOOLTHRS are write-only. IFCNT must advance for each write.
template<class Bus> const char *configure(Bus &bus, uint8_t address = 0, uint8_t sensitivity = 20, bool stallEnabled = true) {
    using Reg = Socket6::WriteReg;
    uint32_t io, oldGconf, oldChop, count, value;
    if (!bus.read(6, io) || !Socket6::validPins(io, address)) return "identity/straps/ENN/STEP/DIAG";
    if (!bus.read(0, oldGconf) || !bus.read(0x6c, oldChop) || !(oldChop & 15u) ||
        !bus.read(2, count) || count > 255u) return "register baseline";
    constexpr auto production = TMC2208Configuration::buildValues();
    constexpr uint32_t stepMode = 0x3fu << 24;
    const uint32_t gconf = (oldGconf & ~0x10fu) | 0xc0u | (production.gconf & 0x100u);
    const uint32_t chop = (oldChop & ~stepMode) | (production.chopconf & stepMode) | (1u << 17);
    auto write = [&](Reg reg, uint32_t v) {
        count = uint8_t(count + 1u);
        return bus.writeRegister(reg, v) && bus.read(2, value) && value == count;
    };
    if (!write(Reg::CoolThreshold, 0) || !write(Reg::Config, gconf) ||
        !bus.read(0, value) || value != gconf || !write(Reg::Chop, chop) ||
        !bus.read(0x6c, value) || value != chop) return "chopper/edge mode";
    if (!write(Reg::HoldRunCurrent, 0x00081f08u) || !write(Reg::StallThreshold, sensitivity) ||
        !write(Reg::CoolThreshold, stallEnabled ? 1000 : 0)) return "current/threshold";
    if (!bus.read(1, value) || (value & 6u) || !bus.read(0x6f, value) ||
        (value & 0xf3fu) || !bus.read(6, io) || !Socket6::validPins(io, address)) return "driver health";
    return nullptr;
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
