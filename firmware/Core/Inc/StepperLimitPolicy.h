#ifndef INC_STEPPERLIMITPOLICY_H_
#define INC_STEPPERLIMITPOLICY_H_

#include <stdint.h>

namespace StepperLimitPolicy {

enum class DirectStartDecision : uint8_t {
  Proceed = 0u,
  EscapeAssertedLimit = 1u,
  RejectAssertedTowardLimit = 2u,
  RejectUntilReleased = 3u,
};

enum class HomeMoveStartKind : uint8_t {
  Started = 0u,
  Immediate = 1u,
  LimitBlocked = 2u,
  OtherFailure = 3u,
};

enum class HomeMoveStartAction : uint8_t {
  WaitForMotion = 0u,
  CompleteNoOp = 1u,
  ReleaseAndRetry = 2u,
  Fail = 3u,
};

enum class PullMode : uint32_t {
  None = 0u,
  Up = 1u,
  Down = 2u,
  Auto = 0xFFFFFFFFu
};

constexpr uint32_t nextMoveGeneration(uint32_t currentGeneration)
{
  return (currentGeneration == 0xFFFFFFFFu) ? 1u : (currentGeneration + 1u);
}

constexpr uint32_t normalizeBackoffSteps(uint32_t backoffSteps)
{
  return (backoffSteps == 0u) ? 1u : backoffSteps;
}

constexpr uint32_t finalHomeBackoffSteps(uint32_t backoffSteps)
{
  const uint32_t scaled = normalizeBackoffSteps(backoffSteps) / 4u;
  return (scaled == 0u) ? 1u : scaled;
}

constexpr PullMode resolvePullMode(PullMode requested, bool activeHigh)
{
  if (requested != PullMode::Auto) {
    return requested;
  }
  return activeHigh ? PullMode::Down : PullMode::Up;
}

constexpr bool homeLimitDetected(bool limitSeenLatched, bool limitCurrentlyAsserted)
{
  return limitSeenLatched || limitCurrentlyAsserted;
}

constexpr uint32_t releaseSearchGuardSteps(uint32_t backoffSteps)
{
  const uint32_t chunk = normalizeBackoffSteps(backoffSteps);
  const uint64_t scaled = static_cast<uint64_t>(chunk) * 16u;
  return (scaled < 1024u) ? 1024u
                          : ((scaled > 100000u) ? 100000u : static_cast<uint32_t>(scaled));
}

// Shared by the target and the host replay. The I/O callbacks own the switch
// debounce, move acceptance, terminal checks and cancellation cleanup.
template <typename Canceled, typename Start, typename Wait, typename Confirm>
bool runReleaseSearch(uint32_t chunkSteps, uint32_t releaseGuardSteps,
                      bool shouldMove, Canceled canceled, Start start,
                      Wait wait, Confirm confirm)
{
  const uint32_t chunk = normalizeBackoffSteps(chunkSteps);
  const uint32_t guard = releaseGuardSteps == 0u ? chunk : releaseGuardSteps;
  uint32_t moved = 0u;
  while (shouldMove && moved < guard) {
    const uint32_t remaining = guard - moved;
    const uint32_t steps = chunk < remaining ? chunk : remaining;
    if (canceled() || !start(steps) || !wait(steps)) {
      return false;
    }
    moved += steps;
    shouldMove = !confirm(moved, false);
  }
  // Recheck even after a successful sample, or after the last permitted
  // chunk. A late release can qualify here without requesting more travel.
  return !canceled() && confirm(moved, true);
}

constexpr bool fineHomeLimitDetected(bool releasedBeforeFine,
                                     bool limitSeenLatched,
                                     bool limitCurrentlyAsserted)
{
  return releasedBeforeFine ? limitSeenLatched
                            : homeLimitDetected(limitSeenLatched, limitCurrentlyAsserted);
}

constexpr bool shouldApplyDebounceCallback(uint32_t armedGeneration,
                                           uint32_t currentGeneration)
{
  return (armedGeneration != 0u) && (armedGeneration == currentGeneration);
}

constexpr DirectStartDecision classifyDirectStart(bool limitAsserted,
                                                   bool direction,
                                                   bool homeTowardLimitDirection,
                                                   bool releaseConfirmed)
{
  const bool movingTowardLimit = direction == homeTowardLimitDirection;
  if (limitAsserted) {
    return movingTowardLimit
        ? DirectStartDecision::RejectAssertedTowardLimit
        : DirectStartDecision::EscapeAssertedLimit;
  }
  if (movingTowardLimit && !releaseConfirmed) {
    return DirectStartDecision::RejectUntilReleased;
  }
  return DirectStartDecision::Proceed;
}

constexpr HomeMoveStartAction classifyHomeMoveStart(
    HomeMoveStartKind kind,
    bool requestedMotion,
    bool movingTowardLimit,
    bool retryAlreadyUsed)
{
  if (kind == HomeMoveStartKind::Started) {
    return HomeMoveStartAction::WaitForMotion;
  }
  if (kind == HomeMoveStartKind::Immediate) {
    return requestedMotion ? HomeMoveStartAction::Fail
                           : HomeMoveStartAction::CompleteNoOp;
  }
  if (kind == HomeMoveStartKind::LimitBlocked &&
      movingTowardLimit &&
      !retryAlreadyUsed) {
    return HomeMoveStartAction::ReleaseAndRetry;
  }
  return HomeMoveStartAction::Fail;
}

}  // namespace StepperLimitPolicy

#endif /* INC_STEPPERLIMITPOLICY_H_ */
