"""Offline Water96 pairing. Stub the individual evidence decoders at their boundaries."""
from hashlib import sha256
import json
import sys

import pytest

from tools.qualification.hil import water96_overhead as overhead


def seal(remote):
    remote["report_sha256"] = overhead.hil_report_sha256({k: v for k, v in remote.items() if k != "bench_exit"})


@pytest.fixture
def pair(tmp_path, monkeypatch):
    captures = {}
    image = overhead.snapshots.M56_IMAGE
    revision = "a" * 40
    release = overhead.contract.INHIBITED_RELEASE
    digest = sha256(b"safe").hexdigest()
    monkeypatch.setattr(overhead.contract, "check_array_receipt", lambda trial: None)
    monkeypatch.setattr(overhead, "replay_water96", lambda path, *a, **kw: json.loads(path.read_bytes()))
    monkeypatch.setattr(overhead, "summarize", lambda path, **kw: captures[path.parent.parent.name])

    def require_checkpoints(summary):
        if summary["diagnostics"]["coverage"] != "complete":
            raise ValueError("Missing checkpoints")
        return [dict(stage=stage, overhead=dict(copy_us=4), review=["stack"])
                for stage in overhead.snapshots.ARRAY_STAGES]

    monkeypatch.setattr(overhead.snapshots, "require_checkpoints", require_checkpoints, raising=False)

    def recording(mode, attempts):
        root = tmp_path / mode
        folder = root / "operator-print"
        folder.mkdir(parents=True)
        stages = []
        for role, artifact in (("candidate-1", image), ("released-restore", release)):
            (root / role).mkdir()
            (root / role / "safe-report.json").write_bytes(b"safe")
            stages.append(dict(role=role, artifact_sha256=artifact, status="passed",
                               collector_evidence=dict(run_id=10, sha256=digest),
                               safe_validation=dict(profile="SAFE", status="passed", result_count=30,
                                                    run_id=10, report_sha256=digest)))
        stages[0].update(source_commit=revision, live_build_stamp=overhead.snapshots.M56_STAMP)
        replay = dict(experiment="Water96-2", trace_sha256=mode, credits=96, paused_credits=48,
                      frequency_hz=20, total_droplets=960)
        (folder / "water96.jsonl").write_text(json.dumps(replay))
        fixture = {name + ".json": digest for name in ("Locations", "Plates", "Settings", "Obstacles", "RegulatorProfiles")}
        trial = dict(array_diagnostics=mode, status="passed", water96=replay, store_id="store",
                     elapsed_ms=2000 + attempts, fixture_sha256=fixture,
                     steps=[dict(stage=name, boottime_s=i) for i, name in enumerate(overhead.contract.ARRAY_STEPS)])
        common = dict(transaction_id=mode, action="attended-array", schema_version=1, status="passed")
        remote = dict(**common, schema_name="labcraft.pi_development_firmware_remote_roundtrip",
                      operator_array=trial, windows_transaction_id=mode, stages=stages,
                      performance=dict(sha256=digest, array_diagnostics=mode),
                      final_evidence_verified=True, final_firmware_role="released",
                      firmware_state_after=dict(sha256=digest),
                      bench_exit=dict(result=dict(restored=True, released_state_sha256=digest)),
                      preflight=dict(development_worktree=dict(head=revision), development_artifact_sha256=image,
                                     released_artifact_sha256=release, released_tag="v1.3.1",
                                     released_tag_commit=overhead.contract.INHIBITED_TAG_COMMIT),
                      postflight=dict(development_worktree=dict(head=revision)))
        seal(remote)
        final = dict(role="released", valid=True, production_ready=True, sha256=digest)
        candidate = dict(commit=revision, sha256=image, build_stamp=overhead.snapshots.M56_STAMP)
        report = dict(**common, schema_name="labcraft.pi_development_firmware_roundtrip",
                      array_diagnostics=mode, remote_roundtrip=remote, attended_array_id=mode,
                      local=dict(head=revision, clean=True), pilot_candidates=[candidate],
                      pre_invariant_sha256=digest, post_invariant_sha256=digest, postflight_pi=dict(firmware_state=final))
        path = root / "roundtrip.json"
        path.write_text(json.dumps(report))
        timing = dict(median=3, p95=4, max=5)
        dispense = dict(sent_to_completed_ms=dict(timing, count=96))
        mcu = dict(coverage="complete", image=image, review=["memory"], comparison=dict(imaging_pairs=attempts),
                   measured=dict(elapsed_ms=100, minimum_heap_bytes=16000), maxima_us=dict(dispatch=4))
        captures[mode] = dict(array_diagnostics=mode, coverage="complete", sha256=digest, mcu=mcu,
                              imaging=dict(attempts=attempts), commands=dict(by_type=dict(DISPENSE=dispense)),
                              status=dict(gaps_ms=timing), credits=dict(credit_interval_ms=dict(timing, count=95)))
        if mode == "checkpoints":
            captures[mode]["diagnostics"] = dict(coverage="complete")
        return path

    return recording("passive", 100), recording("checkpoints", 103), captures


def test_pair_preserves_review_and_reports_calibration_separately(pair):
    baseline, checkpoints, _ = pair
    result = overhead.compare(baseline, checkpoints)
    assert result["delta"]["imaging_pairs"] == result["delta"]["operator_ms"] == 3
    assert result["delta"]["print_ms"] == 0
    assert result["baseline"]["review"] == ["memory"]
    assert not result["baseline"]["stages"]
    assert result["checkpoints"]["stages"][-1] == dict(stage="parked", overhead=dict(copy_us=4), review=["stack"])
    assert not result["physical_qualification"]


@pytest.mark.parametrize("change,reason", [
    (lambda r: r.pop("array_diagnostics"), "explicit passive"),
    (lambda r: r["remote_roundtrip"]["performance"].update(array_diagnostics="checkpoints"), "explicit passive"),
    (lambda r: r["remote_roundtrip"].update(final_evidence_verified=False), "restoration"),
    (lambda r: r["remote_roundtrip"]["operator_array"].update(store_id="other"), "fixture"),
    (lambda r: r["remote_roundtrip"]["operator_array"]["water96"].update(trace_sha256="other"), "replay"),
    (lambda r: r["remote_roundtrip"]["performance"].update(sha256="other"), "telemetry"),
    (lambda r: r["remote_roundtrip"]["preflight"]["development_worktree"].update(head="b" * 40), "revision"),
    (lambda r: r["remote_roundtrip"]["stages"][0].update(source_commit="b" * 40), "revision"),
    (lambda r: r["remote_roundtrip"]["preflight"].update(released_tag_commit="b" * 40), "released"),
])
def test_refuse_mismatched_receipt(pair, change, reason):
    baseline, checkpoints, _ = pair
    report = json.loads(baseline.read_bytes())
    change(report)
    seal(report["remote_roundtrip"])
    baseline.write_text(json.dumps(report))
    with pytest.raises(ValueError, match=reason):
        overhead.compare(baseline, checkpoints)


def test_refuse_changed_timing_under_original_digest(pair):
    baseline, checkpoints, _ = pair
    report = json.loads(baseline.read_bytes())
    report["remote_roundtrip"]["operator_array"]["elapsed_ms"] += 100
    baseline.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="digest mismatch"):
        overhead.compare(baseline, checkpoints)


def test_cli_outputs_deltas_only_for_matched_pair(pair, monkeypatch, capsys):
    from tools.qualification.hil import __main__ as cli

    baseline, checkpoints, _ = pair
    monkeypatch.setattr(sys, "argv", ["hil", "compare-water96", str(baseline), str(checkpoints)])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["delta"]["imaging_attempts"] == 3
    monkeypatch.setattr(sys, "argv", ["hil", "compare-water96", str(checkpoints), str(baseline)])
    with pytest.raises(SystemExit) as failure:
        cli.main()
    output = capsys.readouterr()
    assert failure.value.code != 0 and not output.out and "explicit passive" in output.err


def test_refuse_corrupt_restoration_record(pair):
    baseline, checkpoints, _ = pair
    (checkpoints.parent / "released-restore" / "safe-report.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SAFE evidence"):
        overhead.compare(baseline, checkpoints)


def test_no_passive_diagnostics_or_partial_checkpoint_fallback(pair):
    baseline, checkpoints, captures = pair
    captures["passive"]["diagnostics"] = {}
    with pytest.raises(ValueError, match="Unexpected diagnostic"):
        overhead.compare(baseline, checkpoints)
    del captures["passive"]["diagnostics"]
    captures["checkpoints"]["diagnostics"]["coverage"] = "partial"
    with pytest.raises(ValueError, match="Missing checkpoints"):
        overhead.compare(baseline, checkpoints)
