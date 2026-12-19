#include "CppUTest/TestHarness.h"
#include "PressureTargetPolicy.h"
#include "PressureRegulatorMath.h"

TEST_GROUP(PressureTargetPolicyHelpers)
{
};

TEST(PressureTargetPolicyHelpers, InactiveRegulatorDoesNotWaitAfterTargetChange) {
    CHECK_FALSE(PressureTargetPolicy::shouldWaitForReadyAfterTargetChange(false));
}

TEST(PressureTargetPolicyHelpers, ActiveRegulatorWaitsAfterTargetChange) {
    CHECK_TRUE(PressureTargetPolicy::shouldWaitForReadyAfterTargetChange(true));
}

TEST(PressureTargetPolicyHelpers, FactoryZeroIsNotAnExplicitZeroOrAPeerRequest) {
    PressureTargetPolicy::Startup print, refuel;
    CHECK(print.waiting);
    CHECK(refuel.publish(1638, 2075));
    CHECK_FALSE(refuel.waiting);
    CHECK(print.waiting);
    // Even if unchanged numerically, the first zero needs new samples.
    CHECK(print.publish(1638, 1638));
    CHECK_FALSE(print.waiting);
    CHECK_FALSE(print.publish(1638, 1638));
    CHECK(print.publish(1638, 2512));
    CHECK_FALSE(print.publish(2512, 2512));
}

TEST(PressureTargetPolicyHelpers, PrintAmbientOffsetWouldReverseOnlyWithOldStartupTarget) {
    using namespace PressureRegulatorMath;
    // Apply the actual 5 ms ramp to the LC-001 passive range, without
    // modeling motor response or assuming the switch position.
    for (int32_t measured = 1644; measured <= 1646; ++measured) {
        const int32_t seed = targetRawToFixed(measured, 8);
        const int32_t oldTick = advanceRampedTarget(seed, 1638, 1748, 5, 8);
        const int32_t newTick = advanceRampedTarget(seed, 2512, 1748, 5, 8);
        CHECK(measured - targetFixedToRaw(oldTick, 8) > 3);
        CHECK(measured - targetFixedToRaw(newTick, 8) < -3);
    }
}

namespace {
struct TraceRegulator {
    uint16_t target = 1638, firstTick = 0;
    bool active = false, cleared = false, reject = false, clamp = false;
    uint32_t getTarget() const { return target; }
    bool isActive() const { return active; }
    void setTargetSafe(uint16_t value) { target = clamp ? 2000 : value; }
    void start(bool clear) {
        // Model the control task preempting the caller inside start().
        firstTick = target;
        cleared = clear;
        active = !reject;
    }
};
}

TEST(PressureTargetPolicyHelpers, EachTraceLoopSeesItsOwnTargetOnTheFirstTick) {
    TraceRegulator print, refuel;
    const auto allow = [] { return true; };
    CHECK(PressureTargetPolicy::startTrace(refuel, 2075, true, true, allow));
    LONGS_EQUAL(2075, refuel.firstTick);
    CHECK_FALSE(refuel.cleared);
    CHECK_FALSE(PressureTargetPolicy::startTrace(print, 2512, false, true, allow));
    LONGS_EQUAL(1638, print.target);
    LONGS_EQUAL(0, print.firstTick);
    CHECK(PressureTargetPolicy::startTrace(print, 2512, true, true, allow));
    LONGS_EQUAL(2512, print.firstTick);
    CHECK_FALSE(print.cleared);
}

TEST(PressureTargetPolicyHelpers, StopBetweenTargetAndStartCannotEnableTheDrive) {
    TraceRegulator reg;
    unsigned checks = 0;
    CHECK_FALSE(PressureTargetPolicy::startTrace(reg, 2512, true, true,
                                                 [&] { return ++checks == 1; }));
    LONGS_EQUAL(2512, reg.target);
    LONGS_EQUAL(0, reg.firstTick);
    CHECK_FALSE(reg.active);
}

TEST(PressureTargetPolicyHelpers, TraceRejectsBusyClampedAndFailedStarts) {
    TraceRegulator reg;
    const auto allow = [] { return true; };
    reg.active = true;
    CHECK_FALSE(PressureTargetPolicy::startTrace(reg, 2512, true, true, allow));
    LONGS_EQUAL(1638, reg.target);
    reg.active = false;
    reg.clamp = true;
    CHECK_FALSE(PressureTargetPolicy::startTrace(reg, 2512, true, true, allow));
    LONGS_EQUAL(0, reg.firstTick);
    reg.clamp = false;
    reg.reject = true;
    CHECK_FALSE(PressureTargetPolicy::startTrace(reg, 2512, true, true, allow));
    LONGS_EQUAL(2512, reg.firstTick);
}
