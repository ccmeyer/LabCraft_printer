#include "CppUTest/TestHarness.h"
#include "SelfTestCommandPolicy.h"
#include "DiagnosticProfile.h"

TEST_GROUP(SelfTestCommandPolicy)
{
};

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
