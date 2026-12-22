"""C01 and C02 policy against the actual supervisors and simulated LC-001."""
from copy import deepcopy
import base64
import hashlib
import json
from uuid import uuid4

import pytest

from test_inhibited_pair import bench, contract, evidence, firmware, hil, local, pair, pilot, rig, runner


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
@pytest.mark.parametrize("recovery", [False, True])
def test_c01_only_runs_once_and_never_issues_a_reset(rig, pilot, bench, recovery):
    if recovery:
        rig.fault = "release-recovery"
    code, remote = rig.execute()
    assert code == 0, remote.get("failure")
    assert rig.workers == rig.logs == ["item-1"]
    assert len(rig.calls) == 4 and len(rig.option_commands) == 3
    assert rig.starts == ["candidate-1", "inhibited-item-1-witness"]
    assert rig.plan["profile"] == "c01-passive-v1" and rig.plan["reset"]["count"] == 0
    assert not rig.pulses and not rig.gpio.handles
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert bench[0][-1] == "leave" and remote["final_evidence_verified"]
    assert "reset" not in remote["production_service"]
    assert "attended_confirmation" not in json.dumps(remote)
    assert remote["production_service"]["parent"]["grant"] == rig.wrapper["inhibited_grant_sha256"]
    final = firmware.file_sha256(pilot.state)
    item, = evidence.replay(remote, rig.plan, rig.key, remote["operator"], final)
    assert len(set(item["runs"])) == 6 and item["boot"] == 20 and not item["review"]
    recorder = item["recorder"]
    assert recorder["version"] == rig.plan["recorder"] == 5 and recorder["drain_s"] >= contract.PERF_DRAIN_S
    assert [row["run"] for row in recorder["generations"]] == item["runs"]
    assert all(row["arm_decisions"] == 0 and row["updates"] > 0 and row["visits"] == 12 and row["max_us"]["freshP"] == 10000 and row["critical_us"]["sample"] == 6
               for row in recorder["generations"])
    close = evidence.verify_c01_close(remote, final)
    assert close["boot"] == (22 if recovery else 21)
    assert close["history"]["sticky_ct"] == (12 if recovery else 10)
    for step in ("reset-only", "item-2"):
        with pytest.raises(ValueError):
            pair.remaining({"plan": rig.plan}, step)
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.worker["firmware_session"](pilot.last_request)
    assert len(pilot.downloads) == 2


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
@pytest.mark.parametrize("fault", [
    "denied-before", "competing-reader", "no-reader", "no-budget", "stale-clock",
    "lost-contact", "pressure", "reset-in-witness", "changed-target", "watchdog-skip",
    "proof-replaced", "reader-too-short", "truncate", "review", "release-failure", "v3-log", "v4-log", "wrong-window", "reject",
    "exit-boot", "exit-active", "arm",
    "worker-cleanup", "stale-release", "sticky-release", "release-unarmed", "release-wrong-count",
])
def test_c01_failure_is_final_even_when_restored(rig, pilot, bench, fault):
    rig.fault = fault
    code, remote = rig.execute()
    assert code != 0 and remote["status"] == "failed", remote.get("failure")
    assert not rig.pulses and len(rig.workers) <= 1 and len(rig.logs) <= 1
    journal = hil.hil_lookup(rig.root, rig.key)
    if fault in ("denied-before", "competing-reader", "no-reader", "no-budget", "stale-clock"):
        assert not pilot.downloads and not journal["requests"]
        assert remote["unchanged_release_sha256"] == rig.baseline
    elif fault in ("worker-cleanup", "release-failure"):
        assert not remote.get("final_evidence_verified") and journal["state"] == "recovery-required"
        assert "leave" not in bench[0]
    else:
        assert pilot.dispatched == [pilot.corrected, pilot.release]
        assert remote["final_evidence_verified"] and journal["state"] == "closed"
        assert [row["id"] for row in journal["requests"]] == ["candidate-1", "close"]
        if fault == "review":
            assert remote["production_service"]["items"][0]["status"] == "review"
        if fault in ("v3-log", "v4-log", "wrong-window", "exit-boot", "exit-active"):
            assert "invalid pressure summary" in remote["production_service"]["error"]
        if fault == "reject":
            assert "Rejected or missing pressure samples" in remote["production_service"]["error"]
        if fault == "stale-release":
            assert "Stale release boot" in remote["failure"]
        if fault in ("sticky-release", "release-wrong-count"):
            assert "release startup" in remote["failure"]
        if fault == "release-unarmed":
            assert "release watchdog (1042)" in remote["failure"]


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c01_grant_is_exact_on_both_hosts(rig, pilot):
    assert rig.execute()[0] == 0
    original = pilot.last_request
    grant = pilot.worker["session_grant"]
    assert grant(original) == contract.candidate_grant(original, 1)
    with pytest.raises(ValueError, match="recovery release"):
        grant(dict(original, action="restore-released", released_artifact_sha256=contract.C01_IMAGE))
    with pytest.raises(ValueError, match="recovery release"):
        contract.pilot_images([pilot.commit], lambda _: pilot.release, pilot.corrected, single_candidate=True)
    plan = rig.plan
    changes = [
        {"inhibited_pair": original["c01"]}, {"attended_2104_id": rig.key}, {"app_mcu_id": rig.key},
        {"operator": " "}, {"bench_mode": False}, {"action": "attended-2104"},
        {"retest_of_transaction_id": str(uuid4())}, {"port": "/dev/other"},
        {"released_artifact_sha256": "d"*64}, {"released_tag_commit": "a"*40},
        {"attended_confirmation": contract.INHIBITED_CONFIRMATION},
        {"attended_confirmation": contract.PRODUCTION_SERVICE_CONFIRMATION},
        {"c01": dict(original["c01"], released_state="")},
    ]
    for field, value in [
        ("profile", "c02-open-air"), ("watchdog_option", None), ("observers", 2), ("reset", {"count": 1}),
        ("maximum_s", 2701), ("reserve_s", 599), ("pairs", 10), ("items", plan["items"] * 2),
        ("sequence", plan["sequence"] + ["2149 FULL"]), ("recorder", 4), ("admitted", 1), ("source", "f"*40),
    ]:
        changes.append({"c01": dict(original["c01"], plan={**plan, field: value})})
    for change in changes:
        for check in (grant, contract.check_inhibited_request):
            with pytest.raises(ValueError):
                check({**original, **change})
    for name in ("build_stamp", "sha256", "commit"):
        changed = deepcopy(original)
        changed["pilot_candidates"][0][name] = "0"*40
        with pytest.raises(ValueError):
            grant(changed)
    stripped = {key: val for key, val in original.items() if key != "c01"}
    for action in ("activate-development", "roundtrip", "safe-pilot", "attended-2104",
                   "attended-startup", "attended-sustained"):
        with pytest.raises(ValueError, match="reserved"):
            grant(dict(stripped, action=action))


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c01_replay_requires_bound_close_and_exact_suite(rig, pilot):
    assert rig.execute()[0] == 0
    original = rig.wrapper["remote_roundtrip"]
    final = firmware.file_sha256(pilot.state)
    for change in ("reset", "extra", "lost", "state", "safe", "grant", "checksum", "option", "status",
                   "stamp", "predecessor", "collector", "handshake", "wrong-build", "powered", "wrong-boot"):
        remote = deepcopy(original)
        result = remote["production_service"]
        if change == "wrong-build":
            remote["stages"][0]["live_build_stamp"] = local.V4_STAMP
        elif change == "powered":
            remote["attended_c02"] = {}
        elif change == "wrong-boot":
            observer = result["items"][0]["observer"]
            raw = base64.b64decode(observer["log"])
            assert raw.count(b"boot=20 count=0") == 6
            observer["log"] = base64.b64encode(raw.replace(b"boot=20 count=0", b"boot=19 count=0", 1)).decode()
        elif change == "reset":
            result["reset"] = {}
        elif change == "extra":
            result["items"] *= 2
        elif change == "lost":
            result["items"].clear()
        elif change in ("state", "safe"):
            remote["c01_close"][change] = result["baseline_evidence"][change]
        elif change == "grant":
            result["parent"]["grant"] = "a"*64
        elif change == "checksum":
            remote["stages"][-1]["collector_evidence"]["sha256"] = "a"*64
        elif change == "option":
            remote["stages"][0]["rom_identity"]["watchdog_option"]["candidate"] = local.INHIBITED_IMAGE
        elif change == "status":
            remote["firmware_state_after"]["sha256"] = rig.baseline
        elif change == "stamp":
            remote["stages"][-1]["live_build_stamp"] = local.C01_STAMP
        elif change == "predecessor":
            remote["stages"][-1]["rom_identity"]["predecessor_sha256"] = local.INHIBITED_RELEASE
        elif change == "collector":
            remote["stages"][-1]["collector_evidence"]["startup_reset_report"] = None
        elif change == "handshake":
            remote["stages"][-1]["collector_evidence"]["host_handshake_complete"] = False
        if change in ("wrong-build", "powered", "wrong-boot"):
            with pytest.raises(ValueError, match="C01 installation|invalid pressure summary"):
                evidence.verify_c01_close(remote, final)
        with pytest.raises(ValueError):
            evidence.replay(remote, rig.plan, rig.key, remote["operator"], final)


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_release_recovery_cannot_excuse_a_candidate_fault(rig, pilot):
    rig.fault = "release-recovery"

    def mutate(role, raw):
        if role == "inhibited-item-1-witness":
            rows = {r["test_id"]: r["metrics"] for r in raw["results"]}
            rows[1041].update(reset="soft", boot=22, sticky_ct=12)
            rows[1042].update(recovery_boot=1, raw_sr=3, sticky_ct=1)

    rig.mutate = mutate
    code, remote = rig.execute()
    assert code != 0 and remote["status"] == "failed"
    assert remote["production_service"]["status"] != "passed"
    assert remote["final_evidence_verified"] and pilot.dispatched == [pilot.corrected, pilot.release]


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_recovery_needs_consistent_release_proof_on_both_hosts(rig, pilot):
    rig.fault = "release-recovery"
    code, original = rig.execute()
    assert code == 0
    original_final = firmware.file_sha256(pilot.state)
    # Keep all outer hashes consistent so each refusal exercises the contents.
    def reseal(fields, key, data):
        encoded = json.dumps(data).encode()
        fields[key] = base64.b64encode(encoded).decode()
        return hashlib.sha256(encoded).hexdigest()

    for field, key, value in (
        ("startup", "reset_cause", 2), ("startup", "recovery_boot", 0),
        ("startup", "reset_flags", 13), ("startup", "reset_seq32", 0),
        ("startup", "watchdog_count", 1), ("startup", "active_command", 1),
        ("startup", "watchdog_sticky_count", 10), ("startup", "watchdog_raw_sr", 1),
        ("crash", "reset", "pin"), ("crash", "wdg_ct", 1), ("crash", "fault_ct", 1),
        ("crash", "pending", 1), ("crash", "wdg_late", "PRNT"), ("crash", "fault", "hard"),
        ("wd", "arm_result", "sticky_status_skip"), ("wd", "enabled", True),
        ("wd", "req_n", 3), ("wd", "live_n", 3), ("wd", "late_task", "PRNT"),
        ("wd", "sticky_ct", 0), ("wd", "recovery_boot", True), ("wd", "raw_sr", 0),
        ("wd", "timeout_ms", 0), ("wd", "init_timeout_ms", None),
        ("boot", "boot", 20), ("boot", "boot", 21), ("boot", "boot", 23),
        ("count", "sticky_ct", 10), ("count", "sticky_ct", 11), ("count", "sticky_ct", 13),
        ("progress", "startup_reset_report", None), ("hello", "run_id", 0),
    ):
        remote = deepcopy(original)
        close, stage = remote["c01_close"], remote["stages"][-1]
        state = evidence.unseal(close["state"], original_final)
        raw = evidence.unseal(close["safe"], state["safe_evidence_sha256"])
        startup = raw["startup_reset_report"]
        rows = {r["test_id"]: r["metrics"] for r in raw["results"]}
        progress = raw["host_checks"][-1]["details"]
        progress["startup_reset_report"] = startup
        if field == "boot":
            startup["boot_count"] = rows[1041]["boot"] = value
        elif field == "count":
            startup["watchdog_sticky_count"] = rows[1041]["sticky_ct"] = value
        else:
            target = {"wd": rows[1042], "crash": rows[1041], "startup": startup, "progress": progress,
                      "hello": raw["host_checks"][0]["details"]}[field]
            if value is None:
                del target[key]
            else:
                target[key] = value
        sha = reseal(close, "safe", raw)
        state["safe_evidence_sha256"] = stage["safe_validation"]["report_sha256"] = sha
        stage["collector_evidence"].update(sha256=sha, startup_reset_report=startup)
        final = remote["firmware_state_after"]["sha256"] = reseal(close, "state", state)
        remote["bench_exit"]["result"]["released_state_sha256"] = final
        with pytest.raises(ValueError):
            evidence.verify_c01_close(remote, final)
        with pytest.raises(ValueError):
            evidence.replay(remote, rig.plan, rig.key, remote["operator"], final)

    # Rechecking the restoration must never upgrade a failed campaign.
    original["status"] = "failed"
    assert evidence.verify_c01_close(original, original_final)["boot"] == 22
    with pytest.raises(ValueError, match="Unverified session"):
        evidence.replay(original, rig.plan, rig.key, original["operator"], original_final)
    assert original["status"] == "failed"


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c01_pin_never_enables_open_air_apps_or_standalone_service(rig, pilot):
    image = contract.C01_IMAGE
    assert contract.reserved_pair_image(image)
    assert contract.service_image_allowed(image, c01=True)
    assert not contract.service_image_allowed(image, inhibited_pair=True)
    assert not contract.service_image_allowed(image)
    assert not contract.performance_image(image) and contract.peak_recorder(image) is None
    for settings in ({}, {"production_service": True}, {"pressure_freshness": True},
                     {"production_service": True, "inhibited_pair": True},
                     {"production_service": True, "inhibited_pair": True, "c01": True},
                     {"pressure_trains": 1}, {"pressure_trains": 2},
                     {"pressure_trains": 1, "reduced_home": True},
                     {"pressure_trains": 1, "staged_home": "refuel"},
                     {"pressure_trains": 1, "staged_home": "print"}):
        with pytest.raises(ValueError):
            contract.pilot_images([pilot.commit], lambda _: pilot.corrected, pilot.release, single_candidate=True, **settings)
    for action in contract.APP_PRESSURE:
        with pytest.raises(ValueError):
            contract.app_pressure_preview(action, image)
    preview = contract.c02_preview(dict(commit=pilot.commit, sha256=image, build_stamp=contract.C01_STAMP))
    assert preview["reviewed_image"] and not preview["admitted"]


@pytest.mark.parametrize("scope", ["c01", "c02", "c03", "c04", "d12", "d03"])
def test_main_policy_is_closed_before_any_connection(scope, monkeypatch, tmp_path):
    monkeypatch.setattr(contract, "C01_PARENT", None)
    monkeypatch.setattr(runner.contract, "C01_PARENT", None)
    monkeypatch.setattr(contract, "C02_PARENT", None)
    monkeypatch.setattr(runner.contract, "C02_PARENT", None)
    for module in (contract, runner.contract):
        monkeypatch.setattr(module, "C03_PARENT", None)
        monkeypatch.setattr(module, "C04_PARENT", None)
        monkeypatch.setattr(module, "D12_PARENT", None)
        monkeypatch.setattr(module, "D03_PARENT", None)
    assert contract.INHIBITED_PARENT is None
    head = firmware._git_text(firmware.REPO_ROOT, "rev-parse", "HEAD")
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("unexpected bench operation"))
    args = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), f"--{scope}-candidate", head,
            "--output-root", str(tmp_path)]
    assert runner.main([*args, "--execute", "--operator", "offline", "--expires-utc", "2099-01-01T12:00:00Z",
                        "--attended-confirmation", contract.C01_CONFIRMATION]) != 0
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("scope", ["c01", "c02", "c03", "c04", "d12", "d03"])
def test_current_checkout_preview_uses_only_the_reviewed_stage(monkeypatch, tmp_path, capsys, scope):
    head = firmware._git_text(firmware.REPO_ROOT, "rev-parse", "HEAD")
    raw = firmware._git_bytes(firmware.REPO_ROOT, f"{head}:{firmware.ARTIFACT_RELATIVE_PATH}")
    digest = hashlib.sha256(raw).hexdigest()
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("unexpected bench operation"))
    dirty = firmware._git_text(firmware.REPO_ROOT, "status", "--porcelain=v1", "--untracked-files=all")
    result = runner.main(["--pi-host", "offline.invalid", "--run-id", str(uuid4()),
                          "--output-root", str(tmp_path), f"--{scope}-candidate", head, "--dry-run"])
    pins = dict(c01=contract.C01_PARENT, c02=contract.C02_PARENT, c03=contract.C03_PARENT,
                c04=contract.C04_PARENT, d12=contract.D12_PARENT, d03=contract.D03_PARENT)
    parent = pins.pop(scope)
    other = any(pins.values())
    if not dirty and other and digest == contract.C01_IMAGE:
        assert result == 1 and "Different inhibited source" in capsys.readouterr().err
        return
    if dirty:
        assert result == 1 and "clean committed" in capsys.readouterr().err
        return
    assert result == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["candidate"]["sha256"] == digest
    assert preview["reviewed_image"] is (digest == contract.EXIT_REVIEW_BUILD[0])
    assert preview["admitted"] is (preview["reviewed_image"] and parent is not None)
    if preview["reviewed_image"]:
        assert b"[Perf] %u begin v=5 id=" in raw and b"[Perf] %u exit id=" in raw
        assert preview["candidate"]["build_stamp"] == contract.EXIT_REVIEW_BUILD[1]
        assert preview["recorder"] == 5 and preview["source"] == contract.EXIT_REVIEW_SOURCE
        assert preview["reset"]["count"] == 0
        assert preview["pairs"] == {"c02": 10, "c04": 200}.get(scope, 0)
        if scope == "c02":
            assert preview["prior"] == contract.C02_PRIOR and preview["generations_per_boot"] == 3
        if scope == "c03":
            assert preview["prior"] == contract.C03_PRIOR and preview["generations_per_boot"] == 3
        if scope == "d03":
            assert preview["prior"] == contract.D03_PRIOR and preview["generations_per_boot"] == 3
            assert preview["items"][0]["hold_s"] == 60
        if scope == "d12":
            assert preview["prior"] == contract.D12_PRIOR and preview["generations_per_boot"] == 3
        if scope == "c04":
            assert preview["prior"] == contract.C04_PRIOR and preview["generations_per_boot"] == 3
        assert len(preview["items"]) == preview["max_attempts"] == preview["observers"] == 1
    assert not list(tmp_path.iterdir())


def test_c01_v5_pin_is_exclusive_even_with_matching_stamp(monkeypatch):
    image = dict(sha256=contract.EXIT_REVIEW_BUILD[0], build_stamp=contract.EXIT_REVIEW_BUILD[1])
    for key in ("INHIBITED", "C01", "C02", "C03", "C04", "D12", "D03"):
        monkeypatch.setattr(contract, key + "_PARENT", None)
    assert contract.inhibited_plan(image, c01=True)["reviewed_image"]
    assert not contract.inhibited_plan(image, c01=True)["admitted"]
    monkeypatch.setattr(contract, "C01_PARENT", "1"*40)
    plan = contract.inhibited_plan(image, c01=True)
    assert plan["admitted"] and plan["recorder"] == 5 and plan["source"] == contract.EXIT_REVIEW_SOURCE
    assert contract.service_image_allowed(image["sha256"], c01=True)
    for changed in (dict(image, sha256=contract.V4_IMAGE), dict(image, build_stamp=contract.V4_STAMP)):
        assert not contract.inhibited_plan(changed, c01=True)["reviewed_image"]
    for key in ("INHIBITED", "C02", "C03", "C04", "D12", "D03"):
        with monkeypatch.context() as patch:
            patch.setattr(contract, key + "_PARENT", "2"*40)
            assert not contract.inhibited_plan(image, c01=True)["admitted"]
            assert not contract.service_image_allowed(image["sha256"], c01=True)
            patch.setattr(contract, "C01_PARENT", None)
            args = {} if key == "INHIBITED" else {"c02": True} if key == "C02" else {"app_scope": key.lower()}
            other = contract.qualification_plan(image, **args)
            assert other["admitted"] is (key in ("C02", "C03", "C04", "D12", "D03"))
            assert other["reviewed_image"] is (key in ("C02", "C03", "C04", "D12", "D03"))


@pytest.mark.parametrize("change", ["application", "unrelated", "tagged", "merge"])
def test_c01_stage_excludes_unreviewed_sources_and_releases(change):
    stage = "f"*40
    def git(repo, command, *args):
        if command == "rev-list":
            return f"{stage} {'a'*40}" + (" " + "b"*40 if change == "merge" else "")
        if command == "merge-base":
            return "b"*40 if change == "unrelated" else contract.C01_SOURCE
        if command == "tag":
            return "v1.3.1" if change == "tagged" else ""
        assert command == "diff"
        if "--no-renames" in args:
            return firmware.ARTIFACT_RELATIVE_PATH
        if "FreeRTOS-interface" in args and change == "application":
            return "FreeRTOS-interface/dfu_update.py"
        return ""

    with pytest.raises(ValueError, match="source"):
        contract.check_inhibited_stage(None, stage, git, image=contract.C01_IMAGE)


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c01_does_not_accept_incomplete_grants(rig, pilot, monkeypatch):
    assert rig.execute()[0] == 0
    for field, value in (("c01", None), ("operator", None), ("pilot_candidates", [])):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **{field: value}))
    for wrong in ("", "bad", None, "C"*40):
        # An invalid pin is never enough to enable the lower service selector.
        monkeypatch.setattr(local, "C01_PARENT", wrong)
        assert not local.service_image_allowed(local.C01_IMAGE, c01=True)
        assert not local.inhibited_plan(rig.plan["candidate"], c01=True)["admitted"]
