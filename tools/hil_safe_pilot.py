"""Offline admission rules for the proposed SAFE pilot. This module has no hardware transport."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SafePilotGrant:
    machine_uuid: str
    lock_token: str
    allowed_artifacts: frozenset[str]
    expires_at: float
    recovery_reserve_s: float
    max_attempts: int

    def check_candidate(self, *, machine_uuid: str, held_lock: str, artifact_sha256: str,
                        outputs_verified_safe: bool, revoked: bool, attempts_started: int,
                        now: float, attempt_timeout_s: float) -> None:
        """Evaluate an existing grant using the supervisor's current observations and clock."""
        if not self.machine_uuid or machine_uuid != self.machine_uuid:
            raise ValueError("printer identity changed")
        if not self.lock_token or held_lock != self.lock_token:
            raise ValueError("exclusive control lost")
        if revoked is not False or outputs_verified_safe is not True:
            raise ValueError("authorization revoked or physical state unverified")
        if artifact_sha256 not in self.allowed_artifacts:
            raise ValueError("candidate outside grant")
        if not 0 <= attempts_started < self.max_attempts:
            raise ValueError("candidate attempt budget exhausted")
        if not (0 <= now and 0 < attempt_timeout_s and 0 < self.recovery_reserve_s
                and now + attempt_timeout_s + self.recovery_reserve_s <= self.expires_at < float("inf")):
            raise ValueError("insufficient time for candidate and reserved recovery")
