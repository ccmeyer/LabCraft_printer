#include "CppUTest/TestHarness.h"
#include "CoordinatedDoneSignal.h"
#include "MotionBounds2002.h"
#include "MotionUnitScale.h"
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

  OrchestratorCompletionPolicy::AbsXyDisposition runMove(bool tripLimit, bool full = true, bool inject = false,
                                                    int32_t dx = 8, int32_t dy = 4) {
    using namespace CoordinatedXyExecutor;
    using namespace CoordinatedXyPlanner;
    PlanRequest request{};
    request.deltaX = dx;
    request.deltaY = dy;
    request.requestedMasterRateHz = 40000;
    request.xLimits = request.yLimits = {40000, 140000};
    request.timer = {90000000, UINT32_MAX, 2000};
    CoordinatedXyPlan plan{};
    CHECK_TRUE(prepare(request, plan) == PlanStatus::Ready);
    CoordinatedXyExecutor::Cursor cursor{};
    CHECK_TRUE(arm(plan, cursor) == ArmStatus::Ready);
    signal.clearForStart(&events, xy);
    CHECK_TRUE(start(cursor) == ControlDisposition::Deferred);
    const auto priorPosts = events.isrPosts;
    events.queueFull = full;
    for (unsigned i = 0; i < plan.masterEdges + 4 && !isTerminal(cursor); ++i) {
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
    CHECK_EQUAL(priorPosts + (inject ? 0u : 1u), events.isrPosts);
    if (!full && !inject) {
      CHECK_EQUAL(xy, events.queued);
      events.visible |= events.queued;
      events.queued = 0;
    } else {
      CHECK_EQUAL(0u, events.queued);
    }
    const bool delivered = wait();
    CHECK_TRUE(delivered);
    CHECK_FALSE(wait());
    return OrchestratorCompletionPolicy::evaluateAbsXyCompletion({
        true, delivered, false, cursor.terminalReason == TerminalReason::Completed,
        cursor.state == State::LimitAborted || cursor.state == State::Faulted,
        cursor.xActiveEdges == plan.xEdges && cursor.yActiveEdges == plan.yEdges, true});
  }
};

TEST(CoordinatedDoneSignalTests, HeadFree2002NormalInjectedAndNextNormalReachTerminalOnce) {
  int32_t pos = MotionBounds2002::home;
  LONGS_EQUAL(250, pos);
  const int32_t targets[] = {400, 250, 350};
  unsigned index = 0;
  for (auto leg : MotionBounds2002::headFreeLegs) {
    const auto movement = MotionUnitScale::quantizeDisplacement(pos, leg.xyTarget - pos);
    CHECK_TRUE(movement.valid && movement.target == leg.xyTarget);
    const auto edges = static_cast<int32_t>(MotionUnitScale::toCoordinatedActiveEdges(movement.logicalMagnitude));
    const int32_t delta = movement.positive ? edges : -edges;
    const bool inject = leg.rejectPost;
    CHECK_TRUE(index < 3u);
    LONGS_EQUAL(targets[index], movement.target);
    CHECK_EQUAL(index == 1u, inject);
    CHECK_EQUAL(!inject, movement.positive);
    ++index;
    signal.beginObservation(inject);
    CHECK_TRUE(runMove(false, false, inject, delta, delta) == OrchestratorCompletionPolicy::AbsXyDisposition::Completed);
    pos = movement.target;
    const auto observed = signal.endObservation();
    CHECK_EQUAL(!inject, observed.normal);
    CHECK_EQUAL(inject, observed.injected);
    CHECK_EQUAL(inject, observed.recovered);
  }
  CHECK_EQUAL(2u, events.isrPosts);
  CHECK_EQUAL(1u, events.taskPosts);
}

TEST(CoordinatedDoneSignalTests, AbortingBeforeTheTerminalEdgeDisarmsInjection) {
  signal.beginObservation(true);
  signal.endObservation();
  CHECK_TRUE(runMove(false, false) == OrchestratorCompletionPolicy::AbsXyDisposition::Completed);
  CHECK_EQUAL(0u, events.taskPosts);
}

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
  CHECK_TRUE(runMove(false) == OrchestratorCompletionPolicy::AbsXyDisposition::Completed);
}

TEST(CoordinatedDoneSignalTests, LimitAbortWakesTheWaiterButRemainsAMotionFailure) {
  CHECK_TRUE(runMove(true) == OrchestratorCompletionPolicy::AbsXyDisposition::MotionFailure);
}
