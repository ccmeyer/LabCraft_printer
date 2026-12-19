#include "CppUTest/TestHarness.h"
#include "StepperLimitPolicy.h"
#include "MotionUnitScale.h"

TEST_GROUP(StepperLimitPolicyHelpers)
{
};

TEST(StepperLimitPolicyHelpers, ResolvePullModeUsesExplicitSettingWhenProvided)
{
    LONGS_EQUAL(static_cast<long>(StepperLimitPolicy::PullMode::None),
                static_cast<long>(StepperLimitPolicy::resolvePullMode(
                    StepperLimitPolicy::PullMode::None, true)));
    LONGS_EQUAL(static_cast<long>(StepperLimitPolicy::PullMode::Up),
                static_cast<long>(StepperLimitPolicy::resolvePullMode(
                    StepperLimitPolicy::PullMode::Up, false)));
}

TEST(StepperLimitPolicyHelpers, ResolvePullModeFallsBackToPolarityDefaultsForAuto)
{
    LONGS_EQUAL(static_cast<long>(StepperLimitPolicy::PullMode::Down),
                static_cast<long>(StepperLimitPolicy::resolvePullMode(
                    StepperLimitPolicy::PullMode::Auto, true)));
    LONGS_EQUAL(static_cast<long>(StepperLimitPolicy::PullMode::Up),
                static_cast<long>(StepperLimitPolicy::resolvePullMode(
                    StepperLimitPolicy::PullMode::Auto, false)));
}

TEST(StepperLimitPolicyHelpers, HomeLimitDetectedAcceptsLatchedOrCurrentAssertion)
{
    CHECK_TRUE(StepperLimitPolicy::homeLimitDetected(true, false));
    CHECK_TRUE(StepperLimitPolicy::homeLimitDetected(false, true));
    CHECK_FALSE(StepperLimitPolicy::homeLimitDetected(false, false));
}

TEST(StepperLimitPolicyHelpers, ReleaseSearchGuardScalesFromBackoffSteps)
{
    LONGS_EQUAL(1024L, static_cast<long>(StepperLimitPolicy::releaseSearchGuardSteps(0u)));
    LONGS_EQUAL(1024L, static_cast<long>(StepperLimitPolicy::releaseSearchGuardSteps(32u)));
    LONGS_EQUAL(16000L, static_cast<long>(StepperLimitPolicy::releaseSearchGuardSteps(1000u)));
}

namespace {
// Replay the real release loop at the task boundary. Inputs are the results
// of the release check after each chunk, not raw pin transitions or travel.
struct ReleaseReplay {
    uint32_t chunk = 400u;
    uint32_t guard = StepperLimitPolicy::releaseSearchGuardSteps(chunk);
    uint32_t stableAt = 0u; // zero means never
    uint32_t rejectStart = 0u;
    uint32_t timeoutWait = 0u;
    uint32_t cancelAfter = UINT32_MAX;
    bool finalOnly = false;
    bool reassertAtFinal = false;

    uint32_t starts = 0u;
    uint32_t waits = 0u;
    uint32_t requested = 0u;
    uint32_t completed = 0u;
    uint32_t samples = 0u;
    uint32_t finalChecks = 0u;
    uint32_t lastRequest = 0u;

    bool run(bool shouldMove = true) {
        return StepperLimitPolicy::runReleaseSearch(
            chunk, guard, shouldMove,
            [&]() { return completed >= cancelAfter; },
            [&](uint32_t steps) {
                ++starts;
                requested += steps;
                lastRequest = steps;
                const auto kind = starts == rejectStart
                    ? StepperLimitPolicy::HomeMoveStartKind::LimitBlocked
                    : StepperLimitPolicy::HomeMoveStartKind::Started;
                return StepperLimitPolicy::classifyHomeMoveStart(kind, true, false, false)
                    == StepperLimitPolicy::HomeMoveStartAction::WaitForMotion;
            },
            [&](uint32_t steps) {
                ++waits;
                if (waits == timeoutWait) return false;
                completed += steps;
                return true;
            },
            [&](uint32_t moved, bool finalCheck) {
                LONGS_EQUAL(completed, moved);
                if (finalCheck) ++finalChecks;
                else ++samples;
                if (finalCheck && reassertAtFinal) return false;
                if (finalOnly) return finalCheck;
                return stableAt != 0u && moved >= stableAt;
            });
    }
};
}

TEST(StepperLimitPolicyHelpers, RefuelPreFineStillAssertedExhaustsExactlySixteenChunks)
{
    ReleaseReplay trace;
    CHECK_FALSE(trace.run());
    LONGS_EQUAL(16, trace.starts);
    LONGS_EQUAL(16, trace.waits);
    LONGS_EQUAL(16, trace.samples);
    LONGS_EQUAL(1, trace.finalChecks);
    LONGS_EQUAL(6400, trace.requested);
    LONGS_EQUAL(6400, trace.completed);
    // Expected pulse cycles for the configured direct move, not a sensor measurement.
    LONGS_EQUAL(3200, MotionUnitScale::toNativeStepCycles(
        trace.completed, MotionUnitScale::logicalUnitsPerNativeStep()));
}

TEST(StepperLimitPolicyHelpers, FirstSecondAndLastChunkCanQualifyWithFinalConfirmation)
{
    const uint32_t cases[] = {400u, 800u, 6400u};
    for (uint32_t release : cases) {
        ReleaseReplay trace;
        trace.stableAt = release;
        CHECK_TRUE(trace.run());
        LONGS_EQUAL(release, trace.completed);
        LONGS_EQUAL(release / 400u, trace.starts);
        LONGS_EQUAL(1, trace.finalChecks);
    }
}

TEST(StepperLimitPolicyHelpers, ReleaseDuringLastConfirmationNeedsNoExtraChunk)
{
    ReleaseReplay trace;
    trace.finalOnly = true;
    CHECK_TRUE(trace.run());
    LONGS_EQUAL(6400, trace.completed);
    LONGS_EQUAL(16, trace.starts);
    LONGS_EQUAL(1, trace.finalChecks);
}

TEST(StepperLimitPolicyHelpers, SwitchBouncesBackBeforeFinalCheckInhibitsFineApproach)
{
    ReleaseReplay trace;
    trace.stableAt = 800u;
    trace.reassertAtFinal = true;
    CHECK_FALSE(trace.run());
    LONGS_EQUAL(800, trace.completed);
    LONGS_EQUAL(2, trace.starts);
    LONGS_EQUAL(1, trace.finalChecks);
}

TEST(StepperLimitPolicyHelpers, RejectedBackoffDoesNotWaitRetryOrCreditTheRejectedChunk)
{
    ReleaseReplay trace;
    trace.rejectStart = 2u;
    CHECK_FALSE(trace.run());
    LONGS_EQUAL(2, trace.starts);
    LONGS_EQUAL(1, trace.waits);
    LONGS_EQUAL(400, trace.completed);
    LONGS_EQUAL(1, trace.samples);
    LONGS_EQUAL(0, trace.finalChecks);
}

TEST(StepperLimitPolicyHelpers, BackoffTimeoutStopsWithoutSamplingOrCreditingThatChunk)
{
    ReleaseReplay trace;
    trace.timeoutWait = 2u;
    CHECK_FALSE(trace.run());
    LONGS_EQUAL(2, trace.starts);
    LONGS_EQUAL(2, trace.waits);
    LONGS_EQUAL(400, trace.completed);
    LONGS_EQUAL(1, trace.samples);
    LONGS_EQUAL(0, trace.finalChecks);
}

TEST(StepperLimitPolicyHelpers, CancellationBeforeOrBetweenChunksAndBeforeFinalConfirmationWins)
{
    const uint32_t cases[] = {0u, 400u, 800u};
    for (uint32_t cancelAt : cases) {
        ReleaseReplay trace;
        trace.stableAt = 800u;
        trace.cancelAfter = cancelAt;
        CHECK_FALSE(trace.run());
        LONGS_EQUAL(cancelAt, trace.requested);
        LONGS_EQUAL(cancelAt, trace.completed);
        LONGS_EQUAL(0, trace.finalChecks);
    }
}

TEST(StepperLimitPolicyHelpers, SmallerTravelGuardTrimsLastChunkAndIdleReleaseStillChecksPin)
{
    ReleaseReplay limited;
    limited.guard = 950u;
    CHECK_FALSE(limited.run());
    LONGS_EQUAL(3, limited.starts);
    LONGS_EQUAL(150, limited.lastRequest);
    LONGS_EQUAL(950, limited.completed);

    ReleaseReplay idle;
    idle.finalOnly = true;
    CHECK_TRUE(idle.run(false));
    LONGS_EQUAL(0, idle.starts);
    LONGS_EQUAL(1, idle.finalChecks);
}

TEST(StepperLimitPolicyHelpers, FinalHomeBackoffPreservesConfiguredPhysicalScale)
{
    LONGS_EQUAL(100L, static_cast<long>(StepperLimitPolicy::finalHomeBackoffSteps(400u)));
    LONGS_EQUAL(50L, static_cast<long>(StepperLimitPolicy::finalHomeBackoffSteps(200u)));
    LONGS_EQUAL(1L, static_cast<long>(StepperLimitPolicy::finalHomeBackoffSteps(0u)));
    LONGS_EQUAL(1L, static_cast<long>(StepperLimitPolicy::finalHomeBackoffSteps(3u)));
}

TEST(StepperLimitPolicyHelpers, MoveGenerationWrapsWithoutUsingZero)
{
    LONGS_EQUAL(1L, static_cast<long>(StepperLimitPolicy::nextMoveGeneration(0u)));
    LONGS_EQUAL(2L, static_cast<long>(StepperLimitPolicy::nextMoveGeneration(1u)));
    LONGS_EQUAL(1L, static_cast<long>(StepperLimitPolicy::nextMoveGeneration(0xFFFFFFFFu)));
}

TEST(StepperLimitPolicyHelpers, FineHomeLimitDetectedRequiresFreshHitAfterRelease)
{
    CHECK_TRUE(StepperLimitPolicy::fineHomeLimitDetected(true, true, false));
    CHECK_FALSE(StepperLimitPolicy::fineHomeLimitDetected(true, false, true));
    CHECK_TRUE(StepperLimitPolicy::fineHomeLimitDetected(false, false, true));
}

TEST(StepperLimitPolicyHelpers, StaleDebounceCallbackDoesNotApplyToNewMove)
{
    CHECK_TRUE(StepperLimitPolicy::shouldApplyDebounceCallback(7u, 7u));
    CHECK_FALSE(StepperLimitPolicy::shouldApplyDebounceCallback(0u, 7u));
    CHECK_FALSE(StepperLimitPolicy::shouldApplyDebounceCallback(7u, 8u));
}

TEST(StepperLimitPolicyHelpers, DirectMoveMayEscapeAnAlreadyAssertedLimit)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::DirectStartDecision::EscapeAssertedLimit),
        static_cast<long>(StepperLimitPolicy::classifyDirectStart(
            true, true, false, false)));
}

TEST(StepperLimitPolicyHelpers, DirectMoveRejectsTowardAnAssertedLimit)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::DirectStartDecision::RejectAssertedTowardLimit),
        static_cast<long>(StepperLimitPolicy::classifyDirectStart(
            true, false, false, false)));
}

TEST(StepperLimitPolicyHelpers, DirectApproachRequiresConfirmedRelease)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::DirectStartDecision::RejectUntilReleased),
        static_cast<long>(StepperLimitPolicy::classifyDirectStart(
            false, false, false, false)));
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::DirectStartDecision::Proceed),
        static_cast<long>(StepperLimitPolicy::classifyDirectStart(
            false, false, false, true)));
}

TEST(StepperLimitPolicyHelpers, HomingStartedMoveWaitsForPhysicalCompletion)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::WaitForMotion),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::Started,
            true,
            true,
            false)));
}

TEST(StepperLimitPolicyHelpers, HomingImmediateIsAcceptedOnlyForZeroStepRequest)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::CompleteNoOp),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::Immediate,
            false,
            true,
            false)));
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::Fail),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::Immediate,
            true,
            true,
            false)));
}

TEST(StepperLimitPolicyHelpers, HomingTowardBlockedLimitGetsOneReleaseRetry)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::ReleaseAndRetry),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::LimitBlocked,
            true,
            true,
            false)));
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::Fail),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::LimitBlocked,
            true,
            true,
            true)));
}

TEST(StepperLimitPolicyHelpers, HomingDoesNotRetryAwayOrNonLimitStartFailures)
{
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::Fail),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::LimitBlocked,
            true,
            false,
            false)));
    LONGS_EQUAL(
        static_cast<long>(StepperLimitPolicy::HomeMoveStartAction::Fail),
        static_cast<long>(StepperLimitPolicy::classifyHomeMoveStart(
            StepperLimitPolicy::HomeMoveStartKind::OtherFailure,
            true,
            true,
            false)));
}
