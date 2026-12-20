from __future__ import annotations

import json
import math
import os
import tempfile
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from ExecutionPlan import canonical_sha256
from DispenseResult import DispenseResult


SCHEMA_NAME = "labcraft.execution_resume"
SCHEMA_VERSION = 1
DISPENSE_SCHEMA_VERSION = 2
RECOVERY_SCHEMA_VERSION = 3
OBSERVATION_SCHEMA_VERSION = 4
INTENT_NAMESPACE = uuid.UUID("9cb85664-acde-4d4f-94bc-a06731340b11")
RESUME_STATES = {"clean", "printing", "paused", "uncertain"}
INTENT_STATES = {"pending", "completed"}


def utc_now_text() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _exact(payload: Mapping[str, Any], fields: set[str], path: str) -> None:
    missing = fields - set(payload)
    unknown = set(payload) - fields
    if missing:
        raise ValueError(f"{path}: missing field(s): {', '.join(sorted(missing))}")
    if unknown:
        raise ValueError(f"{path}: unknown field(s): {', '.join(sorted(unknown))}")


def _uuid(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{path}: must be a UUID string")
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise ValueError(f"{path}: must be a valid UUID") from exc
    if str(parsed) != value:
        raise ValueError(f"{path}: must use canonical UUID form")
    return value


def _text(value: Any, path: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{path}: must be a nonempty trimmed string")
    return value


def _timestamp(value: Any, path: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    value = _text(value, path)
    if not value.endswith("Z"):
        raise ValueError(f"{path}: must end in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{path}: invalid UTC timestamp") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"{path}: must use UTC")
    return value


def _count(value: Any, path: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or not float(value).is_integer()
        or int(value) < 0
    ):
        raise ValueError(f"{path}: must be a nonnegative integer")
    return int(value)


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def progress_fingerprint(progress_wells: Mapping[str, Any]) -> str:
    return canonical_sha256(progress_wells)


def deterministic_intent_id(
    session_id: str,
    *,
    plan_revision: int,
    well_id: str,
    reaction_id: str,
    stock_id: str,
    baseline_added: int,
    commanded_droplets: int,
) -> str:
    identity = {
        "plan_revision": plan_revision,
        "well_id": well_id,
        "reaction_id": reaction_id,
        "stock_id": stock_id,
        "baseline_added": baseline_added,
        "commanded_droplets": commanded_droplets,
    }
    return str(uuid.uuid5(INTENT_NAMESPACE, f"{session_id}:{canonical_sha256(identity)}"))


@dataclass(frozen=True)
class DispenseBinding:
    """Frozen at dispatch, before the transport can send this command."""
    session: int
    printer_head_id: str
    calibration_record_key: str | None
    effective_volume_nL: float
    result: DispenseResult | None = None
    # A pre-retirement observation, or the first contradictory pair. Neither
    # is a receipt eligible for credit, repair, discard or operator review.
    observations: tuple[DispenseResult, ...] = ()

    @property
    def conflicting(self):
        return len(self.observations) == 2

    def __post_init__(self):
        _text(self.printer_head_id, "dispense.printer_head_id")
        _text(self.calibration_record_key, "dispense.calibration_record_key", optional=True)
        if (type(self.session) is not int or not 0 < self.session <= 0xFFFFFFFF
                or type(self.effective_volume_nL) not in (int, float)
                or not math.isfinite(self.effective_volume_nL) or self.effective_volume_nL <= 0):
            raise ValueError("Invalid dispense session or droplet volume")
        if self.result is not None and (
            not isinstance(self.result, DispenseResult) or self.result.session != self.session
        ):
            raise ValueError("Wrong dispense session")
        if self.observations:
            if (self.result is not None or len(self.observations) > 2
                    or any(not isinstance(r, DispenseResult) or r.session != self.session
                           for r in self.observations)
                    or (self.conflicting and self.observations[0] == self.observations[1])):
                raise ValueError("Invalid unresolved dispense observations")

    def observation_summary(self):
        if not self.observations:
            return ""
        label = ("Conflicting dispense results" if self.conflicting else
                 "Dispense result awaiting command retirement")
        observed = " vs ".join(
            f"{r.print_completed} print and {r.refuel_completed} refuel completions of {r.requested} requested "
            f"({r.reason}, {r.phase})" for r in self.observations
        )
        return (f"{label} for command {self.observations[0].sequence}. "
                f"{observed}. No count can be approved. Hold the plate for investigation.")

    def to_dict(self):
        data = {k: v for k, v in vars(self).items() if k != "observations"}
        data["result"] = self.result.to_dict() if self.result else None
        if self.observations:
            data["observations"] = [r.to_dict() for r in self.observations]
        return data

    @classmethod
    def from_dict(cls, payload):
        if not isinstance(payload, Mapping):
            raise ValueError("Invalid dispense binding")
        fields = {"session", "printer_head_id", "calibration_record_key", "effective_volume_nL", "result"}
        values = dict(payload)
        try:
            if "observations" in values:
                fields.add("observations")
                rows = values["observations"]
                if not isinstance(rows, list) or len(rows) not in (1, 2):
                    raise ValueError("Invalid dispense observations")
                values["observations"] = tuple(DispenseResult(**row) for row in rows)
            _exact(payload, fields, "dispense")
            if values["result"] is not None:
                values["result"] = DispenseResult(**values["result"])
        except TypeError as exc:
            raise ValueError("Invalid dispense result") from exc
        return cls(**values)


@dataclass(frozen=True)
class ExecutionPrintIntent:
    intent_id: str
    well_id: str
    reaction_id: str
    stock_id: str
    baseline_added: int
    commanded_droplets: int
    status: str
    command_seq32: int | None
    queued_at_utc: str
    completed_at_utc: str | None
    dispense: DispenseBinding | None = None

    @property
    def can_credit(self):
        return self.dispense is None or bool(self.dispense.result and self.dispense.result.success)

    def __post_init__(self) -> None:
        _uuid(self.intent_id, "intent.intent_id")
        for name in ("well_id", "reaction_id", "stock_id"):
            _text(getattr(self, name), f"intent.{name}")
        object.__setattr__(self, "baseline_added", _count(self.baseline_added, "intent.baseline_added"))
        commanded = _count(self.commanded_droplets, "intent.commanded_droplets")
        if commanded < 1:
            raise ValueError("intent.commanded_droplets: must be positive")
        object.__setattr__(self, "commanded_droplets", commanded)
        if self.status not in INTENT_STATES:
            raise ValueError("intent.status: unsupported state")
        if self.command_seq32 is not None:
            object.__setattr__(self, "command_seq32", _count(self.command_seq32, "intent.command_seq32"))
        if self.dispense is not None:
            result = self.dispense.result
            if (not self.command_seq32 or self.command_seq32 > 0xFFFFFFFF or commanded > 65535
                    or (result and (result.sequence != self.command_seq32 or result.requested != commanded))
                    or any(r.sequence != self.command_seq32 for r in self.dispense.observations)
                    # A second observation can itself contradict the requested count.
                    or (self.dispense.observations and self.dispense.observations[0].requested != commanded)
                    or (self.status == "completed" and not self.can_credit)):
                raise ValueError("Dispense evidence does not match the intent")
        _timestamp(self.queued_at_utc, "intent.queued_at_utc")
        _timestamp(self.completed_at_utc, "intent.completed_at_utc", optional=True)
        if self.status == "pending" and self.completed_at_utc is not None:
            raise ValueError("Pending intents cannot have a completion timestamp.")
        if self.status == "completed" and self.completed_at_utc is None:
            raise ValueError("Completed intents require a completion timestamp.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "well_id": self.well_id,
            "reaction_id": self.reaction_id,
            "stock_id": self.stock_id,
            "baseline_added": self.baseline_added,
            "commanded_droplets": self.commanded_droplets,
            "status": self.status,
            "command_seq32": self.command_seq32,
            "queued_at_utc": self.queued_at_utc,
            "completed_at_utc": self.completed_at_utc,
            **({"dispense": self.dispense.to_dict()} if self.dispense else {}),
        }

    @classmethod
    def from_dict(cls, payload: Any, *, allow_dispense=False) -> "ExecutionPrintIntent":
        if not isinstance(payload, Mapping):
            raise ValueError("intent must be an object")
        fields = {
            "intent_id", "well_id", "reaction_id", "stock_id", "baseline_added",
            "commanded_droplets", "status", "command_seq32", "queued_at_utc",
            "completed_at_utc",
        }
        if allow_dispense and "dispense" in payload:
            fields.add("dispense")
            payload = dict(payload, dispense=DispenseBinding.from_dict(payload["dispense"]))
        _exact(payload, fields, "intent")
        return cls(**dict(payload))


@dataclass(frozen=True)
class ReviewedDispense:
    """Keep the original intent and receipt, including an unsuccessful outcome."""
    plan_revision: int
    reviewed_at_utc: str
    intent: ExecutionPrintIntent

    def __post_init__(self):
        _timestamp(self.reviewed_at_utc, "reviewed_at_utc")
        result = self.intent.dispense and self.intent.dispense.result
        if (not _count(self.plan_revision, "review.plan_revision")
                or self.intent.status != "pending" or not result or result.phase != "boundary"):
            raise ValueError("Review requires a terminal paired dispense boundary")

    @property
    def added(self):
        return self.intent.baseline_added + self.intent.dispense.result.print_completed

    def to_dict(self):
        return {"plan_revision": self.plan_revision, "reviewed_at_utc": self.reviewed_at_utc,
                "intent": self.intent.to_dict()}

    @classmethod
    def from_dict(cls, item):
        if not isinstance(item, Mapping) or type(item.get("plan_revision")) is not int:
            raise ValueError("Invalid review revision")
        _exact(item, {"plan_revision", "reviewed_at_utc", "intent"}, "review")
        return cls(item["plan_revision"], item["reviewed_at_utc"],
                   ExecutionPrintIntent.from_dict(item["intent"], allow_dispense=True))


@dataclass(frozen=True)
class ExecutionResumeDocument:
    plan_id: str
    plan_revision: int
    session_id: str
    state: str
    active_stock_id: str | None
    printer_head_id: str | None
    progress_sha256: str
    intents: tuple[ExecutionPrintIntent, ...]
    created_at_utc: str
    updated_at_utc: str
    last_dispense: ExecutionPrintIntent | None = None
    reviews: tuple[ReviewedDispense, ...] = ()

    def __post_init__(self) -> None:
        _uuid(self.plan_id, "resume.plan_id")
        _uuid(self.session_id, "resume.session_id")
        revision = _count(self.plan_revision, "resume.plan_revision")
        if revision < 1:
            raise ValueError("resume.plan_revision must be positive")
        if self.state not in RESUME_STATES:
            raise ValueError("resume.state: unsupported state")
        _text(self.active_stock_id, "resume.active_stock_id", optional=True)
        _text(self.printer_head_id, "resume.printer_head_id", optional=True)
        if not isinstance(self.progress_sha256, str) or len(self.progress_sha256) != 64:
            raise ValueError("resume.progress_sha256: must be a SHA-256 digest")
        if any(ch not in "0123456789abcdef" for ch in self.progress_sha256):
            raise ValueError("resume.progress_sha256: must be lowercase hexadecimal")
        intents = tuple(self.intents)
        if any(not isinstance(intent, ExecutionPrintIntent) for intent in intents):
            raise ValueError("resume.intents must contain intent objects")
        reviewed = tuple(entry.intent for entry in self.reviews)
        ids = [intent.intent_id for intent in (*intents, *reviewed)]
        if len(ids) != len(set(ids)):
            raise ValueError("resume.intents contains duplicate intent IDs")
        if self.last_dispense is not None and (
            self.last_dispense.status != "completed" or not self.last_dispense.dispense
            or self.last_dispense.intent_id in ids
        ):
            raise ValueError("Invalid last completed dispense")
        keys = [(i.dispense.session, i.command_seq32) for i in (*intents, *reviewed, self.last_dispense)
                if i and i.dispense]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate dispense identity")
        object.__setattr__(self, "intents", intents)
        _timestamp(self.created_at_utc, "resume.created_at_utc")
        _timestamp(self.updated_at_utc, "resume.updated_at_utc")
        created = datetime.fromisoformat(self.created_at_utc[:-1] + "+00:00")
        updated = datetime.fromisoformat(self.updated_at_utc[:-1] + "+00:00")
        if updated < created:
            raise ValueError("resume.updated_at_utc precedes creation")
        if self.state in {"clean", "paused"} and any(
            intent.status == "pending" for intent in intents
        ):
            raise ValueError("Clean or paused checkpoints cannot contain pending intents.")

    def to_dict(self) -> dict[str, Any]:
        version = SCHEMA_VERSION
        if any(i.dispense and i.dispense.observations for i in self.intents):
            version = OBSERVATION_SCHEMA_VERSION
        elif self.reviews:
            version = RECOVERY_SCHEMA_VERSION
        elif self.last_dispense or any(i.dispense for i in self.intents):
            version = DISPENSE_SCHEMA_VERSION
        return {
            "schema_name": SCHEMA_NAME,
            "schema_version": version,
            **({"reviews": [entry.to_dict() for entry in self.reviews]} if self.reviews else {}),
            **({"last_dispense": self.last_dispense.to_dict()} if self.last_dispense else {}),
            "plan_id": self.plan_id,
            "plan_revision": self.plan_revision,
            "session_id": self.session_id,
            "state": self.state,
            "active_stock_id": self.active_stock_id,
            "printer_head_id": self.printer_head_id,
            "progress_sha256": self.progress_sha256,
            "intents": [intent.to_dict() for intent in self.intents],
            "created_at_utc": self.created_at_utc,
            "updated_at_utc": self.updated_at_utc,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "ExecutionResumeDocument":
        if not isinstance(payload, Mapping):
            raise ValueError("execution_resume.json must contain an object")
        fields = {
            "schema_name", "schema_version", "plan_id", "plan_revision", "session_id",
            "state", "active_stock_id", "printer_head_id", "progress_sha256", "intents",
            "created_at_utc", "updated_at_utc",
        }
        version = payload.get("schema_version")
        if (payload.get("schema_name") != SCHEMA_NAME or type(version) is not int
                or version not in (SCHEMA_VERSION, DISPENSE_SCHEMA_VERSION,
                                   RECOVERY_SCHEMA_VERSION, OBSERVATION_SCHEMA_VERSION)):
            raise ValueError("Unsupported execution-resume schema name or version.")
        v4 = version == OBSERVATION_SCHEMA_VERSION
        has_reviews = version == RECOVERY_SCHEMA_VERSION or (v4 and "reviews" in payload)
        allow_dispense = version >= DISPENSE_SCHEMA_VERSION
        if has_reviews:
            fields.add("reviews")
        if allow_dispense and "last_dispense" in payload:
            fields.add("last_dispense")
        _exact(payload, fields, "execution_resume")
        if not isinstance(payload["intents"], list):
            raise ValueError("execution_resume.intents must be an array")
        values = dict(payload)
        values.pop("schema_name")
        values.pop("schema_version")
        values["intents"] = tuple(ExecutionPrintIntent.from_dict(item, allow_dispense=allow_dispense)
                                  for item in payload["intents"])
        if v4 != any(i.dispense and i.dispense.observations for i in values["intents"]):
            raise ValueError("Dispense observations require execution-resume version 4")
        if "last_dispense" in values:
            values["last_dispense"] = ExecutionPrintIntent.from_dict(values["last_dispense"], allow_dispense=True)
        if has_reviews:
            if not isinstance(values["reviews"], list) or not values["reviews"]:
                raise ValueError("Missing reviewed receipts in version 3")
            values["reviews"] = tuple(ReviewedDispense.from_dict(item) for item in values["reviews"])
        elif allow_dispense and not (values.get("last_dispense") or any(i.dispense for i in values["intents"])):
            raise ValueError("Missing dispense binding in version 2")
        return cls(**values)


def new_resume_document(
    *,
    plan_id: str,
    plan_revision: int,
    progress_wells: Mapping[str, Any],
    session_id: str | None = None,
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    timestamp = timestamp_utc or utc_now_text()
    return ExecutionResumeDocument(
        plan_id=plan_id,
        plan_revision=plan_revision,
        session_id=session_id or str(uuid.uuid4()),
        state="clean",
        active_stock_id=None,
        printer_head_id=None,
        progress_sha256=progress_fingerprint(progress_wells),
        intents=(),
        created_at_utc=timestamp,
        updated_at_utc=timestamp,
    )


def _require_intent_progress_proof(
    intent: ExecutionPrintIntent,
    progress_wells: Mapping[str, Any],
) -> None:
    try:
        added = _count(
            progress_wells[intent.well_id]["reagents"][intent.stock_id].get(
                "added_droplets", 0
            ),
            "progress.added_droplets",
        )
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError(
            "Progress does not contain the execution print intent."
        ) from exc
    if not intent.can_credit:
        raise ValueError("Cannot credit a missing or interrupted dispense")
    if added < intent.baseline_added + intent.commanded_droplets:
        raise ValueError(
            "Progress does not prove the execution print intent completed."
        )


def compact_completed_intents(
    document: ExecutionResumeDocument,
    *,
    progress_wells: Mapping[str, Any],
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    """Discard validated legacy completion history from a recovery checkpoint."""
    completed = tuple(
        intent for intent in document.intents if intent.status == "completed"
    )
    if not completed:
        return document
    for intent in completed:
        _require_intent_progress_proof(intent, progress_wells)

    pending = tuple(
        intent for intent in document.intents if intent.status == "pending"
    )
    state = document.state
    active_stock_id = document.active_stock_id
    printer_head_id = document.printer_head_id
    if pending and state not in {"printing", "uncertain"}:
        state = "printing"
    elif not pending and state == "printing":
        state = "clean"
        active_stock_id = None
        printer_head_id = None

    return replace(
        document,
        state=state,
        active_stock_id=active_stock_id,
        printer_head_id=printer_head_id,
        progress_sha256=progress_fingerprint(progress_wells),
        intents=pending,
        updated_at_utc=timestamp_utc or utc_now_text(),
    )


def add_pending_intent(
    document: ExecutionResumeDocument,
    *,
    well_id: str,
    reaction_id: str,
    stock_id: str,
    baseline_added: int,
    commanded_droplets: int,
    printer_head_id: str,
    timestamp_utc: str | None = None,
) -> tuple[ExecutionResumeDocument, ExecutionPrintIntent]:
    timestamp = timestamp_utc or utc_now_text()
    intent_id = deterministic_intent_id(
        # A reviewed zero-start command can leave the same count outstanding.
        f"{document.session_id}/{len(document.reviews)}" if document.reviews else document.session_id,
        plan_revision=document.plan_revision,
        well_id=well_id,
        reaction_id=reaction_id,
        stock_id=stock_id,
        baseline_added=baseline_added,
        commanded_droplets=commanded_droplets,
    )
    existing = next((item for item in document.intents if item.intent_id == intent_id), None)
    if existing is not None:
        return document, existing
    intent = ExecutionPrintIntent(
        intent_id=intent_id,
        well_id=well_id,
        reaction_id=reaction_id,
        stock_id=stock_id,
        baseline_added=baseline_added,
        commanded_droplets=commanded_droplets,
        status="pending",
        command_seq32=None,
        queued_at_utc=timestamp,
        completed_at_utc=None,
    )
    return replace(
        document,
        state="printing",
        active_stock_id=stock_id,
        printer_head_id=printer_head_id,
        intents=(*document.intents, intent),
        updated_at_utc=timestamp,
    ), intent


def attach_command_sequence(
    document: ExecutionResumeDocument,
    intent_id: str,
    command_seq32: int,
    *,
    dispense: DispenseBinding | None = None,
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    found = False
    intents = []
    for intent in document.intents:
        if intent.intent_id == intent_id:
            found = True
            if intent.dispense or (dispense and intent.command_seq32 is not None):
                raise ValueError("Cannot rebind a queued dispense")
            intents.append(replace(intent, command_seq32=_count(command_seq32, "command_seq32"),
                                   dispense=dispense))
        else:
            intents.append(intent)
    if not found:
        raise ValueError("Unknown execution print intent.")
    return replace(
        document,
        intents=tuple(intents),
        updated_at_utc=timestamp_utc or utc_now_text(),
    )


def record_dispense_result(document: ExecutionResumeDocument, intent_id: str,
                           result: DispenseResult, *, provisional=False) -> ExecutionResumeDocument:
    for intent in (*document.intents, document.last_dispense, *(e.intent for e in document.reviews)):
        if not intent or intent.intent_id != intent_id or not intent.dispense:
            continue
        binding = intent.dispense
        if (not isinstance(result, DispenseResult) or result.session != binding.session
                or result.sequence != intent.command_seq32):
            raise ValueError("Dispense evidence does not match the intent")
        if binding.conflicting:
            raise ValueError("Conflicting terminal dispense results remain unresolved")
        if binding.result == result or (provisional and binding.observations == (result,)):
            return document
        if intent is document.last_dispense:
            # A later well may already have been sent. Preserve its intent and
            # the historical progress bytes, but quarantine the previous credit.
            disputed = replace(intent, status="pending", completed_at_utc=None,
                               dispense=replace(binding, result=None, observations=(binding.result, result)))
            return replace(document, state="printing", last_dispense=None,
                           intents=(disputed, *document.intents), updated_at_utc=utc_now_text())
        if intent not in document.intents:
            raise ValueError("Conflicting result for an already closed dispense")
        first = binding.result or next(iter(binding.observations), None)
        if first and first != result:
            binding = replace(binding, result=None, observations=(first, result))
        elif provisional:
            binding = replace(binding, observations=(result,))
        else:
            binding = replace(binding, result=result, observations=())
        updated = replace(intent, dispense=binding)
        return replace(document, intents=tuple(updated if i is intent else i for i in document.intents),
                       updated_at_utc=utc_now_text())
    raise ValueError("No matching bound dispense intent")


def complete_intent(
    document: ExecutionResumeDocument,
    intent_id: str,
    *,
    progress_wells: Mapping[str, Any],
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    timestamp = timestamp_utc or utc_now_text()
    target = None
    for intent in document.intents:
        if intent.intent_id == intent_id:
            target = intent
            break
    if target is None:
        raise ValueError("Unknown execution print intent.")
    _require_intent_progress_proof(target, progress_wells)

    retained = []
    for intent in document.intents:
        if intent.intent_id == intent_id:
            continue
        retained.append(intent)
    pending = any(intent.status == "pending" for intent in retained)
    return replace(
        document,
        state="printing" if pending else "clean",
        active_stock_id=document.active_stock_id if pending else None,
        printer_head_id=document.printer_head_id if pending else None,
        progress_sha256=progress_fingerprint(progress_wells),
        intents=tuple(retained),
        updated_at_utc=timestamp,
        last_dispense=(replace(target, status="completed", completed_at_utc=timestamp)
                       if target.dispense else document.last_dispense),
    )


def discard_pending_intents(
    document: ExecutionResumeDocument,
    intent_ids: list[str] | tuple[str, ...],
    *,
    progress_wells: Mapping[str, Any],
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    """Discard commands proven not to have executed by a confirmed queue clear."""
    requested = tuple(intent_ids)
    if len(requested) != len(set(requested)):
        raise ValueError("Pending intent IDs must be unique.")
    if not requested:
        return document
    requested_set = set(requested)
    pending_ids = {
        intent.intent_id for intent in document.intents if intent.status == "pending"
    }
    if any(i.intent_id in requested_set and i.dispense and (i.dispense.result or i.dispense.observations)
           for i in document.intents):
        raise ValueError("Cannot discard a recorded dispense")
    unavailable = requested_set - pending_ids
    if unavailable:
        raise ValueError("Only existing pending intents can be discarded.")

    retained = tuple(
        intent for intent in document.intents if intent.intent_id not in requested_set
    )
    pending = any(intent.status == "pending" for intent in retained)
    return replace(
        document,
        state="printing" if pending else "paused",
        active_stock_id=document.active_stock_id if pending else None,
        printer_head_id=document.printer_head_id if pending else None,
        progress_sha256=progress_fingerprint(progress_wells),
        intents=retained,
        updated_at_utc=timestamp_utc or utc_now_text(),
    )


def synchronize_checkpoint(
    document: ExecutionResumeDocument,
    *,
    plan_revision: int,
    progress_wells: Mapping[str, Any],
    state: str = "clean",
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    if any(intent.status == "pending" for intent in document.intents):
        raise ValueError("A checkpoint with pending intents cannot change plan revision.")
    if state not in {"clean", "paused"}:
        raise ValueError("A synchronized checkpoint must be clean or paused.")
    return replace(
        document,
        plan_revision=_count(plan_revision, "plan_revision"),
        last_dispense=document.last_dispense if plan_revision == document.plan_revision else None,
        state=state,
        active_stock_id=None,
        printer_head_id=None,
        progress_sha256=progress_fingerprint(progress_wells),
        updated_at_utc=timestamp_utc or utc_now_text(),
    )


def mark_checkpoint_uncertain(
    document: ExecutionResumeDocument,
    *,
    plan_revision: int,
    progress_wells: Mapping[str, Any],
    timestamp_utc: str | None = None,
) -> ExecutionResumeDocument:
    """Retain all intents while marking a hard-abort command boundary uncertain."""
    return replace(
        document,
        plan_revision=_count(plan_revision, "plan_revision"),
        state="uncertain",
        progress_sha256=progress_fingerprint(progress_wells),
        updated_at_utc=timestamp_utc or utc_now_text(),
    )


def conflict_stage(path: str | Path) -> Path:
    return Path(path).with_suffix(".conflict.json")


def _read_resume(path: Path) -> ExecutionResumeDocument:
    with path.open("r", encoding="utf-8") as handle:
        return ExecutionResumeDocument.from_dict(
            json.load(handle, object_pairs_hook=_reject_duplicates)
        )


def load_execution_resume(path: str | Path) -> ExecutionResumeDocument:
    current = _read_resume(Path(path))
    # A crash during replacement must not expose a previously reviewable
    # receipt. Only a matching, strictly more restrictive stage is usable.
    try:
        staged = _read_resume(conflict_stage(path))
    except FileNotFoundError:
        return current
    for intent in staged.intents:
        if intent.dispense and intent.dispense.conflicting:
            updated = record_dispense_result(current, intent.intent_id, intent.dispense.observations[1])
            if replace(updated, updated_at_utc=staged.updated_at_utc) == staged:
                return staged
    raise ValueError("Unmatched dispense conflict. Preserve the experiment folder for investigation.")


def save_execution_resume(path: str | Path, document: ExecutionResumeDocument) -> None:
    payload = document.to_dict()
    ExecutionResumeDocument.from_dict(payload)
    output = Path(path)
    if not output.parent.is_dir():
        raise OSError(f"Execution-resume parent directory does not exist: {output.parent}")
    stage = conflict_stage(output)
    conflict = any(i.dispense and i.dispense.conflicting for i in document.intents)
    if stage.exists():
        raise RuntimeError("Interrupted dispense conflict write. Preserve the experiment folder.")
    if conflict:
        # Exclusive creation itself places the experiment on hold. A partial
        # file blocks inspection. Never discard this evidence on failure.
        temporary = stage
        fd = os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    else:
        fd, temporary = tempfile.mkstemp(prefix="._tmp_", suffix=".json", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, output)
    except Exception:
        if conflict:
            raise
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
