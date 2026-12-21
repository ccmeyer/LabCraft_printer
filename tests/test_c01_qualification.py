"""C01 and C02 policy against the actual supervisors and simulated LC-001."""
from copy import deepcopy
import json
from uuid import uuid4

import pytest

from test_inhibited_pair import bench, contract, evidence, firmware, hil, local, pair, pilot, rig, runner


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c01_only_runs_once_and_never_issues_a_reset(rig, pilot, bench):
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
    assert evidence.verify_c01_close(remote, final)["boot"] == 21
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
    "proof-replaced", "reader-too-short", "truncate", "review", "release-failure",
    "worker-cleanup", "stale-release", "sticky-release",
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
        if fault in ("stale-release", "sticky-release"):
            assert "Stale release" in remote["failure"]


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
        ("sequence", plan["sequence"] + ["2149 FULL"]), ("admitted", 1), ("source", "f"*40),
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
    for change in ("reset", "extra", "lost", "state", "safe", "grant", "checksum", "option", "status"):
        remote = deepcopy(original)
        result = remote["production_service"]
        if change == "reset":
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
        with pytest.raises(ValueError):
            evidence.replay(remote, rig.plan, rig.key, remote["operator"], final)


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


@pytest.mark.parametrize("scope", ["c01", "c02"])
def test_main_policy_is_closed_before_any_connection(scope, monkeypatch, tmp_path):
    assert contract.C01_PARENT is None and contract.INHIBITED_PARENT is None
    head = firmware._git_text(firmware.REPO_ROOT, "rev-parse", "HEAD")
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("unexpected bench operation"))
    args = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), f"--{scope}-candidate", head,
            "--output-root", str(tmp_path)]
    assert runner.main([*args, "--execute", "--operator", "offline", "--expires-utc", "2099-01-01T12:00:00Z",
                        "--attended-confirmation", contract.C01_CONFIRMATION]) != 0
    assert not list(tmp_path.iterdir())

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
        contract.check_inhibited_stage(None, stage, git, c01=True)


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
