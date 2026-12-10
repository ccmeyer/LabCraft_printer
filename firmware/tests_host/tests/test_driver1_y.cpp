#include "CppUTest/TestHarness.h"
#include "Driver1YPolicy.h"
#include "DirectStepperProfile.h"
#include "OrchestratorCompletionPolicy.h"
#include <deque>

namespace {
struct Carrier {
    uint32_t registers[128]{};
    unsigned transactions = 0, failAt = 0, writes = 0;
    bool ack = true;
    Carrier() {
        registers[6] = 0x21000001; // ENN high, address zero, STEP/DIAG low
        registers[2] = 254;
        registers[0x6c] = 0x10000053;
    }
    bool read(uint8_t reg, uint32_t &value) {
        value = registers[reg];
        return ++transactions != failAt;
    }
    bool writeRegister(Socket6::WriteReg reg, uint32_t value) {
        registers[static_cast<unsigned>(reg)] = value;
        ++writes;
        if (ack) registers[2] = uint8_t(registers[2] + 1);
        return ++transactions != failAt; // can fail after reaching the driver
    }
};
struct Snapshot {
    enum class State { Running, Faulted } state = State::Running;
    enum class Reason { None, ProfileFault } terminalReason = Reason::None;
    int32_t endPosition = 0;
    uint32_t emittedEdges = 0;
};
}

TEST_GROUP(Driver1Y) {};

namespace {
struct SharedCarrier {
    unsigned writes = 0, failAt = 0, order = 0;
    bool transmit(unsigned reg) {
        order = order * 10 + reg;
        return ++writes != failAt;
    }
    bool writeGCONF() { return transmit(1); }
    bool writeCHOPCONF() { return transmit(2); }
    bool writePWMCONF() { return transmit(3); }
    bool writeTPWMTHRS() { return transmit(4); }
};
}

TEST(Driver1Y, PoweredSharedSetupSendsBootRegistersOnceAndStopsAtFirstUartFailure) {
    const unsigned prefixes[] = {0, 1, 12, 123, 1234};
    for (unsigned failAt = 0; failAt <= 4; ++failAt) {
        Driver1Y::SharedDriverSetup setup;
        SharedCarrier bus;
        bus.failAt = failAt;
        auto safe = [&] { return setup.sending() && !setup.sent(); };
        CHECK_EQUAL(failAt == 0, setup.apply(&bus, safe));
        const unsigned writes = failAt ? failAt : 4;
        LONGS_EQUAL(writes, bus.writes);
        LONGS_EQUAL(prefixes[writes], bus.order);
        CHECK_FALSE(setup.sending());
        CHECK_EQUAL(!failAt, setup.apply(&bus, safe));
        LONGS_EQUAL(writes, bus.writes);
    }
}

TEST(Driver1Y, EnabledBridgeOrTripBeforeDuringOrAfterBroadcastRefusesArming) {
    for (unsigned failGuard = 0; failGuard <= 4; ++failGuard) {
        Driver1Y::Interlock interlock;
        CHECK(interlock.begin());
        interlock.finish(true);
        Driver1Y::SharedDriverSetup setup;
        SharedCarrier bus;
        unsigned guard = 0;
        CHECK_FALSE(setup.apply(&bus, [&] { return guard++ != failGuard; }));
        LONGS_EQUAL(failGuard, bus.writes);
        CHECK_FALSE(setup.apply(&bus, [] { return true; }));
        interlock.failSharedSetup();
        CHECK(interlock.faulted());
        CHECK_FALSE(interlock.diagTripped());
        CHECK_FALSE(interlock.begin());
    }
    Driver1Y::Interlock interlock;
    CHECK(interlock.begin());
    interlock.finish(true);
    interlock.trip([] {});
    interlock.failSharedSetup();
    CHECK(interlock.diagTripped());
}

TEST(Driver1Y, PrivateDriverUsesProductionEdgesAndAcknowledgesEveryWriteAcrossCounterWrap) {
    Carrier carrier;
    POINTERS_EQUAL(nullptr, Driver1Y::configure(carrier));
    LONGS_EQUAL(6, carrier.writes);
    LONGS_EQUAL(4, carrier.registers[2]);
    LONGS_EQUAL(0xc0, carrier.registers[0]);
    LONGS_EQUAL(0x33020053, carrier.registers[0x6c]);
    LONGS_EQUAL(0x81f08, carrier.registers[0x10]);
    LONGS_EQUAL(20, carrier.registers[0x40]);
    LONGS_EQUAL(1000, carrier.registers[0x14]);
}

TEST(Driver1Y, WrongChipAddressOrEnabledBridgeNeverReceivesAWrite) {
    for (const uint32_t io : {0x20000001u, 0x21000005u, 0x21000009u,
                              0x21000000u, 0x21000011u, 0x21000081u}) {
        Carrier carrier;
        carrier.registers[6] = io;
        CHECK(Driver1Y::configure(carrier));
        LONGS_EQUAL(0, carrier.writes);
    }
}

TEST(Driver1Y, MissingAcknowledgmentFaultStatusOrAnyPartialTransactionRefusesSetup) {
    Carrier reference;
    POINTERS_EQUAL(nullptr, Driver1Y::configure(reference));
    for (unsigned n = 1; n <= reference.transactions; ++n) {
        Carrier carrier;
        carrier.failAt = n;
        CHECK(Driver1Y::configure(carrier));
    }
    Carrier missingAck;
    missingAck.ack = false;
    CHECK(Driver1Y::configure(missingAck));
    Carrier fault;
    fault.registers[0x6f] = 2u;
    CHECK(Driver1Y::configure(fault));
}

TEST(Driver1Y, TripWhileArmingOrAfterArmingCannotBeOverwrittenBySetupOrReconnect) {
    for (const bool duringSetup : {false, true}) {
        Driver1Y::Interlock lock;
        unsigned cuts = 0;
        lock.trip([&] { ++cuts; }); // before the motor supply is admitted
        CHECK_FALSE(lock.ready());
        CHECK(lock.begin());
        if (!duringSetup) lock.finish(true);
        lock.trip([&] { ++cuts; });
        lock.finish(true);
        lock.trip([&] { ++cuts; });
        CHECK(lock.diagTripped());
        CHECK_FALSE(lock.ready());
        CHECK_FALSE(lock.begin());
        LONGS_EQUAL(1, cuts);
    }
    Driver1Y::Interlock failed;
    CHECK(failed.begin());
    failed.finish(false);
    CHECK(failed.faulted());
    CHECK_FALSE(failed.begin());
}

TEST(Driver1Y, DirectYTripStopsAtEveryEdgeBoundaryWithoutAnotherDrivenEdgeOrSuccess) {
    constexpr unsigned total = 40;
    for (unsigned tripAt = 0; tripAt <= total; ++tripAt) {
        Driver1Y::Interlock lock;
        CHECK(lock.begin());
        lock.finish(true);
        DirectStepperProfile::State profile{};
        CHECK(DirectStepperProfile::prepare(profile, total, 10, 10, 4000, 1000, 500, 65535));
        Snapshot snapshot;
        bool bridge = true, step = false, timer = true, notified = false;
        unsigned driven = 0, done = 0;
        while (timer) {
            if (done == tripAt) lock.trip([&] { bridge = false; });
            if (Driver1Y::stopDirectIfBlocked(!lock.ready(), snapshot, done / 2, done,
                    [&] { DirectStepperProfile::abort(profile); timer = false; },
                    [&] { if (bridge && step) ++driven; step = false; },
                    [&] { CHECK_FALSE(timer); CHECK_FALSE(step); notified = true; })) break;
            DirectStepperProfile::Sample sample{};
            CHECK(DirectStepperProfile::nextSample(profile, done, total - done, sample));
            step = !step;
            ++done;
            if (bridge) ++driven;
        }
        CHECK(notified);
        CHECK(profile.aborted);
        CHECK(snapshot.state == Snapshot::State::Faulted);
        LONGS_EQUAL(tripAt, snapshot.emittedEdges);
        LONGS_EQUAL(tripAt, driven);
    }
}

TEST(Driver1Y, CoordinatedTripCutsBothAxesAndOnlyCleansUpHighPinsInEitherDirection) {
    using namespace CoordinatedXyExecutor;
    for (const int dy : {-23, 23}) {
        CoordinatedXyPlanner::PlanRequest req{};
        req.deltaX = 41;
        req.deltaY = dy;
        req.requestedMasterRateHz = 40000;
        req.xLimits = req.yLimits = {40000, 140000};
        req.timer = {90000000, UINT32_MAX, 2000};
        CoordinatedXyPlanner::CoordinatedXyPlan plan{};
        CHECK(CoordinatedXyPlanner::prepare(req, plan) == CoordinatedXyPlanner::PlanStatus::Ready);
        for (unsigned tripAt = 0; tripAt < 41; ++tripAt) {
            Cursor cursor{};
            CHECK(arm(plan, cursor) == ArmStatus::Ready);
            CHECK(start(cursor) == ControlDisposition::Deferred);
            TickResult tick{};
            for (unsigned i = 0; i < tripAt; ++i) onTimerUpdate(plan, cursor, tick);
            const unsigned planned = cursor.plannedEdgeEvents;
            const bool xHigh = cursor.xStepHigh, yHigh = cursor.yStepHigh;
            CHECK(Driver1Y::trippedXyTick(plan, cursor, tick) == TickStatus::Faulted);
            CHECK(tick.stopTimer && tick.signalDone);
            CHECK(cursor.state == State::Faulted);
            LONGS_EQUAL(planned, cursor.plannedEdgeEvents);
            CHECK(tick.highMask == CoordinatedXyPlanner::EdgeMask::None);
            CHECK_EQUAL(xHigh, CoordinatedXyPlanner::contains(tick.lowMask, CoordinatedXyPlanner::EdgeMask::X));
            CHECK_EQUAL(yHigh, CoordinatedXyPlanner::contains(tick.lowMask, CoordinatedXyPlanner::EdgeMask::Y));
            CHECK_FALSE(cursor.xStepHigh || cursor.yStepHigh);
            CHECK(onTimerUpdate(plan, cursor, tick) == TickStatus::InvalidState);
        }
    }
}

TEST(Driver1Y, FaultDiscardsPendingAndAlreadyDequeuedMovesWithoutAcknowledgingExecution) {
    Driver1Y::Interlock lock;
    CHECK(lock.begin());
    lock.finish(true);
    bool reported = false;
    unsigned drains = 0, started = 0;
    uint32_t current = 11, lastExecuted = 10, retired = 10;
    std::deque<unsigned> queue{12,13,14};
    auto service = [&] {
        queue.clear();
        OrchestratorCompletionPolicy::retireFailedAcceptedCommands(14, current, retired);
        ++drains;
    };
    CHECK_FALSE(Driver1Y::blockFaultedDispatch(lock.faulted(), reported, service));
    queue.pop_front(); // item 12 has left the queue just before PG15 rises
    lock.trip([] {});
    for (unsigned attempt = 0; attempt < 4; ++attempt) {
        if (!Driver1Y::blockFaultedDispatch(lock.faulted(), reported, service)) {
            ++started;
            OrchestratorCompletionPolicy::retireCurrentCommand(12, lastExecuted, retired);
        }
        CHECK_FALSE(lock.begin()); // no session handshake or CLEAR can re-arm this state
    }
    CHECK(queue.empty());
    LONGS_EQUAL(1, drains);
    LONGS_EQUAL(0, started);
    LONGS_EQUAL(14, retired);
    LONGS_EQUAL(10, lastExecuted);
}
