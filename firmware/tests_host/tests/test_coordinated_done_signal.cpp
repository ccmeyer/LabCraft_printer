#include "CppUTest/TestHarness.h"
#include "CoordinatedDoneSignal.h"
#include "CoordinatedXyExecutor.h"
#include "OrchestratorCompletionPolicy.h"

namespace {
constexpr EventBits_t xy = (1u << 1) | (1u << 2);
constexpr EventBits_t unrelated = 1u << 3;
}

// A full daemon queue rejects the post and never calls its deferred callback.
// An accepted post becomes visible only when the daemon is explicitly run.
struct FakeEventGroup {
  EventBits_t visible = unrelated;
  EventBits_t queued = 0;
  bool queueFull = false;
  unsigned isrPosts = 0;
  unsigned taskPosts = 0;
  CoordinatedDoneSignal* interruptDuringWait = nullptr;
};

BaseType_t xEventGroupSetBitsFromISR(EventGroupHandle_t e, EventBits_t bits, BaseType_t*) {
  ++e->isrPosts;
  if (e->queueFull) return pdFAIL;
  e->queued |= bits;
  return pdPASS;
}

EventBits_t xEventGroupSetBits(EventGroupHandle_t e, EventBits_t bits) {
  ++e->taskPosts;
  return e->visible |= bits;
}

EventBits_t xEventGroupClearBits(EventGroupHandle_t e, EventBits_t bits) {
  const EventBits_t before = e->visible;
  e->visible &= ~bits;
  return before;
}

EventBits_t xEventGroupWaitBits(EventGroupHandle_t e, EventBits_t bits, BaseType_t clear,
                               BaseType_t waitAll, TickType_t ticks) {
  CHECK_EQUAL(pdTRUE, waitAll);
  if (ticks && e->interruptDuringWait) {
    BaseType_t woken = pdFALSE;
    e->interruptDuringWait->postFromIsr(e, bits, &woken);
    e->interruptDuringWait = nullptr;
  }
  const EventBits_t before = e->visible;
  if (clear && (before & bits) == bits) e->visible &= ~bits;
  return before;
}

TEST_GROUP(CoordinatedDoneSignalTests) {
  CoordinatedDoneSignal signal;
  FakeEventGroup events;
  BaseType_t woken = pdFALSE;
  void terminal() { signal.postFromIsr(&events, xy, &woken); }
  bool wait(BaseType_t clear = pdTRUE, TickType_t ticks = 50) {
    return (signal.wait(&events, xy, clear, ticks) & xy) == xy;
  }

  OrchestratorCompletionPolicy::AbsXyDisposition runMoveWithFullQueue(bool tripLimit) {
    using namespace CoordinatedXyExecutor;
    using namespace CoordinatedXyPlanner;
    PlanRequest request{};
    request.deltaX = 8;
    request.deltaY = 4;
    request.requestedMasterRateHz = 40000;
    request.xLimits = request.yLimits = {40000, 140000};
    request.timer = {90000000, UINT32_MAX, 2000};
    CoordinatedXyPlan plan{};
    CHECK_TRUE(prepare(request, plan) == PlanStatus::Ready);
    CoordinatedXyExecutor::Cursor cursor{};
    CHECK_TRUE(arm(plan, cursor) == ArmStatus::Ready);
    signal.clearForStart(&events, xy);
    CHECK_TRUE(start(cursor) == ControlDisposition::Deferred);
    events.queueFull = true;
    for (unsigned i = 0; i < 20 && !isTerminal(cursor); ++i) {
      CHECK_FALSE(wait(pdFALSE, 0));
      TickResult tick{};
      onTimerUpdate(plan, cursor, tick);
      if (tick.signalDone) {
        CHECK_TRUE(tick.stopTimer && !cursor.xStepHigh && !cursor.yStepHigh);
        terminal();
      } else if (tripLimit && i == 0) {
        CHECK_TRUE(requestLimitAbort(cursor, LimitAxis::X) == ControlDisposition::Deferred);
      }
    }
    CHECK_TRUE(isTerminal(cursor));
    CHECK_EQUAL(1u, events.isrPosts);
    const bool delivered = wait();
    CHECK_TRUE(delivered);
    CHECK_FALSE(wait());
    return OrchestratorCompletionPolicy::evaluateAbsXyCompletion({
        true, delivered, false, cursor.terminalReason == TerminalReason::Completed,
        cursor.state == State::LimitAborted || cursor.state == State::Faulted,
        cursor.xActiveEdges == plan.xEdges && cursor.yActiveEdges == plan.yEdges, true});
  }
};

TEST(CoordinatedDoneSignalTests, FullQueueStillDeliversBothBitsExactlyOnce) {
  events.queueFull = true;
  terminal();
  CHECK_EQUAL(0u, events.queued);
  CHECK_TRUE(wait());
  CHECK_FALSE(wait());
  CHECK_EQUAL(1u, events.isrPosts);
  CHECK_EQUAL(1u, events.taskPosts);
  CHECK_EQUAL(unrelated, events.visible);
}

TEST(CoordinatedDoneSignalTests, RejectionDuringLastWaitSliceIsObservedInThatSlice) {
  events.queueFull = true;
  events.interruptDuringWait = &signal;
  CHECK_TRUE(wait());
  CHECK_FALSE(wait());
}

TEST(CoordinatedDoneSignalTests, DiagnosticPollPreservesBitsUntilConsumed) {
  events.queueFull = true;
  terminal();
  CHECK_TRUE(wait(pdFALSE, 0));
  CHECK_TRUE(wait(pdFALSE, 0));
  CHECK_TRUE(wait());
  CHECK_FALSE(wait());
  CHECK_EQUAL(1u, events.taskPosts);
}

TEST(CoordinatedDoneSignalTests, AcceptedButDelayedDaemonPostIsNeverSynthesized) {
  terminal();
  CHECK_EQUAL(xy, events.queued);
  CHECK_FALSE(wait());
  events.visible |= events.queued;
  events.queued = 0;
  CHECK_TRUE(wait());
  CHECK_FALSE(wait());
  CHECK_EQUAL(0u, events.taskPosts);
}

TEST(CoordinatedDoneSignalTests, AbandonedRejectedPostCannotCompleteTheNextMove) {
  events.queueFull = true;
  terminal();
  signal.clearForStart(&events, xy);
  CHECK_FALSE(wait());
  CHECK_EQUAL(unrelated, events.visible);
  terminal();
  CHECK_TRUE(wait());
  CHECK_FALSE(wait());
}

TEST(CoordinatedDoneSignalTests, CompletedExecutorMoveCanRetireAfterQueueRejection) {
  CHECK_TRUE(runMoveWithFullQueue(false) == OrchestratorCompletionPolicy::AbsXyDisposition::Completed);
}

TEST(CoordinatedDoneSignalTests, LimitAbortWakesTheWaiterButRemainsAMotionFailure) {
  CHECK_TRUE(runMoveWithFullQueue(true) == OrchestratorCompletionPolicy::AbsXyDisposition::MotionFailure);
}
