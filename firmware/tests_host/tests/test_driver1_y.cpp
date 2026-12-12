#include "CppUTest/TestHarness.h"
#include "Driver1YPolicy.h"
#include "DualXQualification.h"
#include "Driver1FrameStop.h"
#include "Driver1Search.h"
#include "Driver1Measurement.h"
#include "DirectStepperProfile.h"
#include "OrchestratorCompletionPolicy.h"
#include <deque>
#include "ZStallGuardProof.h"
#include "GantryUartPolicy.h"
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
    bool writeRegister(Socket6::WriteReg reg, uint32_t value) {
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

TEST_GROUP(Driver1Y) {};

TEST(Driver1Y, SixDriverSelectorsExcludeLegacyAndUnleasedPressure) {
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

TEST(Driver1Y, SixPrivateLinesRetainGantryThresholdsAndClearWarmPressureDrivers) {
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

TEST(Driver1Y, SixPrivateLinesRequireAllIdentitiesAcknowledgmentsAndIsolation) {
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

TEST(Driver1Y, SixDriverSessionsAdmitOnlyOneVerifiedLiveFixturePerBoot) {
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

TEST(Driver1Y, NormalMotionChecksAllWindowsAndNeverSelectsASensitiveProof) {
    for (unsigned fault = 0; fault <= 4; ++fault) {
        Carrier z, y, right, left;
        Carrier *drivers[] = {&z, &y, &right, &left};
        if (fault) drivers[fault-1]->ack = false;
        GantryUart::Counts before{}, after{};
        DualX::Identity pair;
        const auto failure = GantryUart::checkout(z, y, right, left, before, after, pair, GantryUart::motion);
        CHECK_EQUAL(fault != 0, failure != nullptr);
        if (fault) continue;
        LONGS_EQUAL(108, z.transactions + y.transactions + right.transactions + left.transactions);
        for (auto *driver : drivers) {
            LONGS_EQUAL(1000, driver->registers[0x14]);
            LONGS_EQUAL(6, driver->writes);
        }
        LONGS_EQUAL(24, right.registers[0x40]);
        LONGS_EQUAL(24, left.registers[0x40]);
        LONGS_EQUAL(20, y.registers[0x40]);
        LONGS_EQUAL(16, z.registers[0x40]);
    }
}

TEST(Driver1Y, NativeDiagPulsesFreezesZPhaseAndBlocksAllFollowingDispatch) {
    LONGS_EQUAL(0, GantryUart::sources(0xfff1, 0x7fff, 0x7ff1));
    LONGS_EQUAL(15, GantryUart::sources(2, 1u << 15, 12));
    for (unsigned pin : {1u, 2u, 3u, 15u}) {
        const auto mask = pin == 1 ? 8u : pin == 2 ? 1u : pin == 3 ? 2u : 4u;
        LONGS_EQUAL(mask, GantryUart::sources(0, 0, 1u << pin));
        LONGS_EQUAL(mask, GantryUart::sources(pin == 15 ? 0 : 1u << pin, pin == 15 ? 1u << pin : 0, 0));
        for (unsigned edge = 0; edge <= 40; ++edge) {
            Driver1Y::Interlock lock;
            CHECK(lock.begin());
            lock.finish(true);
            Snapshot snapshot;
            bool inhibited = false, stopped = false, notified = false, reported = false;
            lock.trip([&] { inhibited = true; });
            CHECK(Driver1Y::stopDirectIfBlocked(!lock.ready(), snapshot, edge/2, edge,
                [&] { stopped = true; }, [] {}, [&] { notified = true; }));
            CHECK(inhibited && stopped && notified);
            LONGS_EQUAL(edge, snapshot.emittedEdges);
            unsigned cancels = 0;
            for (int i=0; i<3; ++i)
                CHECK(Driver1Y::blockFaultedDispatch(lock.faulted(), reported, [&] { ++cancels; }));
            LONGS_EQUAL(1, cancels);
            CHECK_FALSE(lock.begin());
        }
    }
}

TEST(Driver1Y, NativePortsVerifyAllPeersBeforeWritingAndDetectCrossWiring) {
    for (unsigned fault = 0; fault < 7; ++fault) {
        Carrier z, y, right, left;
        if (fault == 1) left.registers[6] |= 4;  // legacy MS1 jumper
        if (fault == 2) right.failAt = 2;
        if (fault == 3) z.leak = &y;
        if (fault == 4) left.leak = &z;
        if (fault == 5) right.leak = &left;
        if (fault == 6) y.ack = false;
        GantryUart::Counts before{}, after{};
        DualX::Identity pair;
        const char *error = GantryUart::checkout(z, y, right, left, before, after, pair);
        CHECK_EQUAL(fault != 0, error != nullptr);
        if (fault == 1 || fault == 2) LONGS_EQUAL(0, z.writes+y.writes+right.writes+left.writes);
        if (!fault) {
            LONGS_EQUAL(108, z.transactions+y.transactions+right.transactions+left.transactions);
            LONGS_EQUAL(0, z.registers[0x14]);
            LONGS_EQUAL(20, y.registers[0x40]);
            LONGS_EQUAL(4, after.left);
            LONGS_EQUAL(4, after.right);
            LONGS_EQUAL(4, after.z);
            LONGS_EQUAL(4, after.y);
        }
    }
}

TEST(Driver1Y, NativeArmUsesOnlyTwoWritesAndRejectsStaleOrCoupledDrivers) {
    for (unsigned fault = 0; fault < 7; ++fault) {
        Carrier z, y, right, left;
        z.registers[2] = y.registers[2] = right.registers[2] = left.registers[2] = 255;
        const GantryUart::Counts verified{255,255,255,255};
        if (fault == 2) z.registers[2] = 0;
        if (fault == 3) left.registers[2] = 0;
        if (fault == 4) right.leak = &left;
        if (fault == 5) left.leak = &y;
        if (fault == 6) right.ack = false;
        const bool ok = GantryUart::arm(z, y, right, left, verified, fault == 0);
        CHECK_EQUAL(fault < 2, ok);
        LONGS_EQUAL(0, z.writes+y.writes);
        if (fault == 2 || fault == 3) LONGS_EQUAL(0, right.writes+left.writes);
        if (ok) {
            LONGS_EQUAL(1, right.writes);
            LONGS_EQUAL(1, left.writes);
            LONGS_EQUAL(fault == 0 ? 255 : 0, right.registers[0x40]);
            LONGS_EQUAL(fault == 0 ? 0 : 255, left.registers[0x40]);
            CHECK_FALSE(GantryUart::arm(z, y, right, left, verified, false));
        }
    }
}

TEST(Driver1Y, UartQuietTimeYieldsAndStillHonorsTheGuardAndAbsoluteTimeout) {
    struct Clock {
        uint32_t cycle = 0xfffffff0u, ms = 0;
        bool tripped = false;
        const char *service() const { return tripped ? "DIAG" : nullptr; }
        uint32_t now() const { return cycle; }
        uint32_t millis() const { return ms; }
    } clock;
    CHECK(!GantryUart::waitMinimum(clock, 34, [&] { clock.cycle += 10; ++clock.ms; }));
    LONGS_EQUAL(4, clock.ms);
    STRCMP_EQUAL("wait_timeout", GantryUart::waitMinimum(clock, 34, [&] { ++clock.ms; }));
    LONGS_EQUAL(29, clock.ms);
    STRCMP_EQUAL("DIAG", GantryUart::waitMinimum(clock, 34, [&] { clock.tripped = true; }));
}

TEST(Driver1Y, ZTripFreezesEitherStepLevelAndRetiresQueuedMotion) {
    using namespace ZStallGuard;
    for (unsigned stopAt : {0u, 1u, 2u, travel-1}) {
        Proof z;
        z.phase = Phase::Armed;
        CHECK(z.start(10, 1, travel, rate));
        CHECK(z.consumeStart(true, travel, rate));
        bool step = false;
        for (unsigned i=0; i<stopAt; ++i) CHECK(z.edge(false, [&] { step = !step; }));
        const bool heldLevel = step;
        CHECK_FALSE(z.edge(true, [&] { step = !step; }));
        CHECK_FALSE(z.edge(false, [&] { step = !step; }));
        CHECK_EQUAL(heldLevel, step);
        CHECK_EQUAL(stopAt, z.edges);
        CHECK(z.diag);
        bool reported = false;
        uint32_t current = 10, retired = 9;
        std::deque<unsigned> queued{11};
        auto drain = [&] {
            queued.clear();
            OrchestratorCompletionPolicy::retireFailedAcceptedCommands(11, current, retired);
        };
        CHECK(Driver1Y::blockFaultedDispatch(z.phase == Phase::Fault, reported, drain));
        CHECK(queued.empty());
        CHECK_EQUAL(11u, retired);
        CHECK_FALSE(z.start(11, 0, tail, rate));
    }
}

TEST(Driver1Y, ZControlRespectsDirectionAndIndependentEdgeBound) {
    using namespace ZStallGuard;
    Proof z;
    CHECK_FALSE(z.start(1, 1, travel, rate));
    Proof live;
    live.phase = Phase::Out;
    CHECK(live.start(2, 1, travel, rate));
    CHECK(live.consumeStart(true, travel, rate));
    for (unsigned i=0; i<travel; ++i) CHECK(live.edge(false, [] {}));
    CHECK(live.start(3, 0, travel, rate));
    CHECK(live.consumeStart(false, travel, rate));
    for (unsigned i=0; i<travel; ++i) CHECK(live.edge(false, [] {}));
    CHECK_FALSE(live.edge(false, [] {}));
    CHECK(live.phase == Phase::Fault);
}

TEST(Driver1Y, EachXAddressHasItsOwnSettingsAndWriteCounter) {
    for (unsigned fault = 0; fault <= 6; ++fault) {
        Carrier r, l;
        l.registers[6] |= 4;
        if (fault == 1) r.registers[6] |= 4;
        if (fault == 2) l.registers[6] &= ~4u;
        if (fault == 3) r.leak = &l;
        if (fault == 4) l.leak = &r;
        if (fault == 5) l.ack = false;
        if (fault == 6) r.failAt = 1;
        DualX::Identity counts;
        const char *error = DualX::configurePair(r, l, counts, 255, 0);
        CHECK_EQUAL(fault != 0, error != nullptr);
        if (fault == 1 || fault == 2 || fault == 6) LONGS_EQUAL(0, r.writes + l.writes);
        if (!fault) {
            LONGS_EQUAL(4, counts.afterRight[0]);
            LONGS_EQUAL(254, counts.afterRight[1]);
            LONGS_EQUAL(4, counts.afterLeft[0]);
            LONGS_EQUAL(4, counts.afterLeft[1]);
            LONGS_EQUAL(255, r.registers[0x40]);
            LONGS_EQUAL(0, l.registers[0x40]);
        }
    }
    uint8_t request[4], packet[8];
    Socket6::readFrame(6, request, 1);
    Socket6::registerFrame(Socket6::WriteReg::StallThreshold, 255, packet, 1);
    LONGS_EQUAL(1, request[1]);
    LONGS_EQUAL(1, packet[1]);
    LONGS_EQUAL(Socket6::crc(request, 3), request[3]);
    LONGS_EQUAL(Socket6::crc(packet, 7), packet[7]);
}

TEST(Driver1Y, EitherLevelOrPendingPulseLatchesOneSourceAndInhibitsAllThreeBridges) {
    for (unsigned a = 0; a < 4; ++a) for (unsigned b = 0; b < 4; ++b) {
        const unsigned mask = DualX::sources((a << 2) | 1, (b << 2) | (1u << 15));
        LONGS_EQUAL(a | b, mask);
        Driver1Y::Interlock lock;
        CHECK(lock.begin());
        lock.finish(true);
        bool xr = true, xl = true, y = true;
        unsigned source = 0;
        if (mask) lock.trip([&] { source = mask; xr = xl = y = false; });
        if (mask) lock.trip([&] { FAIL("Second interrupt overwrote first source"); });
        CHECK_EQUAL(mask != 0, lock.faulted());
        CHECK_EQUAL(mask == 0, xr || xl || y);
        LONGS_EQUAL(mask, source);
        if (mask) STRCMP_EQUAL(mask == 1 ? "X-right PE2 DIAG" : mask == 2 ? "X-left PE3 DIAG" : "both X DIAG",
                               DualX::sourceName(source));
    }
}

TEST(Driver1Y, LegacyBusEmitsTheWholePacketWith8N1AndFailsIdleHigh) {
    struct Pin {
        uint32_t time = UINT32_MAX - 50u;
        bool high = true;
        unsigned bits = 0, late = 0, mismatch = 0;
        bool sent[81]{};
        uint32_t now() const { return time; }
        void drive(bool v) { sent[bits++] = high = v; }
        bool level() const { return mismatch == bits ? !high : high; }
        bool waitUntil(uint32_t end, uint32_t period) {
            LONGS_EQUAL(period, uint32_t(end - time));
            time = end;
            return bits != late;
        }
    };
    const uint8_t bytes[8] = {5,0,0x80,0,0,0,0xc0,0x35};
    for (unsigned fault = 0; fault < 3; ++fault) {
        Pin pin;
        if (fault == 1) pin.late = 39;
        if (fault == 2) pin.mismatch = 67;
        CHECK_EQUAL(fault == 0, DualX::transmit2208(pin, bytes, 1563));
        CHECK(pin.high);
        if (fault) LONGS_EQUAL((fault == 1 ? 39 : 67) + 1, pin.bits);
        else {
            LONGS_EQUAL(80, pin.bits);
            for (unsigned i = 0; i < 8; ++i) {
                CHECK(!pin.sent[10*i] && pin.sent[10*i+9]);
                for (unsigned b = 0; b < 8; ++b)
                    CHECK_EQUAL(bool(bytes[i] & (1u << b)), pin.sent[10*i+1+b]);
            }
        }
    }
}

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

TEST(Driver1Y, DirectTripFromAnyGantryDriverStopsAtEveryEdgeBoundaryWithoutAnotherDrivenEdgeOrSuccess) {
    constexpr unsigned total = 40;
    for (unsigned pin : {1u, 2u, 3u, 15u}) for (unsigned tripAt = 0; tripAt <= total; ++tripAt) {
        Driver1Y::Interlock lock;
        CHECK(lock.begin());
        lock.finish(true);
        DirectStepperProfile::State profile{};
        CHECK(DirectStepperProfile::prepare(profile, total, 10, 10, 4000, 1000, 500, 65535));
        Snapshot snapshot;
        bool bridge = true, step = false, timer = true, notified = false;
        unsigned driven = 0, done = 0;
        while (timer) {
            const unsigned pending = done == tripAt ? 1u << pin : 0u;
            if (GantryUart::sources(0, 0, pending))
                lock.trip([&] { bridge = false; });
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
        for (unsigned pin : {1u, 2u, 3u, 15u}) for (unsigned tripAt = 0; tripAt < 41; ++tripAt) {
            Cursor cursor{};
            CHECK(arm(plan, cursor) == ArmStatus::Ready);
            CHECK(start(cursor) == ControlDisposition::Deferred);
            TickResult tick{};
            for (unsigned i = 0; i < tripAt; ++i) onTimerUpdate(plan, cursor, tick);
            const unsigned planned = cursor.plannedEdgeEvents;
            const bool xHigh = cursor.xStepHigh, yHigh = cursor.yStepHigh;
            Driver1Y::Interlock interlock;
            CHECK(interlock.begin());
            interlock.finish(true);
            bool inhibited = false;
            if (GantryUart::sources(0, 0, 1u << pin)) interlock.trip([&] { inhibited = true; });
            CHECK(inhibited && !interlock.ready());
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

TEST(Driver1Y, Timing2097PreservesChecksumsAndInhibitsAtPhaseBoundaries) {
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
                    Driver1Y::Interlock lock;
                    CHECK(lock.begin());
                    lock.finish(true);
                    const unsigned bit = 1u << pin;
                    bool inhibited = false;
                    if (GantryUart::sources(!pending && pin != 15 ? bit : 0,
                                            !pending && pin == 15 ? bit : 0, pending ? bit : 0))
                        lock.trip([&] { inhibited = true; });
                    CHECK(inhibited && !lock.ready());
                    CHECK(Driver1Y::trippedXyTick(plan, stopped, fault) == TickStatus::Faulted);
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

TEST(Driver1Y, FrameArmingRequiresExactHomedGeometrySpeedAndSingleUse) {
    Driver1Y::FrameStop trial;
    CHECK_FALSE(trial.arm(8000, 3200, 7744, -1960, 2000, false, 0));
    CHECK_FALSE(trial.arm(7998, 3200, 7744, -1960, 2000, true, 0));
    CHECK_FALSE(trial.arm(8000, 3198, 7744, -1960, 2000, true, 0));
    CHECK_FALSE(trial.arm(8000, 3200, 7742, -1960, 2000, true, 0));
    CHECK_FALSE(trial.arm(8000, 3200, 7744, -1959, 2000, true, 0));
    CHECK_FALSE(trial.arm(8000, 3200, 7744, INT32_MIN, 2000, true, 0));
    CHECK_FALSE(trial.arm(8000, 3200, 7744, -1960, 9797, true, 0));
    CHECK(trial.arm(8000, 3200, 7744, -1960, 2000, true, 0));
    LONGS_EQUAL(800, trial.gap);
    trial.active = false;
    CHECK_FALSE(trial.arm(8000, 3200, 7744, -1960, 2000, true, 0));
}

TEST(Driver1Y, SearchRequiresClearedMatchedControlsAndFiveSlowHitsBeforeFastMotion) {
    Driver1Y::Search s;
    s.eligible = true;
    s.claim(1, 0xfa, 1, 0, 0x901e);
    CHECK_FALSE(s.owned);
    s.eligible = true;
    s.claim(1, 0xfa, 1, 0, 0xa01e);
    CHECK(s.retired(0, 0, false, 0, false, false));
    CHECK(s.marker(1, 0xfa, 1, 0, 0xa01e));
    s.begin(1, 0xa01e);
    CHECK(s.allowed(2, 6, 3000, 1000, 1000));
    CHECK(s.allowed(3, 5, 3000, 1000, 1000));
    CHECK(s.allowed(7, 0x0e, 7744, 2840, 2000));
    CHECK_FALSE(s.allowed(7, 0x0e, 7744, uint32_t(-1960), 2000));
    CHECK(s.allowed(8, 0x0e, 8000, 3200, 2000));
    CHECK(s.allowed(9, 0x40, 1, 40000, 0));
    CHECK(s.allowed(10, 0x0e, 8000, 3920, 40000));
    CHECK(s.allowed(13, 0x0e, 8000, 3200, 40000));
    CHECK_FALSE(s.retired(12, 13, true, 13, true, false));
    CHECK(s.retired(13, 13, false, 0, false, false));
    CHECK_FALSE(s.marker(14, 0xfa, 1, 0, 0xb05e));
    CHECK_FALSE(s.marker(14, 0xfa, 1, 0, 0x9068));
    CHECK(s.marker(14, 0xfa, 1, 0, 0x905e));
    s.begin(14, 0x905e);
    CHECK(s.allowed(20, 0x0e, 7744, uint32_t(-1960), 2000));
    CHECK(s.allowed(21, 3, 1, 50, 2000));
    CHECK(s.retired(19, 21, true, 20, true, false));
    CHECK(s.retired(19, 21, true, 20, false, true));
    CHECK_FALSE(s.retired(20, 21, true, 20, true, false));
    CHECK_FALSE(s.marker(22, 0xfa, 1, 0, 0xc09e));
    s.slowHits = 5;
    CHECK_FALSE(s.marker(22, 0xfa, 1, 0, 0xb09e)); // No fast free-space control yet
    CHECK(s.marker(22, 0xfa, 1, 0, 0xc09e));
    s.begin(22, 0xc09e);
    CHECK(s.allowed(23, 3, 1, 2400, 1000));
    CHECK(s.allowed(s.measure(), 0x0e, 7744, 2840, 7589));
    s.freeStop = s.measure();
    CHECK(s.retired(s.freeStop-1, s.freeStop, true, s.freeStop, true, false));
    CHECK_FALSE(s.retired(s.freeStop-1, s.freeStop, true, s.freeStop, false, false));
    CHECK_FALSE(s.marker(s.last()+1, 0xfa, 1, 0, 0xb0de));
    s.canceled = true;
    CHECK_FALSE(s.allowed(23, 3, 1, 2400, 1000));
}

TEST(Driver1Y, ActualPlannerCrossingTimePromptLateAndHardLimitAtBothSpeeds) {
    using namespace CoordinatedXyExecutor;
    for (const uint32_t rate : {2000u, 7589u}) {
        for (const int32_t after : {-21, -20, -1, 0, 20, 21, 30, 90, 128}) {
            CoordinatedXyPlanner::PlanRequest req{};
            req.deltaX = -256; req.deltaY = -5160;
            req.xLimits = req.yLimits = {rate, 140000};
            req.timer = {90000000, UINT32_MAX, 2000};
            req.requestedMasterRateHz = rate;
            CoordinatedXyPlanner::CoordinatedXyPlan plan{};
            CHECK(CoordinatedXyPlanner::prepare(req, plan) == CoordinatedXyPlanner::PlanStatus::Ready);
            Cursor cursor{};
            TickResult tick{};
            CHECK(arm(plan, cursor) == ArmStatus::Ready);
            CHECK(start(cursor) == ControlDisposition::Deferred);
            Driver1Y::Measurement m;
            uint32_t cycles = 0xffff0000; // Exercise timer wrap.
            const uint32_t crossing = 3181; // Raw edge from the witnessed calibration pull
            while (cursor.yActiveEdges <= crossing + 836) {
                const uint32_t y = cursor.yActiveEdges;
                const bool confirmed = m.raw && m.us(m.rawTick, cycles) >= 15000;
                const char *why = m.tick(y, cycles, rate, false, y >= crossing, confirmed, false, true);
                if (y == uint32_t(3889 + after)) {
                    if (after == 128) STRCMP_EQUAL("no DIAG at edge cap", why);
                    else CHECK(why == nullptr);
                    m.stop(cycles);
                    CHECK_EQUAL(after >= -20 && after <= 64, m.promptHit(y, rate));
                    if (after == -20) {
                        auto invalid = m;
                        invalid.confirmed = 0;
                        CHECK_FALSE(invalid.promptHit(y, rate));
                        invalid = m;
                        invalid.stopTick = invalid.rawTick;
                        CHECK_FALSE(invalid.promptHit(y, rate));
                    }
                    CHECK(Driver1Y::trippedXyTick(plan, cursor, tick) == TickStatus::Faulted);
                    LONGS_EQUAL(y, cursor.yActiveEdges - cursor.yCleanupEdges);
                    break;
                }
                CHECK(why == nullptr);
                cycles += 2u * (cursor.cachedEvent.arr + 1);
                onTimerUpdate(plan, cursor, tick);
                m.emitted(cursor.yActiveEdges, cycles);
            }
            CHECK(cursor.state == State::Faulted && tick.stopTimer);
            CHECK(m.actualHz >= rate*99/100 && m.actualHz <= rate*101/100);
            LONGS_EQUAL(crossing, m.raw);
            CHECK(m.confirmed > m.raw);
            CHECK_EQUAL(after >= 0, m.reachedContact);
        }
    }
}

TEST(Driver1Y, MissingSpeedWrongSwitchAndUnconfirmedOrDelayedCrossingAbort) {
    Driver1Y::Measurement m;
    CHECK(m.tick(3050, 0, 2000, true, false, false, false, false));
    CHECK(m.tick(1200, 0, 2000, true, true, false, false, true));
    CHECK(m.tick(1200, 0, 2000, false, false, false, true, true));
    m.actualHz = 2000;
    CHECK(m.tick(3000, 0, 2000, false, true, false, false, true));
    CHECK(m.tick(3296, 0, 2000, false, false, false, false, true));
    CHECK(!m.tick(3200, 0, 2000, false, true, false, false, true));
    CHECK(m.tick(3205, 90000, 2000, false, true, true, false, true));
    CHECK(!m.tick(3230, 2700000, 2000, false, true, true, false, true));
    CHECK(m.tick(3900, 90000000, 2000, false, true, false, false, true));
}

TEST(Driver1Y, FrameRecipeRequiresBothHomesBothCapsAndTheKnownStartInOrder) {
    for (uint32_t omitted = 0; omitted <= 6; ++omitted) {
        Driver1Y::FrameStop frame;
        if (omitted != 1) frame.observe(1, 5, 3000, 1000, 1000);
        if (omitted != 2) frame.observe(2, 6, 3000, 1000, 1000);
        if (omitted != 3) frame.observe(3, 0x40, 0, 2000, 0);
        if (omitted != 4) frame.observe(4, 0x40, 1, 2000, 0);
        if (omitted != 5) frame.observe(5, 0x0e, 8000, 3200, 2000);
        if (omitted != 6) frame.observe(6, 0x0e, 7744, uint32_t(-1960), 2000);
        CHECK_EQUAL(omitted == 0, frame.nextSetup == 7);
    }
}

TEST(Driver1Y, FrameGuardRejectsMissingOrEarlySwitchUnrelatedLimitAndExpiredTimer) {
    Driver1Y::FrameStop trial;
    const uint32_t start = UINT32_MAX - 10;
    CHECK(trial.arm(8000, 3200, 7744, -1960, 2000, true, start));
    STRCMP_EQUAL("unexpected Y crossing", trial.beforeEdge(3000, true, false, start));
    STRCMP_EQUAL("missing Y crossing", trial.beforeEdge(3296, false, false, start));
    STRCMP_EQUAL("unexpected X limit", trial.beforeEdge(3200, true, true, start));
    STRCMP_EQUAL("frame pull timeout", trial.beforeEdge(1, false, false, start + 4000u));
}

TEST(Driver1Y, RealCoordinatedPlanStopsAtContactOrAtLocalPostCrossingBound) {
    using namespace CoordinatedXyExecutor;
    for (uint32_t gap : {800u, 1600u, 1800u}) {
        // At 1000 the driver supplies no DIAG. The local guard must stop the timer.
        for (uint32_t afterContact : {0u, 999u, 1000u}) {
            const int32_t target = -int32_t(gap + 1160);
            CoordinatedXyPlanner::PlanRequest req{};
            req.deltaX = -256; req.deltaY = target - 3200;
            req.xLimits = req.yLimits = {2000, 140000};
            req.timer = {90000000, UINT32_MAX, 2000};
            CoordinatedXyPlanner::CoordinatedXyPlan plan{};
            CHECK(CoordinatedXyPlanner::prepare(req, plan) == CoordinatedXyPlanner::PlanStatus::Ready);
            Driver1Y::FrameStop trial;
            CHECK(trial.arm(8000, 3200, 7744, target, plan.masterRateHz, true, 0));
            Cursor cursor{};
            CHECK(arm(plan, cursor) == ArmStatus::Ready);
            CHECK(start(cursor) == ControlDisposition::Deferred);
            TickResult tick{};
            const uint32_t crossing = 3296; // latest admissible edge
            uint64_t ticks = 0;
            while (cursor.yActiveEdges < plan.yEdges) {
                const uint32_t y = cursor.yActiveEdges;
                const char *failure = trial.beforeEdge(y, y == crossing, false, uint32_t(ticks / 90000));
                if (failure || (afterContact < 1000 && y == crossing + gap + afterContact)) {
                    if (afterContact == 1000) STRCMP_EQUAL("no DIAG at edge cap", failure);
                    else CHECK(failure == nullptr);
                    LONGS_EQUAL(crossing + gap + afterContact, y);
                    CHECK(Driver1Y::trippedXyTick(plan, cursor, tick) == TickStatus::Faulted);
                    LONGS_EQUAL(y, cursor.yActiveEdges - cursor.yCleanupEdges);
                    break;
                }
                ticks += uint64_t(cursor.cachedEvent.arr) + 1;
                onTimerUpdate(plan, cursor, tick);
            }
            LONGS_EQUAL(crossing, trial.crossed);
            CHECK(cursor.xActiveEdges > 0 && cursor.xActiveEdges < 256);
            CHECK(cursor.state == State::Faulted && tick.stopTimer);
        }
    }
}

TEST(Driver1Y, XSearchRequiresPairedConfigurationAndXMajorRecipe) {
    Carrier r, l;
    l.registers[6] |= 4;
    DualX::Identity counts;
    CHECK(!DualX::configurePair(r, l, counts, 0, 0, false));
    CHECK_EQUAL(0, r.registers[0x14]);
    CHECK_EQUAL(0, l.registers[0x14]);
    CHECK(!DualX::configurePair(r, l, counts, 24, 24));
    CHECK_EQUAL(1000, r.registers[0x14]);
    CHECK_EQUAL(1000, l.registers[0x14]);
    CHECK_EQUAL(24, r.registers[0x40]);
    CHECK_EQUAL(24, l.registers[0x40]);
    Driver1Y::Search search;
    search.owned = search.xAxis = true;
    search.begin(1, search.freeBase + 24);
    CHECK(search.allowed(2, 5, 3000, 1000, 1000));
    CHECK(!search.allowed(2, 6, 3000, 1000, 1000));
    CHECK(search.allowed(7, 0x0e, 1840, 7744, 2000));
    search.begin(14, search.contactBase + 64 + 24);
    CHECK(search.allowed(search.measure(), 0x0e, uint32_t(-2960), 7744, 2000));
    CHECK(!search.allowed(search.measure(), 0x0e, 7744, uint32_t(-2960), 2000));
    CHECK(search.allowed(search.measure()+1, 2, 1, 50, 2000));
}

TEST(Driver1Y, XFreeTripRequiresFreshSlowerScreenAtALowerSensitivity) {
    Driver1Y::Search s;
    s.xAxis = s.eligible = true;
    s.claim(1, 0xfa, 1, 0, s.freeBase + 30);
    CHECK_FALSE(s.owned);
    s.eligible = true;
    s.claim(1, 0xfa, 1, 0, s.freeBase + 24);
    CHECK(s.owned);
    CHECK(s.marker(1, 0xfa, 1, 0, s.freeBase + 24));
    CHECK_FALSE(s.marker(1, 0xfa, 1, 0, s.contactBase + 24));
    s.begin(1, s.freeBase + 24);
    s.freeStop = s.measure() + 3;
    const unsigned next = s.freeStop + 1;
    CHECK(s.retired(s.freeStop-1, s.freeStop, true, s.freeStop, true, false));
    CHECK_FALSE(s.retired(s.freeStop-1, s.freeStop, true, s.freeStop, false, false));
    for (unsigned setting = 0; setting <= 63; ++setting) {
        CHECK_EQUAL(setting >= 1 && setting < 24, s.marker(next, 0xfa, 1, 0, s.freeBase + 64 + setting));
    }
    CHECK_FALSE(s.marker(next, 0xfa, 1, 0, s.contactBase + 64 + 20));
    CHECK_FALSE(s.marker(next, 0xfa, 1, 0, s.fastOffset + s.freeBase + 64 + 20));
    s.begin(next, s.freeBase + 64 + 20);
    CHECK(s.allowed(next+1, 5, 3000, 1000, 1000));
    CHECK(s.allowed(next+2, 6, 3000, 1000, 1000));
    CHECK(s.marker(s.last()+1, 0xfa, 1, 0, s.contactBase + 128 + 20));
    s.begin(s.last()+1, s.contactBase + 128 + 20);
    for (unsigned setting = 0; setting <= 63; ++setting) {
        CHECK_EQUAL(setting >= 1 && setting <= 48, s.marker(s.last()+1, 0xfa, 1, 0, s.freeBase + 192 + setting));
    }
    CHECK_FALSE(s.marker(s.last()+1, 0xfa, 1, 0, s.contactBase + 192 + 22));
}

TEST(Driver1Y, XProtectionUsesIndependentGeometryAndStopsAtTheEdgeBudget) {
    using W = DualX::ContactWindow;
    for (auto rate : {2000u, 7589u}) {
        Driver1Y::Measurement m;
        m.reference = W::first; m.cutoff = W::cutoff(rate == 7589);
        m.raw = 3200; m.confirmed = 3230; m.actualHz = rate;
        for (unsigned offset = W::first; offset <= m.cutoff; ++offset) {
            const uint32_t now = uint32_t(uint64_t(offset)*180000000/rate);
            const auto x = m.raw + offset;
            const char *fault = m.tick(x, now, rate, false, true, true, false, true);
            if (offset == m.cutoff) STRCMP_EQUAL("no DIAG at edge cap", fault);
            else CHECK(fault == nullptr);
            m.emitted(x, now);
            auto stopped = m;
            stopped.stop(now);
            CHECK_EQUAL(offset >= W::last && offset <= W::protectionEnd, W::protectedStop(stopped, x));
        }
        CHECK_EQUAL(rate == 2000 ? 2000 : 2500, m.cutoff);
        CHECK_EQUAL(320, W::protectionEnd - m.reference);
        CHECK_FALSE(W::protectedStop(m, m.raw + m.cutoff + 1));
    }
}

TEST(Driver1Y, XControlAndContactUseTheSameExecutorSpeedThroughTheFrameWindow) {
    using namespace CoordinatedXyExecutor;
    using W = DualX::ContactWindow;
    for (uint32_t rate : {2000u, 7589u}) {
        uint32_t measured[2]{};
        for (unsigned mode = 0; mode < 2; ++mode) {
            const bool free = mode == 0;
            Driver1Y::Search search;
            search.xAxis = true;
            search.begin(1, (free ? search.freeBase : search.contactBase) + 24 +
                            (rate == search.hopRate ? search.fastOffset : 0));
            const int32_t startX = free ? 8000 : 3200, stopX = free ? 1840 : -2960;
            CHECK(search.allowed(search.measure()-1, 0x0e, startX, 8000, 2000));
            CHECK(search.allowed(search.measure(), 0x0e, uint32_t(stopX), 7744, rate));
            if (!free) {
                Driver1Y::FrameStop frame;
                CHECK(frame.arm(8000, startX, 7744, stopX, rate, true, 0, rate));
                CHECK(search.releaseDistance() > W::cutoff(search.fast) + frame.switchTolerance);
            }
            CoordinatedXyPlanner::PlanRequest req{};
            req.deltaX = stopX-startX; req.deltaY = 7744-8000;
            req.xLimits = req.yLimits = {rate, 140000};
            req.timer = {90000000, UINT32_MAX, 2000};
            req.requestedMasterRateHz = rate;
            CoordinatedXyPlanner::CoordinatedXyPlan plan{};
            CHECK(CoordinatedXyPlanner::prepare(req, plan) == CoordinatedXyPlanner::PlanStatus::Ready);
            Cursor cursor{};
            TickResult tick{};
            CHECK(arm(plan, cursor) == ArmStatus::Ready);
            CHECK(start(cursor) == ControlDisposition::Deferred);
            Driver1Y::Measurement m;
            m.reference = W::first; m.cutoff = W::cutoff(rate == 7589);
            uint32_t clock = 0xfff00000, firstContactTick = 0;
            constexpr unsigned crossing = 3296; // latest admitted switch crossing
            while (cursor.xActiveEdges <= crossing + m.cutoff) {
                const unsigned x = cursor.xActiveEdges;
                const bool raw = !free && x >= crossing;
                const bool confirmed = raw && m.raw && m.us(m.rawTick, clock) >= 15000;
                const char *fault = m.tick(x, clock, rate, free, raw, confirmed, false, true);
                if (x >= crossing + W::first) {
                    // Check the instantaneous planner rate even at the final observed edge.
                    const uint32_t edgeHz = 90000000u / (cursor.cachedEvent.arr + 1u);
                    CHECK(edgeHz >= rate*99/100 && edgeHz <= rate*101/100);
                }
                if (x == crossing + m.cutoff) {
                    if (free) CHECK(fault == nullptr);
                    else {
                        STRCMP_EQUAL("no DIAG at edge cap", fault);
                        CHECK(Driver1Y::trippedXyTick(plan, cursor, tick) == TickStatus::Faulted);
                        LONGS_EQUAL(x, cursor.xActiveEdges - cursor.xCleanupEdges);
                    }
                    measured[mode] = (m.cutoff - W::first) * 1000000u / m.us(firstContactTick, clock);
                    break;
                }
                CHECK(fault == nullptr);
                clock += 2u * (cursor.cachedEvent.arr + 1);
                onTimerUpdate(plan, cursor, tick);
                m.emitted(cursor.xActiveEdges, clock);
                if (cursor.xActiveEdges == crossing + W::first) firstContactTick = clock;
            }
            CHECK(measured[mode] >= rate*99/100 && measured[mode] <= rate*101/100);
        }
        LONGS_EQUAL(measured[0], measured[1]);
    }
}
