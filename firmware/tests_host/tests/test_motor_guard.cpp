#include "CppUTest/TestHarness.h"
#include "MotorGuardPolicy.h"
#include "DirectStepperProfile.h"
#include "OrchestratorCompletionPolicy.h"
#include <deque>
#include "MotorUartPolicy.h"
#include "SixDriverPolicy.h"
#include "DiagnosticProfile.h"

namespace {
struct Carrier {
    uint32_t registers[128]{};
    unsigned transactions = 0, failAt = 0, writes = 0;
    bool ack = true;
    Carrier *leak = nullptr;
    Carrier() {
        registers[6] = 0x21000001; // ENN high, address zero, STEP/DIAG low
        registers[2] = 254;
        registers[0x6c] = 0x10000053;
    }
    bool read(uint8_t reg, uint32_t &value) {
        value = registers[reg];
        return ++transactions != failAt;
    }
    bool writeRegister(Tmc2209::WriteReg reg, uint32_t value) {
        registers[static_cast<unsigned>(reg)] = value;
        ++writes;
        if (ack) registers[2] = uint8_t(registers[2] + 1);
        if (leak) leak->registers[2] = uint8_t(leak->registers[2] + 1);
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

TEST_GROUP(MotorGuard) {};

TEST(MotorGuard, SixDriverSelectorsExcludeLegacyAndUnleasedPressure) {
    for (unsigned id = 0; id <= 65535; ++id) {
        const bool leased = id == 2019 || id == 2149;
        const bool safe = leased || id == 0 || id == 1054 || id == 2210;
        if (DiagnosticProfile::acceptsSixDriver(id, false, false) != safe ||
            DiagnosticProfile::acceptsSixDriver(id, true, false) != leased ||
            DiagnosticProfile::acceptsSixDriver(id, false, true) ||
            DiagnosticProfile::acceptsSixDriver(id, true, true))
            FAIL("Unexpected six-driver selector admission");
    }
}

TEST(MotorGuard, SixPrivateLinesRetainGantryThresholdsAndClearWarmPressureDrivers) {
    Carrier motors[6];
    Carrier *ports[] = {motors, motors+1, motors+2, motors+3, motors+4, motors+5};
    SixDriver::Counters counters;
    const unsigned sg[] = {16,20,24,24,0,0};
    for (auto *m : ports) m->registers[0x14] = m->registers[0x40] = 99;
    CHECK(!SixDriver::checkout(ports, counters));
    for (unsigned i=0; i<6; ++i) {
        LONGS_EQUAL(254, counters.before[i]);
        LONGS_EQUAL(4, counters.after[i]);
        LONGS_EQUAL(26, motors[i].transactions);
        LONGS_EQUAL(6, motors[i].writes);
        LONGS_EQUAL(0x00081f08, motors[i].registers[0x10]);
        LONGS_EQUAL(sg[i], motors[i].registers[0x40]);
        LONGS_EQUAL(i < 4 ? 1000 : 0, motors[i].registers[0x14]);
        LONGS_EQUAL(motors[0].registers[0x6c], motors[i].registers[0x6c]);
        LONGS_EQUAL(motors[0].registers[0], motors[i].registers[0]);
    }
}

TEST(MotorGuard, SixPrivateLinesRequireAllIdentitiesAcknowledgmentsAndIsolation) {
    for (unsigned i=0; i<6; ++i) {
        for (unsigned fault=0; fault<=29; ++fault) {
            Carrier motors[6];
            Carrier *ports[] = {motors, motors+1, motors+2, motors+3, motors+4, motors+5};
            SixDriver::Counters counters;
            if (!fault) motors[i].registers[6] = 0x21000005; // wrong address
            else if (fault == 27) motors[i].ack = false;
            else if (fault == 28) motors[i].leak = ports[(i+1)%6];
            else if (fault == 29) motors[i].leak = ports[(i+5)%6];
            else motors[i].failAt = fault;
            CHECK(SixDriver::checkout(ports, counters));
            if (fault <= 2) for (auto *m : ports) LONGS_EQUAL(0, m->writes);
        }
    }
}

TEST(MotorGuard, SixDriverSessionsAdmitOnlyOneVerifiedLiveFixturePerBoot) {
    for (bool pressure : {true, false}) {
        SixDriver::Gate gate;
        CHECK(!gate.begin(pressure, true, false));
        CHECK(!gate.begin(pressure, false, true));
        CHECK(!gate.allows(false) && !gate.allows(true));
        CHECK(gate.begin(pressure, true, true));
        CHECK(!gate.begin(!pressure, true, true));
        CHECK(gate.allows(pressure) && !gate.allows(!pressure));
        gate.close();
        CHECK(!gate.allows(false) && !gate.allows(true));
        CHECK(!gate.begin(pressure, true, true));
    }
}

TEST(MotorGuard, NativeDiagPulsesFreezesZPhaseAndBlocksAllFollowingDispatch) {
    LONGS_EQUAL(0, MotorUart::sources(0xfff1, 0x7fff, 0x7ff1));
    LONGS_EQUAL(15, MotorUart::sources(2, 1u << 15, 12));
    for (unsigned pin : {1u, 2u, 3u, 15u}) {
        const auto mask = pin == 1 ? 8u : pin == 2 ? 1u : pin == 3 ? 2u : 4u;
        LONGS_EQUAL(mask, MotorUart::sources(0, 0, 1u << pin));
        LONGS_EQUAL(mask, MotorUart::sources(pin == 15 ? 0 : 1u << pin, pin == 15 ? 1u << pin : 0, 0));
        for (unsigned edge = 0; edge <= 40; ++edge) {
            MotorGuard::Interlock lock;
            CHECK(lock.begin());
            lock.finish(true);
            Snapshot snapshot;
            bool inhibited = false, stopped = false, notified = false, reported = false;
            lock.trip([&] { inhibited = true; });
            CHECK(MotorGuard::stopDirectIfBlocked(!lock.ready(), snapshot, edge/2, edge,
                [&] { stopped = true; }, [] {}, [&] { notified = true; }));
            CHECK(inhibited && stopped && notified);
            LONGS_EQUAL(edge, snapshot.emittedEdges);
            unsigned cancels = 0;
            for (int i=0; i<3; ++i)
                CHECK(MotorGuard::blockFaultedDispatch(lock.faulted(), reported, [&] { ++cancels; }));
            LONGS_EQUAL(1, cancels);
            CHECK_FALSE(lock.begin());
        }
    }
}

TEST(MotorGuard, UartQuietTimeYieldsAndStillHonorsTheGuardAndAbsoluteTimeout) {
    struct Clock {
        uint32_t cycle = 0xfffffff0u, ms = 0;
        bool tripped = false;
        const char *service() const { return tripped ? "DIAG" : nullptr; }
        uint32_t now() const { return cycle; }
        uint32_t millis() const { return ms; }
    } clock;
    CHECK(!MotorUart::waitMinimum(clock, 34, [&] { clock.cycle += 10; ++clock.ms; }));
    LONGS_EQUAL(4, clock.ms);
    STRCMP_EQUAL("wait_timeout", MotorUart::waitMinimum(clock, 34, [&] { ++clock.ms; }));
    LONGS_EQUAL(29, clock.ms);
    STRCMP_EQUAL("DIAG", MotorUart::waitMinimum(clock, 34, [&] { clock.tripped = true; }));
}

TEST(MotorGuard, PrivateDriverUsesProductionEdgesAndAcknowledgesEveryWriteAcrossCounterWrap) {
    Carrier carrier;
    POINTERS_EQUAL(nullptr, Tmc2209::configure(carrier));
    LONGS_EQUAL(6, carrier.writes);
    LONGS_EQUAL(4, carrier.registers[2]);
    LONGS_EQUAL(0xc0, carrier.registers[0]);
    LONGS_EQUAL(0x33020053, carrier.registers[0x6c]);
    LONGS_EQUAL(0x81f08, carrier.registers[0x10]);
    LONGS_EQUAL(20, carrier.registers[0x40]);
    LONGS_EQUAL(1000, carrier.registers[0x14]);
}

TEST(MotorGuard, WrongChipAddressOrEnabledBridgeNeverReceivesAWrite) {
    for (const uint32_t io : {0x20000001u, 0x21000005u, 0x21000009u,
                              0x21000000u, 0x21000011u, 0x21000081u}) {
        Carrier carrier;
        carrier.registers[6] = io;
        CHECK(Tmc2209::configure(carrier));
        LONGS_EQUAL(0, carrier.writes);
    }
}

TEST(MotorGuard, MissingAcknowledgmentFaultStatusOrAnyPartialTransactionRefusesSetup) {
    Carrier reference;
    POINTERS_EQUAL(nullptr, Tmc2209::configure(reference));
    for (unsigned n = 1; n <= reference.transactions; ++n) {
        Carrier carrier;
        carrier.failAt = n;
        CHECK(Tmc2209::configure(carrier));
    }
    Carrier missingAck;
    missingAck.ack = false;
    CHECK(Tmc2209::configure(missingAck));
    Carrier fault;
    fault.registers[0x6f] = 2u;
    CHECK(Tmc2209::configure(fault));
}

TEST(MotorGuard, TripWhileArmingOrAfterArmingCannotBeOverwrittenBySetupOrReconnect) {
    for (const bool duringSetup : {false, true}) {
        MotorGuard::Interlock lock;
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
    MotorGuard::Interlock failed;
    CHECK(failed.begin());
    failed.finish(false);
    CHECK(failed.faulted());
    CHECK_FALSE(failed.begin());
}

TEST(MotorGuard, DirectTripFromAnyGantryDriverStopsAtEveryEdgeBoundaryWithoutAnotherDrivenEdgeOrSuccess) {
    constexpr unsigned total = 40;
    for (unsigned pin : {1u, 2u, 3u, 15u}) for (unsigned tripAt = 0; tripAt <= total; ++tripAt) {
        MotorGuard::Interlock lock;
        CHECK(lock.begin());
        lock.finish(true);
        DirectStepperProfile::State profile{};
        CHECK(DirectStepperProfile::prepare(profile, total, 10, 10, 4000, 1000, 500, 65535));
        Snapshot snapshot;
        bool bridge = true, step = false, timer = true, notified = false;
        unsigned driven = 0, done = 0;
        while (timer) {
            const unsigned pending = done == tripAt ? 1u << pin : 0u;
            if (MotorUart::sources(0, 0, pending))
                lock.trip([&] { bridge = false; });
            if (MotorGuard::stopDirectIfBlocked(!lock.ready(), snapshot, done / 2, done,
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

TEST(MotorGuard, CoordinatedTripCutsBothAxesAndOnlyCleansUpHighPinsInEitherDirection) {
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
        for (unsigned pin : {1u, 2u, 3u, 15u}) for (unsigned tripAt = 0; tripAt < 41; ++tripAt) {
            Cursor cursor{};
            CHECK(arm(plan, cursor) == ArmStatus::Ready);
            CHECK(start(cursor) == ControlDisposition::Deferred);
            TickResult tick{};
            for (unsigned i = 0; i < tripAt; ++i) onTimerUpdate(plan, cursor, tick);
            const unsigned planned = cursor.plannedEdgeEvents;
            const bool xHigh = cursor.xStepHigh, yHigh = cursor.yStepHigh;
            MotorGuard::Interlock interlock;
            CHECK(interlock.begin());
            interlock.finish(true);
            bool inhibited = false;
            if (MotorUart::sources(0, 0, 1u << pin)) interlock.trip([&] { inhibited = true; });
            CHECK(inhibited && !interlock.ready());
            CHECK(MotorGuard::trippedXyTick(plan, cursor, tick) == TickStatus::Faulted);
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

TEST(MotorGuard, Timing2097PreservesChecksumsAndInhibitsAtPhaseBoundaries) {
    using namespace CoordinatedXyExecutor;
    using CoordinatedXyPlanner::EdgeMask;
    auto referenceHash = [](uint32_t hash, uint32_t word) {
        for (unsigned byte = 0; byte < 4; ++byte) {
            hash = (hash ^ (word & 255u)) * 16777619u;
            word >>= 8;
        }
        return hash;
    };
    const int legs[][2] = {{43750, 0}, {-43750, 0}, {0, 33500},
                           {0, -33500}, {43750, 33500}, {-43750, -33500}};
    for (const auto& leg : legs) {
        CoordinatedXyPlanner::PlanRequest req{};
        req.deltaX = leg[0];
        req.deltaY = leg[1];
        req.xLimits = req.yLimits = {40000, 140000};
        req.timer = {90000000, UINT32_MAX, 2000};
        CoordinatedXyPlanner::CoordinatedXyPlan plan{};
        CHECK(CoordinatedXyPlanner::prepare(req, plan) == CoordinatedXyPlanner::PlanStatus::Ready);
        Cursor cursor{};
        CHECK(arm(plan, cursor) == ArmStatus::Ready);
        CHECK(start(cursor) == ControlDisposition::Deferred);
        uint32_t masks = 2166136261u, periods = masks;
        const auto cruise = plan.accelerationEdges, decel = cruise + plan.cruiseEdges;
        CHECK(cruise && plan.cruiseEdges && plan.decelerationEdges);
        for (unsigned i = 0; i < plan.masterEdges; ++i) {
            // Inject into a copy so each leg also runs to normal completion.
            if (i == 0 || i + 1 == cruise || i == cruise || i == plan.masterEdges / 2 ||
                i + 1 == decel || i == decel || i + 1 == plan.masterEdges) {
                for (unsigned pin : {1u, 2u, 3u, 15u}) for (bool pending : {false, true}) {
                    Cursor stopped = cursor;
                    TickResult fault{};
                    MotorGuard::Interlock lock;
                    CHECK(lock.begin());
                    lock.finish(true);
                    const unsigned bit = 1u << pin;
                    bool inhibited = false;
                    if (MotorUart::sources(!pending && pin != 15 ? bit : 0,
                                            !pending && pin == 15 ? bit : 0, pending ? bit : 0))
                        lock.trip([&] { inhibited = true; });
                    CHECK(inhibited && !lock.ready());
                    CHECK(MotorGuard::trippedXyTick(plan, stopped, fault) == TickStatus::Faulted);
                    CHECK(fault.stopTimer && fault.signalDone && fault.highMask == EdgeMask::None);
                    CHECK_EQUAL(cursor.xStepHigh, CoordinatedXyPlanner::contains(fault.lowMask, EdgeMask::X));
                    CHECK_EQUAL(cursor.yStepHigh, CoordinatedXyPlanner::contains(fault.lowMask, EdgeMask::Y));
                    LONGS_EQUAL(i, stopped.plannedEdgeEvents);
                    CHECK(onTimerUpdate(plan, stopped, fault) == TickStatus::InvalidState);
                }
            }
            masks = referenceHash(masks, static_cast<uint32_t>(cursor.cachedEvent.mask));
            periods = referenceHash(periods, cursor.cachedEvent.arr);
            TickResult tick{};
            onTimerUpdate(plan, cursor, tick);
        }
        CHECK(cursor.state == State::Completed);
        LONGS_EQUAL(plan.xEdges, cursor.xActiveEdges);
        LONGS_EQUAL(plan.yEdges, cursor.yActiveEdges);
        UNSIGNED_LONGS_EQUAL(masks, cursor.maskChecksum);
        UNSIGNED_LONGS_EQUAL(periods, cursor.arrChecksum);
    }
}

TEST(MotorGuard, FaultDiscardsPendingAndAlreadyDequeuedMovesWithoutAcknowledgingExecution) {
    MotorGuard::Interlock lock;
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
    CHECK_FALSE(MotorGuard::blockFaultedDispatch(lock.faulted(), reported, service));
    queue.pop_front(); // item 12 has left the queue just before PG15 rises
    lock.trip([] {});
    for (unsigned attempt = 0; attempt < 4; ++attempt) {
        if (!MotorGuard::blockFaultedDispatch(lock.faulted(), reported, service)) {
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

TEST(MotorGuard, NativeApplicationNeedsSixVerifiedDriversAndCannotBorrowAServiceLease) {
    for (bool pressure : {false, true}) {
        SixDriver::Gate gate;
        CHECK_FALSE(gate.openApplication(false, true));
        CHECK_FALSE(gate.openApplication(true, false));
        CHECK(gate.cold());
        CHECK(gate.openApplication(true, true));
        CHECK(gate.allows(false) && gate.allows(true));
        CHECK_FALSE(gate.begin(pressure, true, true));
        CHECK_FALSE(gate.leased(pressure));
        gate.disableApplication();
        CHECK(gate.cold());
        CHECK_FALSE(gate.allows(false) || gate.allows(true));
        CHECK(gate.begin(pressure, true, true));
        gate.disableApplication(); // An application disable cannot clear a lease.
        CHECK_FALSE(gate.openApplication(true, true));
        CHECK(gate.leased(pressure) && !gate.allows(!pressure));
        gate.close();
        gate.disableApplication();
        CHECK_FALSE(gate.openApplication(true, true));
    }
}

TEST(MotorGuard, MotorDisableRequiresFreshCheckoutButCannotClearAnExistingFault) {
    for (unsigned fault = 0; fault < 3; ++fault) {
        MotorGuard::Interlock state;
        CHECK(state.begin());
        state.finish(true);
        if (fault == 1) state.trip([] {});
        if (fault == 2) state.failVerification();
        CHECK_EQUAL(!fault, state.disarm());
        CHECK_FALSE(state.ready());
        CHECK_EQUAL(!fault, state.begin());
        state.finish(true);
        CHECK_EQUAL(!fault, state.ready());
        CHECK_EQUAL(bool(fault), state.faulted());
    }
}

TEST(MotorGuard, NativeProductionSeparatesAppCalibrationAndPassiveOrLeasedProbes) {
    using namespace DiagnosticProfile;
    for (unsigned id = 0; id <= 65535; ++id) {
        const bool passive = id == 0 || id == 1054 || id == 2210 || id == 2019;
        const bool timing = id == 0 || id == 1054 || id == 2210 || id == 2097;
        if (acceptsNative(id, false, false, false) != passive ||
            acceptsNative(id, false, true, false) ||
            requiresApplication(id, false, false) || requiresApplication(id, false, true) ||
            acceptsSixDriver(id, true, false, true) != (id == 2097) ||
            acceptsSixDriver(id, false, false, true) != timing ||
            acceptsSixDriver(id, true, true, true)) FAIL("native SAFE or timing selection");
        for (bool pressure : {false, true}) {
            const bool actuator = id == 2009 || id == 2298 || id == 2299 || id == 2499 || id == 2500 ||
                (pressure && ((id >= 2101 && id <= 2104) || id == 2110));
            if (requiresApplication(id, true, pressure) != actuator ||
                acceptsNative(id, true, pressure, false) != (actuator || (id == 2019 && !pressure)))
                FAIL("unexpected Production authorization");
            if (retired(id) && (acceptsNative(id, true, pressure, true) ||
                               requiresApplication(id, true, pressure, true))) FAIL("retired FULL selector");
        }
    }
    CHECK_FALSE(requiresApplication(2097, true, false, true));
    CHECK_FALSE(requiresApplication(2149, true, false, true));
    CHECK_FALSE(requiresApplication(1049, true, false, true));
    CHECK(requiresApplication(2002, true, false, true));
    CHECK(requiresApplication(2301, true, true, true));
}

TEST(MotorGuard, SixDriverWarmRestartRechecksAllSixBeforeAnyWrite) {
    Carrier motors[6];
    Carrier *ports[] = {motors, motors+1, motors+2, motors+3, motors+4, motors+5};
    SixDriver::Counters counts;
    CHECK_FALSE(SixDriver::checkout(ports, counts));
    unsigned total = 0;
    for (auto *driver : ports) total += driver->transactions;
    LONGS_EQUAL(156, total);
    motors[5].registers[6] &= ~1u; // R still enabled after a previous session
    CHECK(SixDriver::checkout(ports, counts));
    LONGS_EQUAL(5, counts.socket);
    for (auto *driver : ports) LONGS_EQUAL(6, driver->writes);
    motors[5].registers[6] |= 1u;
    ports[4] = ports[5]; // two pads connected to the same device
    CHECK(SixDriver::checkout(ports, counts));
}
