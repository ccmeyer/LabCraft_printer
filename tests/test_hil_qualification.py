"""HIL-8E.3a. Independent reviews, one synthetic fixture per session, no live authorization."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from tests.fakes import diagnostic_qualification as fake
from tools import hil_pilot_contract as contract
from tools.qualification.hil import qualification as q
from tools.qualification.hil.batch import digest


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    folder = tmp_path_factory.mktemp("c01-c02")
    report = fake.simulate(folder)
    assert report["status"] == "passed", report
    return json.loads((folder / "qualification.json").read_bytes())


@pytest.fixture
def evidence(example):
    return deepcopy(example)


def replay(folder, doc):
    (folder / "qualification.json").write_text(json.dumps(doc), encoding="utf8")
    return q.replay(folder)


def rebind(doc, index):
    # Recompute the reader checksum to challenge semantic checks, not just the outer seal.
    trial = doc["trials"][index]
    baseline = doc["trials"][0]["restoration"]["safe"] if index else doc["baseline"]
    bound = trial["authorization"]
    entry = q.check_entry(trial["entry"], q.released(baseline), q.run_ids(bound)[0])
    log = trial["reader"]["log"].encode()
    diagnostics = trial["reader"]["diagnostics"].encode("ascii")
    trial["reader"]["binding"] = q.reader_binding(bound, entry, trial["work"], log, diagnostics)


def test_simulated_c02_binds_startup_and_rejects_faults(evidence, tmp_path):
    trial = evidence["trials"][1]
    reader = trial["reader"]
    raw = fake.C02_DIAGNOSTICS.decode("ascii")
    assert reader["diagnostics"] == raw
    reader["diagnostics"] = raw.replace("14778", "14760")
    assert replay(tmp_path, evidence)["status"] == "failed"
    rebind(evidence, 1)
    assert replay(tmp_path, evidence)["status"] == "passed"
    for invalid in ("", raw[:-1], raw + "LC-DIAG [Stepper 1] wait timeout\n"):
        reader["diagnostics"] = invalid
        rebind(evidence, 1)
        result = replay(tmp_path, evidence)
        assert result["status"] == "failed" and result["stages"][-1]["restoration"] == "passed"


def test_legacy_blank_simulation_stays_offline(evidence, tmp_path):
    trial = evidence["trials"][1]
    reader = trial["reader"]
    reader["diagnostics"] = ""
    assert replay(tmp_path, evidence)["status"] == "failed"
    bound = trial["authorization"]
    baseline = q.released(evidence["trials"][0]["restoration"]["safe"])
    entry = q.check_entry(trial["entry"], baseline, q.run_ids(bound)[0])
    reader["binding"] = digest([bound, entry, trial["work"], sha256(reader["log"].encode()).hexdigest()])
    result = replay(tmp_path, evidence)
    assert result["status"] == "passed" and result["authority"] == "offline only" and not result["admitted"]
    reader["diagnostics"] = fake.C02_DIAGNOSTICS.decode("ascii")
    assert replay(tmp_path, evidence)["status"] == "failed"


def test_two_independent_campaigns(example, tmp_path):
    plan = q.preview()
    assert plan["admitted"] is False and plan["candidate"] is None
    assert contract.INHIBITED_PARENT is None
    assert not contract.service_image_allowed(q.IMAGE)
    assert contract.reserved_pair_image(contract.POWERED_REVIEW_IMAGE)
    report = replay(tmp_path, example)
    assert report["authority"] == "offline only" and report["admitted"] is False
    assert report["status"] == "passed"
    first, second = report["stages"]
    a, b = example["trials"]
    assert a["operations"] == ["option reads", "install", "SAFE", 1054, 2210, 2090, 1049, "SAFE"]
    assert b["operations"] == ["option reads", "install", "SAFE", "2149 SAFE", "2149 FULL"]
    assert a["authorization"]["session"] != b["authorization"]["session"]
    assert b["authorization"]["predecessor"] == digest(first)
    assert first["boot"] < first["release_boot"] < second["boot"] < second["release_boot"]
    assert first["restoration"] == second["restoration"] == "passed"
    assert (first["generations"], second["generations"]) == (6, 3)
    assert first["starts"] == [0, 0] and second["starts"] == [10, 10]
    assert first["details"]["service"][-1]["gate"] == "production_selector"
    detail = second["details"]
    assert detail["completed_timers"] == 20
    assert detail["gaps"] == {"phase": 19, "pulseP": 9, "pulseR": 9}
    assert sum(len(p["ending_pulses"]) for p in detail["peaks"].values()) == 5
    assert all(p["over"] == 0 for p in detail["peaks"].values())
    assert detail["samples"] == 9 and detail["events"] == 11
    assert detail["export"]["after"]["n1"] > detail["export"]["before"]["n1"]


@pytest.mark.parametrize("change", ["source", "plan", "extra", "skip", "reorder", "repeat",
                                    "missing", "cross-grant", "stale", "prior", "live_image", "operator"])
def test_chain_cannot_be_repurposed(evidence, tmp_path, change):
    a, b = evidence["trials"]
    if change == "source":
        evidence["source"] = "attended"
    elif change == "plan":
        evidence["plan"]["admitted"] = True
    elif change == "extra":
        b["reset"] = True
    elif change == "skip":
        evidence["trials"] = [b]
    elif change == "reorder":
        evidence["trials"].reverse()
    elif change == "repeat":
        evidence["trials"].append(b)
    elif change == "missing":
        evidence["trials"].pop()
    elif change == "cross-grant":
        b["authorization"] = a["authorization"]
    elif change == "stale":
        b["entry"] = a["entry"]
    elif change == "prior":
        b["authorization"]["predecessor"] = None
    elif change == "live_image":
        b["installation"]["readback"] = contract.POWERED_REVIEW_IMAGE
    else:
        a["authorization"]["operator"] = "attended"
    assert replay(tmp_path, evidence)["status"] == "failed"


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("change", ["option", "readback", "reader", "grant", "stop", "repeat", "cold",
                                    "sticky", "startup", "watchdog", "missing_end", "overrun", "short_drain",
                                    "release", "protected", "release_safe", "process", "boot", "recovery_stop"])
def test_campaign_checks_and_recovery(evidence, tmp_path, index, change):
    trial = evidence["trials"][index]
    item = trial["installation"]
    entry = trial["entry"]
    close = trial["restoration"]
    raw = close["safe"]
    if change == "option":
        item["option"]["samples"][1] = "00" * 16
    elif change == "readback":
        item["readback"] = q.RELEASE[1]
    elif change == "reader":
        item["reader_ready"] = False
    elif change == "grant":
        item["authorization"] = "expired"
    elif change == "stop":
        trial["stop"] = "attendance lost"
    elif change == "repeat":
        trial["operations"].append(trial["operations"][-1])
    elif change == "cold":
        entry["startup_reset_report"]["reset_cause"] = 3
    elif change == "sticky":
        entry["startup_reset_report"]["watchdog_sticky_count"] += 1
    elif change == "startup":
        entry["host_checks"].pop(1)
    elif change == "watchdog":
        next(r for r in entry["results"] if r["test_id"] == 1042)["metrics"]["live_n"] = 3
    elif change == "missing_end":
        trial["reader"]["log"] = trial["reader"]["log"].split("CLOSED")[0]
        rebind(evidence, index)
    elif change == "overrun":
        trial["reader"]["elapsed_ms"] = 1000001
    elif change == "short_drain":
        trial["reader"]["drain_ms"] = 1099
    elif change == "release":
        close["readback"] = q.IMAGE
    elif change == "protected":
        close["independent_status"]["protected"] = "changed"
    elif change == "release_safe":
        raw["results"].pop()
    elif change == "process":
        close["independent_status"]["processes"] = 1
    elif change == "boot":
        next(r for r in raw["results"] if r["test_id"] == 1041)["metrics"]["boot"] -= 1
    else:
        trial["recovery_stop"] = "unconfirmed release"
    report = replay(tmp_path, evidence)
    assert report["status"] == "failed" and len(report["stages"]) == index + 1
    end = report["stages"][-1]
    recovery_failure = change in ("release", "protected", "release_safe", "process", "boot", "recovery_stop")
    assert (end["restoration"] == "failed") == recovery_failure


@pytest.mark.parametrize("change", ["count", "span", "ambient", "config", "refusal", "exit", "missing",
                                    "duplicate", "witness", "starts", "reject", "handshake"])
def test_c01_requires_exact_non_actuating_evidence(tmp_path, evidence, change):
    trial = evidence["trials"][0]
    cases = trial["work"]["cases"]
    metrics = [case["raw"]["results"][0]["metrics"] for case in cases]
    if change == "count":
        metrics[0]["n0"] = 48
    elif change == "span":
        del metrics[1]["span1"]
    elif change == "ambient":
        metrics[1]["raw0"] = 1683
    elif change == "config":
        metrics[2]["tx"] = 3
    elif change == "refusal":
        metrics[3]["gate"] = "other"
    elif change == "exit":
        cases[3]["exit_code"] = 0
    elif change == "missing":
        cases.pop()
    elif change == "duplicate":
        cases[0] = cases[1]
    elif change == "witness":
        trial["work"]["witness"] = trial["entry"]
    elif change == "starts":
        trial["reader"]["log"] = trial["reader"]["log"].replace("starts=0", "starts=1", 1)
    elif change == "reject":
        trial["reader"]["log"] = trial["reader"]["log"].replace("rejects=0 ", "rejects=1 ", 1)
    else:
        cases[-1]["raw"]["host_checks"].pop(0)
    rebind(evidence, 0)
    result = replay(tmp_path, evidence)
    assert result["status"] == "failed" and len(result["stages"]) == 1
    assert result["stages"][0]["status"] == "failed"


@pytest.mark.parametrize("change", ["probe", "confirmation", "mode", "timer", "order", "age", "trace", "home",
                                    "staged", "boot", "handshake", "refuel", "peak", "export", "generation",
                                    "wrong_probe", "wrong_home", "developer"])
def test_c02_rejects_wrong_scope_or_evidence(tmp_path, evidence, change):
    trial = evidence["trials"][1]
    work = trial["work"]
    train = work["train"]
    rows = train["results"]
    if change == "probe":
        work["probe"]["results"][-1]["metrics"]["actuated"] = 1
    elif change == "wrong_probe":
        work["probe"]["results"][1]["name"] = "other"
    elif change == "wrong_home":
        rows[2]["name"] = "other"
    elif change == "developer":
        work["probe"]["results"][0]["metrics"]["motion_2002"] = 1
    elif change == "confirmation":
        work["confirmed"] = None
    elif change == "mode":
        train["profile"] = "SAFE"
    elif change == "timer":
        rows[-1]["metrics"]["done"] = 0
    elif change == "order":
        rows[6]["metrics"]["ch"] = 1
    elif change == "age":
        rows[5]["metrics"]["start_age"] = 21
    elif change == "trace":
        train["trace_frames_hex"].pop()
    elif change == "home":
        rows[2]["metrics"]["r_end"] = 0
    elif change == "staged":
        rows[0]["metrics"]["limit_2104"] = 1
    elif change == "boot":
        rows[1]["metrics"]["boot"] += 1
    elif change == "handshake":
        train["host_checks"][1]["details"]["observed_seq32"] = 99
    elif change == "refuel":
        rows[2]["metrics"]["trace_ch"] = 0
    else:
        old, new = {"peak": ("ms=12,0,0,2", "ms=11,0,0,2"),
                    "export": ("n=3,3 gap_us", "n=3,2 gap_us"),
                    "generation": ("generation=3", "generation=4")}[change]
        assert old in trial["reader"]["log"]
        trial["reader"]["log"] = trial["reader"]["log"].replace(old, new)
    rebind(evidence, 1)
    result = replay(tmp_path, evidence)
    assert result["status"] == "failed"
    assert [s["status"] for s in result["stages"]] == ["passed", "failed"]
    assert result["stages"][1]["restoration"] == "passed"


@pytest.mark.parametrize("stage", [0, 1])
@pytest.mark.parametrize("damage", ["review", "stack", "clock", "legacy"])
def test_recorder_screen(evidence, tmp_path, stage, damage):
    evidence["trials"] = evidence["trials"][:stage + 1]
    reader = evidence["trials"][stage]["reader"]
    old, new = {
        "review": ("minimum=14000", "minimum=11999"),
        "stack": ("stack Orch words=1500", "stack Orch words=1279"),
        "clock": ("ms=12000 flags=0", "ms=98000 flags=0"),
        "legacy": ("begin v=3", "begin v=2"),
    }[damage]
    assert old in reader["log"]
    reader["log"] = reader["log"].replace(old, new, 1)
    rebind(evidence, stage)
    result = replay(tmp_path, evidence)
    assert result["status"] == ("review" if damage == "review" else "failed")
    assert result["stages"][-1]["restoration"] == "passed"


def test_valid_first_rejection_preserved_and_still_fails(evidence, tmp_path):
    trial = evidence["trials"][0]
    run = trial["entry"]["run_id"]
    lines = trial["reader"]["log"].replace("port=0 rejects=0", "port=0 rejects=1", 1).splitlines()
    i = next(n for n, line in enumerate(lines) if "port=1 rejects=0" in line) + 1
    number = int(lines[i].split()[1])
    for j in range(i, len(lines)):
        if lines[j].startswith("[Perf] 0 "):
            break
        prefix, n, body = lines[j].split(" ", 2)
        lines[j] = f"{prefix} {int(n) + 1} {body}"
    lines.insert(i, f"[Perf] {number} reject id={run} generation=1 port=0 reason=3 ms=51 timer_us=50000 "
                    "raw=2240,1700 select=0 hal=0,0 active=0 starts=0,0")
    trial["reader"]["log"] = "\n".join(lines) + "\n"
    rebind(evidence, 0)
    first = replay(tmp_path, evidence)["stages"][0]
    assert first["status"] == "failed"
    record, = first["rejected_samples"]["sessions"]
    assert record["rejects"] == [1, 0] and record["first_rejection"]["port"] == 0


@pytest.mark.parametrize("fault", ["probe", "revoked", "lost", "both", "ambient", "options", "release", "timing"])
def test_interruption_before_next_action(monkeypatch, tmp_path, fault):
    events = []
    pressure, restore, operation = fake._pressure, fake.restore, q.authorize_step
    measurement, install, recorder = fake.service_event, fake.installation, fake.diagnostic_log

    def guarded(bound, trial, step):
        if fault == "revoked" and step == "2149 FULL":
            trial["authorization"]["lease"] = "revoked"
        operation(bound, trial, step)
        events.append(step)

    def respond(run, boot, probe):
        if not probe and fault in ("lost", "both"):
            raise RuntimeError("lost train response")
        raw = pressure(run, boot, probe)
        if probe and fault == "probe":
            raw["results"][-1]["metrics"]["actuated"] = 1
        return raw

    def rollback(bound, run, boot):
        events.append("restore")
        if fault == "release" or (fault == "both" and bound["plan"]["stage"] == "C02"):
            raise RuntimeError("release unverified")
        return restore(bound, run, boot)

    def service(case, run):
        event = measurement(case, run)
        if fault == "ambient" and case == "ambient-pressure":
            event["raw"]["results"][0]["metrics"]["raw1"] = 1900
        return event

    def options(bound):
        data = install(bound)
        if fault == "options":
            data["option"]["wdg_sw"] = 0
        return data

    monkeypatch.setattr(fake, "service_event", service)
    monkeypatch.setattr(fake, "_pressure", respond)
    monkeypatch.setattr(fake, "restore", rollback)
    monkeypatch.setattr(fake, "installation", options)
    monkeypatch.setattr(q, "authorize_step", guarded)
    if fault == "timing":
        monkeypatch.setattr(fake, "diagnostic_log", lambda *a, **kw: recorder(*a, **kw).replace(
            "freshP n=1 us=3,3,3 bins=1,0,0,0,0,0", "freshP n=1 us=22858,22858,22858 bins=0,0,0,0,1,0", 1))
    result = fake.simulate(tmp_path)
    assert result["status"] == ("review" if fault == "timing" else "failed")
    assert events[-1] == "restore"
    assert events.count("restore") == len(result["stages"])
    assert events.count("2149 FULL") == int(fault in ("lost", "both"))
    if fault in ("options", "ambient", "release", "timing"):
        assert len(result["stages"]) == 1
    if fault == "options":
        assert events == ["option reads", "restore"]
    if fault == "timing":
        assert result["stages"][0]["review"] == ["Generation 1 freshP peak 22858 us exceeds 20000 us"]
    if fault == "ambient":
        assert events[-2] == 2210
    final = result["stages"][-1]
    if fault in ("release", "both"):
        assert "release unverified" in final["recovery_error"]
    else:
        assert final["restoration"] == "passed"
    if fault in ("lost", "both"):
        assert "lost train response" in final["error"]


def test_untrusted_recording_is_bounded_and_prior_verdict_ignored(tmp_path):
    path = tmp_path / "qualification.json"
    (tmp_path / "report.json").write_text('{"status":"passed"}')
    assert q.replay(tmp_path)["status"] == "failed"
    path.write_text('{"source":1,"source":2}')
    assert "Duplicate" in q.replay(tmp_path)["error"]
    path.write_text('{"source":NaN}')
    assert q.replay(tmp_path)["status"] == "failed"
    path.write_bytes(b" " * (q.MAX_BYTES + 1))
    assert "Oversized" in q.replay(tmp_path)["error"]
