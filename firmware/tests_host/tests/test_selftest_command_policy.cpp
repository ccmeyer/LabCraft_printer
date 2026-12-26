#include "CppUTest/TestHarness.h"
#include "SelfTestCommandPolicy.h"
#include "DiagnosticProfile.h"
#include "RegulatorMotionPolicy.h"

TEST_GROUP(SelfTestCommandPolicy)
{
};

TEST(SelfTestCommandPolicy, RetainedFaultRecognizesOnlyThePlainCollectorFrames) {
    using SelfTestCommandPolicy::identityFrame;
    uint8_t hello[] = {0xf3, 1, 0x10, 4, 42, 0, 0, 0};
    uint8_t start[] = {0xfa, 2, 0x10, 4, 1, 0, 0, 0,
                       1, 1, 0, 2, 1, 0, 0x20, 1, 0, 0x21, 4, 42, 0, 0, 0,
                       0x22, 4, 0x30, 0x75, 0, 0, 3, 2, 0x38, 8};
    CHECK_TRUE(identityFrame(hello, sizeof hello));
    CHECK_TRUE(identityFrame(start, 29));
    const auto decoded = CommCodec::decodeCommand(start, 29);
    CHECK_TRUE(decoded.hasSeq32 && decoded.hasRunId && decoded.hasTimeoutMs);
    UNSIGNED_LONGS_EQUAL(1, decoded.seq32);
    UNSIGNED_LONGS_EQUAL(42, decoded.runId);
    UNSIGNED_LONGS_EQUAL(30000, decoded.timeoutMs);
    for (unsigned i = 0; i < 4; ++i) {
        hello[i] ^= 1;
        CHECK_FALSE(identityFrame(hello, sizeof hello));
        hello[i] ^= 1;
    }
    for (unsigned n = 0; n <= sizeof start; ++n)
        if (n != 29) CHECK_FALSE(identityFrame(start, n)); // includes 2104 extension
    for (unsigned i = 0; i < 25; ++i) {
        if (i >= 19 && i < 23) continue; // run ID is bound to HELLO separately
        for (unsigned value = 1; value <= 255; ++value) {
            start[i] ^= value;
            if (identityFrame(start, 29)) FAIL("accepted mutated identity field");
            start[i] ^= value;
        }
    }
}

TEST(SelfTestCommandPolicy, RetainedPrintLimitSurvivesIdentityUntilMatchedClearAndVerifiedHome) {
    using namespace RegulatorMotion;
    Retained record{};
    record.save(Fault{7, 1, 0, 0xfa, 0, Phase::Regulation, Reason::UnexpectedLimit});
    Latch latch{};
    SelfTestCommandPolicy::RetainedSafe check;
    CHECK_TRUE(record.load(latch.fault));
    latch.state = Latch::State::Blocked;
    check.restored();
    latch.hello(0, 0);
    CHECK_FALSE(check.observe(true, false));
    CHECK_FALSE(check.observe(false, true));
    CHECK_TRUE(check.request(42, 42, true));
    DiagnosticsRequest request{};
    request.fullProfile = request.exportPressureTrace = request.runPressureDiagnostics = true;
    request.selectedDiagnosticId = 2104;
    request.customPressureTrace.enabled = true;
    CHECK_TRUE(check.take(42, true, request));
    UNSIGNED_LONGS_EQUAL(2, request.seq8);
    UNSIGNED_LONGS_EQUAL(42, request.runId);
    CHECK_FALSE(request.fullProfile || request.exportPressureTrace || request.runPressureDiagnostics ||
                request.selectedDiagnosticId || request.selectedPressureTraceTest ||
                request.customPressureTrace.enabled);
    check.close();
    CHECK_FALSE(check.request(42, 42, true));
    CHECK_TRUE(latch.blocked());
    CHECK_FALSE(latch.session || latch.clearSeq || latch.attempt || latch.currentSession);
    CHECK_FALSE(latch.beginRecovery(7, 0, 1, 2));
    latch.hello(123, 0);
    CHECK_TRUE(latch.fault.reason == Reason::UnexpectedLimit && !latch.currentSession);
    CHECK_FALSE(latch.beginRecovery(7, 123, 1, 2));
    latch.cleared(true, 55);
    CHECK_FALSE(latch.beginRecovery(7, 123, 54, 56));
    CHECK_TRUE(latch.beginRecovery(7, 123, 55, 56));
    CHECK_TRUE(latch.blocked());
    CHECK_TRUE(latch.finishRecovery(true, true));
}

TEST(SelfTestCommandPolicy, RetainedIdentityIsOneShotAndRevocable) {
    using SelfTestCommandPolicy::RetainedSafe;
    DiagnosticsRequest out{};
    RetainedSafe off;
    off.observe(true, false);
    CHECK_FALSE(off.request(1, 1, true));
    for (int i = 0; i < 10; ++i) {
        RetainedSafe check;
        check.restored();
        if (i != 0) check.observe(true, false);
        if (i == 1) check.observe(false, false); // control before START
        if (i <= 4) {
            CHECK_FALSE(check.request(1, i == 2 ? 0 : i == 3 ? 2 : 1, i != 4));
        } else {
            CHECK_TRUE(check.request(1, 1, true));
            if (i == 5) check.close();                // failed ACK enqueue
            if (i == 6) check.observe(true, false);   // new HELLO
            if (i == 7) check.observe(false, true);   // duplicate START
            if (i == 8) check.observe(false, false);  // CLEAR, PAUSE, BYE or ABORT
        }
        CHECK_FALSE(check.take(1, i != 9, out));      // also recheck idle at dispatch
    }
    RetainedSafe running;
    running.restored();
    running.observe(true, false);
    CHECK_TRUE(running.request(1, 1, true));
    CHECK_TRUE(running.take(1, true, out));
    CHECK_TRUE(running.observe(false, false));       // signal abort
    running.observe(true, false);
    CHECK_FALSE(running.request(1, 1, true));
}

TEST(SelfTestCommandPolicy, DefaultImageRecordsWithoutEnablingBenchCommands) {
#if !LC_PERFORMANCE_RECORDER
    FAIL("Production must include the passive session recorder");
#endif
    CHECK_FALSE(DiagnosticProfile::Developer);
    CHECK_FALSE(DiagnosticProfile::OpenAir);
    CHECK_FALSE(DiagnosticProfile::acceptsProduction(2149, false, false));
    CHECK_FALSE(DiagnosticProfile::acceptsProduction(2149, true, true));
    CHECK_TRUE(DiagnosticProfile::acceptsProduction(0, false, false));
}

TEST(SelfTestCommandPolicy, ProductionAcceptsPlainRecoveryAndAllFiveAppTraceRequests) {
    CHECK_TRUE(DiagnosticProfile::acceptsProduction(0, false, false));
    CHECK_FALSE(DiagnosticProfile::acceptsProduction(0, false, true));
    const uint16_t calibration[] = {2101, 2102, 2103, 2104, 2110};
    for (auto id : calibration) {
        CHECK_TRUE(DiagnosticProfile::acceptsProduction(id, true, true));
        CHECK_FALSE(DiagnosticProfile::acceptsProduction(id, true, false));
        CHECK_FALSE(DiagnosticProfile::acceptsProduction(id, false, true));
    }
}

TEST(SelfTestCommandPolicy, ProductionRejectsUnknownAndDevelopmentSelectorsBeforeFallback) {
    const uint16_t excluded[] = {1038,1039,1049,2002,2014,2029,2039,2078,2096,2097,2099,2109,
                                 2149,2301,2302,2303,2304,2498,2599,65535};
    for (auto id : excluded) {
        for (unsigned flags = 0; flags < 4; ++flags)
            CHECK_FALSE(DiagnosticProfile::acceptsProduction(id, flags & 1, flags & 2));
    }
    const uint16_t passive[] = {1054,2090,2210};
    for (auto id : passive) {
        CHECK_TRUE(DiagnosticProfile::acceptsProduction(id, false, false));
        CHECK_FALSE(DiagnosticProfile::acceptsProduction(id, true, false));
        CHECK_FALSE(DiagnosticProfile::acceptsProduction(id, false, true));
    }
    CHECK_TRUE(DiagnosticProfile::acceptsProduction(2019, false, false));
    CHECK_TRUE(DiagnosticProfile::acceptsProduction(2019, true, false));
    CHECK_FALSE(DiagnosticProfile::acceptsProduction(2019, true, true));
    const uint16_t service[] = {2009,2298,2299,2499,2500};
    for (auto id : service) {
        CHECK_TRUE(DiagnosticProfile::acceptsProduction(id, true, false));
        CHECK_FALSE(DiagnosticProfile::acceptsProduction(id, false, false));
    }
}

TEST(SelfTestCommandPolicy, PressureAddsOnlyTheAttendedProbeAndTraceTrain) {
    for (unsigned flags = 0; flags < 4; ++flags) {
        for (unsigned id = 0; id <= 65535; ++id) {
            const bool expected = id == 2149 ? (flags == 0 || flags == 3)
                : DiagnosticProfile::acceptsProduction(id, flags & 1, flags & 2);
            if (DiagnosticProfile::acceptsPressure(id, flags & 1, flags & 2) != expected)
                FAIL("Pressure allowed a different diagnostic or flag combination");
        }
    }
    CHECK_FALSE(DiagnosticProfile::acceptsProduction(2149, true, true));
}

TEST(SelfTestCommandPolicy, ResolveRunIdPrefersExplicitTag) {
    const uint32_t resolved = SelfTestCommandPolicy::resolveRunId(true, 0xCAFEBABEu, true, 0x12345678u, 0x00000009u);
    UNSIGNED_LONGS_EQUAL(0xCAFEBABEu, resolved);
}

TEST(SelfTestCommandPolicy, ResolveRunIdFallsBackToSeq32ForLegacySenders) {
    const uint32_t resolved = SelfTestCommandPolicy::resolveRunId(false, 0u, true, 0x12345678u, 0x00000009u);
    UNSIGNED_LONGS_EQUAL(0x12345678u, resolved);
}

TEST(SelfTestCommandPolicy, ResolveRunIdFallsBackToCurrentCommandWhenNoMetadataPresent) {
    const uint32_t resolved = SelfTestCommandPolicy::resolveRunId(false, 0u, false, 0u, 0x00000009u);
    UNSIGNED_LONGS_EQUAL(0x00000009u, resolved);
}

TEST(SelfTestCommandPolicy, ResolveTimeoutMsPreservesExplicitTimeout) {
    const uint32_t resolved = SelfTestCommandPolicy::resolveTimeoutMs(true, 30000u);
    UNSIGNED_LONGS_EQUAL(30000u, resolved);
}

TEST(SelfTestCommandPolicy, ResolveTimeoutMsDefaultsToZeroWhenMissing) {
    const uint32_t resolved = SelfTestCommandPolicy::resolveTimeoutMs(false, 30000u);
    UNSIGNED_LONGS_EQUAL(0u, resolved);
}
