"""Operator checkpoints within one claimed D04 session. Never a hardware grant."""

import json
import secrets

from tools import hil_pilot_contract as contract
from . import d04_fixture
from .batch import digest, locked, require

CHECKS = {
    "fixture": ("water_loaded_in_slot_1", "volume_checked", "empty_gripper", "a1_orientation", "travel_clear"),
    "open": ("first_open_observed",),
    "loaded": ("head_held_and_clear", "plate_dock_confirmed"),
    "withdrawn": ("head_back_in_slot_1", "gripper_empty_and_clear", "safe_to_vent"),
}


def setup_prompt(request, nonce):
    """The physical fixture is known before the disposable application plan exists."""
    require(request.get("attended_confirmation") == contract.APP_CONFIRMATIONS["d04"],
            "Missing Water readiness and grant")
    fixture = dict(head=d04_fixture.SLOT_HEAD, water=dict(
        load_ul=d04_fixture.LOAD_UL, drop_nl=d04_fixture.DROP_NL, basis=d04_fixture.PHASE))
    return dict(session=request["windows_transaction_id"], operator=request["operator"],
                reviewer=request["operator"], authority=digest(request), fixture=fixture,
                stage="fixture", source="chat-readiness", checks=list(CHECKS["fixture"]), nonce=nonce)


def chat_setup(request):
    """Record the explicit combined grant without inventing Pi checkbox clicks."""
    prompt = setup_prompt(request, secrets.token_hex(16))
    return dict(nonce=prompt["nonce"], answer=_expected(prompt))


def verify_setup(grant):
    """Match the actual prepared head and load before reserving the rack."""
    setup = grant["setup"]
    prompt = setup_prompt(grant["request"], setup["nonce"])
    actual = grant["development"]
    fixture = prompt["fixture"]
    require(setup["nonce"] and digest(setup["answer"]) == digest(_expected(prompt))
            and prompt["session"] == grant["session"] and prompt["operator"] == grant["reviewer"]
            and actual["head"] == fixture["head"]
            and all(actual["water"][k] == v for k, v in fixture["water"].items()),
            "Different Water setup or operator decision")
    return prompt


def prompt_for(grant, stage, nonce):
    if stage == "fixture" and "setup" in grant:
        require(nonce == grant["setup"]["nonce"], "Different fixture question")
        return verify_setup(grant)
    return dict(session=grant["session"], operator=grant["operator"], authority=digest(grant),
                **({"reviewer": grant["reviewer"]} if "reviewer" in grant else {}),
                fixture=grant["development"], stage=stage, checks=list(CHECKS[stage]), nonce=nonce)


def _expected(prompt):
    if prompt.get("source") == "chat-readiness":
        return dict(challenge=digest(prompt), source="chat-readiness", operator=prompt["operator"],
                    authority=prompt["authority"])
    return dict(challenge=digest(prompt), operator=prompt["operator"],
                **({"reviewer": prompt["reviewer"]} if "reviewer" in prompt else {}),
                checks=dict.fromkeys(prompt["checks"], True))


def _operator(grant):
    if grant["operator"] == "simulated":
        return True
    from .d04_monitored import SUITE
    return grant["source"] == SUITE and grant["operator"] == grant["reviewer"] == grant["request"]["operator"]


def verify(db, grant, result, route):
    rows = db.execute("""SELECT stage,prompt,decision FROM d04_confirmation_v1
                         WHERE session=? ORDER BY rowid""", (grant["session"],)).fetchall()
    verify_rows(rows, grant, result, route)
    return rows


def verify_rows(rows, grant, result, route):
    fixture = grant["development"]
    geometry, plate = grant["geometry"], route.plate
    require(fixture["geometry"] == digest(geometry) and fixture["store"] == geometry["store_id"]
            and fixture["machine"] == geometry["machine_uuid"] and _operator(grant)
            and (plate.plan_id, plate.revision, plate.stock, plate.head, plate.calibration) ==
                tuple(fixture[k] for k in ("plan", "revision", "stock", "head", "calibration"))
            and digest([route.seat, plate.targets, plate.approach[-1]]) ==
                digest([geometry["slot"], geometry["targets"], geometry["pause"]]),
            "D04 fixture or plan differs from confirmation")
    require([stage for stage, _, _ in rows] == list(CHECKS), "Missing or reordered D04 confirmation")
    seen = set()
    for stage, raw, answer in rows:
        prompt = json.loads(raw)
        nonce = prompt["nonce"]
        require(nonce and nonce not in seen and digest(prompt) == digest(prompt_for(grant, stage, nonce))
                and answer and digest(json.loads(answer)) == digest(_expected(prompt)),
                "Unconfirmed D04 operator decision")
        seen.add(nonce)
    require(result["confirmations"] == digest(rows), "D04 decisions changed")


class Confirmations:
    def __init__(self, worker, grant, result, app, ask):
        self.worker, self.app, self.ask = worker, app, ask
        self.grant, self.result = grant, result
        self.authority = digest(grant)
        self.db = worker.permit.db
        self.stages = iter(CHECKS)
        self.busy = False
        self.identity = digest(grant["development"])
        require(callable(ask) and _operator(grant)
                and worker.adapter.collector.controller is app.controller
                and self.identity == digest(app.identity()), "Wrong D04 application or operator channel")
        with locked(self.db):
            self.db.execute("""CREATE TABLE IF NOT EXISTS d04_confirmation_v1(
                session TEXT, stage TEXT, prompt TEXT NOT NULL, decision TEXT, PRIMARY KEY(session,stage))""")
        worker.adapter.confirm_stage = self.confirm
        self.confirm("fixture")

    def check_open(self):
        """Only the exact committed fixture observation may precede HELLO."""
        rows = self.db.execute("""SELECT stage,prompt,decision FROM d04_confirmation_v1
            WHERE session=? ORDER BY rowid""", (self.worker.permit.session,)).fetchall()
        require(not self.busy and rows == [self.fixture_row]
                and digest(self.grant) == self.authority
                and self.identity == digest(self.app.identity()), "Changed D04 fixture before connection")

    def confirm(self, stage):
        adapter = self.worker.adapter
        try:
            require(not self.busy and next(self.stages, None) == stage, "Unexpected D04 operator prompt")
            self.busy = True
            self.worker.check()
            nonce = (self.grant["setup"]["nonce"] if stage == "fixture" and "setup" in self.grant
                     else secrets.token_hex(16))
            prompt = prompt_for(self.grant, stage, nonce)
            key = (prompt["session"], stage, json.dumps(prompt, sort_keys=True))
            with locked(self.db):
                self.worker.permit.check()
                self.db.execute("INSERT INTO d04_confirmation_v1 VALUES(?,?,?,NULL)", key)
            # No SQLite lock across the operator wait. Recheck contact, time,
            # grant, store and receipt before allowing the next controller call.
            answer = self.ask(json.loads(key[2]))
            self.worker.check()
            self.app.check()
            require(type(answer) is dict and digest(answer) == digest(_expected(prompt))
                    and adapter.collector.failure is None and self.identity == digest(self.grant["development"]),
                    "D04 operator confirmation refused")
            if stage == "fixture":
                require(self.identity == digest(self.app.identity()), "D04 prepared plan changed")
            elif stage in ("open", "loaded"):
                c = adapter.collector
                head = adapter.head
                rack = adapter.rack
                current = rack.gripper_printer_head if stage == "loaded" else adapter.slot.printer_head
                require(rack is c.controller.model.rack_model and rack.slots[0] is adapter.slot
                        and head is current and head.printer_head_id == prompt["fixture"]["head"]
                        and head.get_current_volume() == prompt["fixture"]["water"]["load_ul"]
                        and head.get_target_droplet_volume() == prompt["fixture"]["water"]["drop_nl"],
                        "Water assignment or volume changed during review")
                require(d04_fixture.nominal(c.controller.model.experiment_model, head, c.profile)
                        == prompt["fixture"]["water"], "Water calibration changed during review")
                if stage == "loaded":
                    from .d04 import observe_boundary
                    receipt = observe_boundary(c.route, c.controller, c.profile, c.bounds, "loaded")
                    require(receipt == ("loaded", c.route.plate.origin, c.route.recipe.initial),
                            "Changed loaded position or saved progress during review")
            elif stage == "withdrawn":
                adapter.verify_return()
            with locked(self.db):
                self.worker.permit.check()
                changed = self.db.execute("""UPDATE d04_confirmation_v1 SET decision=?
                    WHERE session=? AND stage=? AND prompt=? AND decision IS NULL""",
                    (json.dumps(answer, sort_keys=True), *key))
                require(changed.rowcount == 1, "Changed D04 confirmation")
            if stage == "fixture":
                self.fixture_row = (stage, key[2], json.dumps(answer, sort_keys=True))
            self.busy = False
        except BaseException as exc:
            adapter.collector.stop(exc)
            raise

    def retire(self):
        rows = self.db.execute("""SELECT stage,prompt,decision FROM d04_confirmation_v1
                                  WHERE session=? ORDER BY rowid""", (self.grant["session"],)).fetchall()
        self.result["confirmations"] = digest(rows)
        verify(self.db, self.grant, self.result, self.worker.adapter.collector.route)
