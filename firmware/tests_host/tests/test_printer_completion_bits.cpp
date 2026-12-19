#include "CppUTest/TestHarness.h"
#include "PrinterCompletionBits.h"
#include "DispenseReceipt.h"

namespace {

bool isSingleBit(uint32_t value) {
    return value != 0u && (value & (value - 1u)) == 0u;
}

} // namespace

TEST_GROUP(PrinterCompletionBitsTests)
{
};

TEST(PrinterCompletionBitsTests, HostAndFlashCompletionBitsAreDistinctSingleBits) {
    CHECK_TRUE(isSingleBit(PRINTER_COMPLETION_HOST_DONE_BIT));
    CHECK_TRUE(isSingleBit(PRINTER_COMPLETION_FLASH_DONE_BIT));
    CHECK_FALSE(PRINTER_COMPLETION_HOST_DONE_BIT == PRINTER_COMPLETION_FLASH_DONE_BIT);
}

TEST(PrinterCompletionBitsTests, HostCompletionBitPreservesLegacyPrintingDoneSlot) {
    UNSIGNED_LONGS_EQUAL(1u << 6, PRINTER_COMPLETION_HOST_DONE_BIT);
}

TEST(PrinterCompletionBitsTests, FlashCompletionBitUsesDedicatedHighOrderSlot) {
    UNSIGNED_LONGS_EQUAL(1u << 16, PRINTER_COMPLETION_FLASH_DONE_BIT);
}

TEST(PrinterCompletionBitsTests, RecoverableNoAckResultsAreClassified) {
    CHECK_FALSE(printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult::Idle));
    CHECK_FALSE(printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult::Completed));
    CHECK_TRUE(printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult::Cancelled));
    CHECK_TRUE(printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult::GateTimeout));
    CHECK_TRUE(printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult::FlashScheduleFailed));
    CHECK_TRUE(printerDispenseResultIsRecoverableNoAck(PrinterDispenseResult::TimerFailed));
}

TEST(PrinterCompletionBitsTests, OnlyCompletedDispenseCanClaimDeferredRefresh) {
    CHECK_FALSE(printerDispenseResultCanClaimDeferredRefresh(PrinterDispenseResult::Idle));
    CHECK_TRUE(printerDispenseResultCanClaimDeferredRefresh(PrinterDispenseResult::Completed));
    CHECK_FALSE(printerDispenseResultCanClaimDeferredRefresh(PrinterDispenseResult::Cancelled));
    CHECK_FALSE(printerDispenseResultCanClaimDeferredRefresh(PrinterDispenseResult::GateTimeout));
    CHECK_FALSE(printerDispenseResultCanClaimDeferredRefresh(PrinterDispenseResult::FlashScheduleFailed));
    CHECK_FALSE(printerDispenseResultCanClaimDeferredRefresh(PrinterDispenseResult::TimerFailed));
}

namespace {
DispenseReceipt pairs(unsigned completed) {
    auto result = DispenseReceipt::begin(0x12345678, 42, 10);
    for (unsigned i = 0; i < completed; ++i) {
        result.started(true);
        result.verified(true);
        result.started(false);
        result.verified(false);
    }
    return result;
}
}

TEST(PrinterCompletionBitsTests, StatusReceiptMatchesHostGoldenAndRequiresFullPairs) {
    auto r = pairs(6);
    CHECK_FALSE(r.matches(r.session, 42));
    r.finish(DispenseReceipt::Complete);
    CHECK_TRUE(r.matches(r.session, 42));
    CHECK_FALSE(r.matches(1, 42));
    CHECK_FALSE(r.matches(r.session, 43));
    const uint8_t expected[] = {0x78,0x56,0x34,0x12,42,0,0,0,10,0,6,0,6,0,6,0,6,0,0x10,2};
    MEMCMP_EQUAL(expected, &r, sizeof(expected));
    r = pairs(10);
    r.finish(DispenseReceipt::Complete);
    CHECK_TRUE(r.full() && r.reason == DispenseReceipt::Complete);
    CHECK_TRUE(r.canRetire(r.session, 42, 10));
    CHECK_FALSE(r.canRetire(r.session, 42, 9));
    CHECK_FALSE(r.canRetire(r.session, 43, 10));
    CHECK_FALSE(r.canRetire(1, 42, 10));
    r.finish(DispenseReceipt::Cancelled);
    CHECK_FALSE(r.canRetire(r.session, 42, 10));
}

TEST(PrinterCompletionBitsTests, CancellationBeforeDispatchAndResumeAtBoundary) {
    auto r = pairs(0);
    r.finish(DispenseReceipt::Cancelled);
    CHECK_TRUE(r.matches(r.session, 42) && !r.printStarts && !r.refuelStarts);
    CHECK_FALSE(r.canRetire(r.session, 42, 10));
    r = pairs(6);
    CHECK_FALSE(r.canRetire(r.session, 42, 10));
    for (unsigned i = 6; i < 10; ++i) {
        r.started(true);
        r.verified(true);
        r.started(false);
        r.verified(false);
    }
    r.finish(DispenseReceipt::Complete);
    CHECK_TRUE(r.canRetire(r.session, 42, 10));
}

TEST(PrinterCompletionBitsTests, BetweenValvesAndUnverifiedTimersAreDistinct) {
    auto r = pairs(5);
    r.started(true);
    r.verified(true);
    r.finish(DispenseReceipt::Regulator);
    CHECK_TRUE(r.phase == DispenseReceipt::Between && r.printDone == 6 && r.refuelDone == 5);
    r.started(false);
    r.finish(DispenseReceipt::Timer);
    CHECK_TRUE(r.phase == DispenseReceipt::Refueling && r.refuelStarts == 6 && r.refuelDone == 5);
    r = pairs(6);
    r.started(true);
    r.finish(DispenseReceipt::Timer);
    CHECK_TRUE(r.phase == DispenseReceipt::Printing && r.printStarts == 7 && r.printDone == 6);
    r = pairs(0);
    r.finish(DispenseReceipt::Timer);
    CHECK_TRUE(r.phase == DispenseReceipt::Boundary && !r.printStarts && !r.full());
}

TEST(PrinterCompletionBitsTests, DoneCannotOverrideFaultOrCreditCancelledWork) {
    CHECK_FALSE(printerCommandSucceeded(false, PrinterDispenseResult::Completed, false));
    CHECK_FALSE(printerCommandSucceeded(true, PrinterDispenseResult::Completed, true));
    CHECK_TRUE(printerCommandSucceeded(true, PrinterDispenseResult::Completed, false));
    CHECK_FALSE(printerCommandSucceeded(true, PrinterDispenseResult::Idle, false));
    CHECK_FALSE(printerCommandSucceeded(true, PrinterDispenseResult::TimerFailed, false));
    CHECK_FALSE(printerCommandSucceeded(true, PrinterDispenseResult::Cancelled, false));
    CHECK_FALSE(printerCommandSucceeded(true, PrinterDispenseResult::GateTimeout, false));
    CHECK_FALSE(printerCommandSucceeded(true, PrinterDispenseResult::FlashScheduleFailed, false));
}
