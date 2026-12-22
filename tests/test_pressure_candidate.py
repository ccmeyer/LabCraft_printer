"""Exercise the v5 assessment with the actual fake UART collectors and dry sequences."""
import base64
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from tests.fakes.pressure_candidate import observations
from tests.fakes.pressure_exit import IMAGE
from tools import hil_pilot_contract as contract
from tools.qualification.hil import candidate, exit_evidence as v5


@pytest.fixture
def image(monkeypatch):
    monkeypatch.setattr(v5, "BUILD", (sha256(IMAGE).hexdigest(), contract.pilot_build_stamp(IMAGE)))
    return IMAGE


@pytest.fixture(scope="module")
def collect(tmp_path_factory, qapp):
    cache = {}

    def run(case):
        if case not in cache:
            cache[case] = observations(case, tmp_path_factory.mktemp(case.replace("+", "_")))
        return deepcopy(cache[case])

    return run


@pytest.mark.parametrize("case", v5.ORDER)
def test_review(image, collect, case, tmp_path):
    raw = collect(case)
    (tmp_path / "observations.json").write_text(json.dumps(raw))
    result = candidate.read(tmp_path, image, case)
    assert result == candidate.assess(image, **raw)
    assert result["status"] == "review" and not result["admitted"] and not result["physical_qualification"]
    assert result["assessment"]["recorder"]["version"] == 5
    if case in v5.EXIT:
        assert result["assessment"]["exit"]["sequence"] == v5.EXIT[case][0]
    if case == "D03":
        assert result["assessment"]["dwell"]["hold_ms"] >= 60000


def _replace(inputs, old, new):
    obs = inputs["item"]["observer"]
    raw = base64.b64decode(obs["log"])
    assert old in raw
    obs["log"] = base64.b64encode(raw.replace(old, new, 1)).decode()


def test_review_never_admits_or_inherits_prior_results(image):
    plan = candidate.preview(image)
    assert [row["case"] for row in plan["cases"]] == list(v5.ORDER)
    assert all(not row["admitted"] and "prior" not in row for row in plan["cases"])
    assert [row["after"] for row in plan["cases"]] == [None, *v5.ORDER[:-1]]
    assert [row["exit_sequence"] for row in plan["cases"]] == [None, None, 13, None, None, 9]
    assert [row.get("commands") for row in plan["cases"][2:]] == [15, 10, 28, 11]
    assert plan["cases"][-1]["hold_s"] == 60
    with pytest.raises(ValueError):
        candidate.preview(image + b"X")


@pytest.mark.parametrize("kw", [
    {}, dict(production_service=True), dict(c01=True, production_service=True), dict(c02=True),
    dict(app_scope="c03"), dict(app_scope="c04"), dict(app_scope="d12"), dict(app_scope="d03"), dict(pressure_trains=1),
])
def test_fifth_recorder_is_never_a_generic_candidate(kw):
    image = b"[Perf] %u begin v=5 id=%lu\0" + IMAGE
    release = b"Dec 20 2026 12:34:56\0"
    with pytest.raises(ValueError, match="v5"):
        contract.pilot_images(["a"*40], lambda _: image, release, single_candidate=True, **kw)


def test_digest_protects_ordinary_roundtrip_and_release(monkeypatch):
    monkeypatch.setattr(contract, "C01_PARENT", None)
    monkeypatch.setattr(contract, "C02_PARENT", None)
    monkeypatch.setattr(contract, "C03_PARENT", None)
    monkeypatch.setattr(contract, "C04_PARENT", None)
    monkeypatch.setattr(contract, "D12_PARENT", None)
    monkeypatch.setattr(contract, "D03_PARENT", None)
    image_hash = contract.EXIT_REVIEW_BUILD[0]
    assert contract.reserved_pair_image(image_hash)
    assert "v5" in contract.reserved_message(image_hash)
    assert not contract.performance_image(image_hash)
    assert not contract.service_image_allowed(image_hash)
    entry = dict(commit="a"*40, sha256=image_hash, build_stamp=contract.EXIT_REVIEW_BUILD[1])
    for scope in (dict(c01=True), dict(c02=True), *(dict(app_scope=k) for k in contract.APP_CASES)):
        assert not contract.qualification_plan(entry, **scope)["admitted"]
    monkeypatch.setattr(contract, "EXIT_REVIEW_BUILD", (sha256(IMAGE).hexdigest(), "test"))
    for development, release in ((IMAGE, b"Dec 20 2026 12:34:56\0"), (b"X", IMAGE)):
        with pytest.raises(ValueError, match="reserved"):
            contract.pilot_images(["a"*40], lambda _: development, release, single_candidate=True)


@pytest.mark.parametrize("case,old,new,why", [
    ("C01", b"arm n=0 us=0,0,0", b"arm n=1 us=3,3,3", "arm"),
    ("C01", b"updates n=50000", b"updates n=1", "inventory"),
    ("C01", b"updates n=50000", b"updates n=4294967296", "inventory"),
    ("C01", b"attempts=1,1 sent=1,1", b"attempts=400,400 sent=400,400", "inventory"),
    ("C03", b"arm n=2 us=3,3,3", b"arm n=0 us=0,0,0", "arm"),
    ("D03", b"arm n=2 us=3,3,3", b"arm n=0 us=0,0,0", "arm"),
    ("D03", b"observed=2550", b"observed=561", "Impossible reset travel"),
    ("D03", b"boot=75", b"boot=74", "invalid pressure"),
    ("D03", b"waits=50", b"waits=49", "invalid pressure"),
    ("C04", b"done=400", b"done=399", ".*"),
])
def test_contradiction_is_not_review(image, collect, case, old, new, why):
    inputs = collect(case)
    _replace(inputs, old, new)
    with pytest.raises(ValueError, match=why):
        candidate.assess(image, **inputs)


def test_matched_short_train_keeps_raw_rejection(image, tmp_path):
    inputs = observations("C02", tmp_path, spike=True)
    result = candidate.assess(image, **inputs)
    assert result["assessment"]["details"]["vent_spike"]
    assert result["assessment"]["original_rejection"]["sha256"] == result["sha256"]
    assert result["status"] == "review"
    inputs["work"]["train"]["results"][4]["metrics"]["start_us"] += 1000
    with pytest.raises(ValueError):
        candidate.assess(image, **inputs)


@pytest.mark.parametrize("change", ["baseline", "entry", "witness", "other", "diagnostics", "late", "drain",
                                    "claim", "control", "pressure", "position", "status", "dwell"])
def test_evidence_comes_from_one_case(image, collect, change):
    inputs = collect("D03")
    item, work = inputs["item"], inputs["work"]
    observer = item["observer"]
    if change == "baseline":
        inputs["baseline"]["sha256"] = "a"*64
    elif change in ("entry", "witness"):
        item[change]["sha256"] = "a"*64
    elif change == "other":
        item["observer"] = collect("C03")["item"]["observer"]
    elif change == "diagnostics":
        observer["diagnostics"] = ""
    elif change == "late":
        observer["closed"] = 1.1
    elif change == "drain":
        item["drain_s"] = 1
    elif change == "claim":
        work["exit"] = {"source": "synthetic-d03-exit-v2"}
    else:
        events = work["events"]
        if change == "control":
            e = next(e for e in events if e["kind"] == "tx" and e["seq"] == 8)
            e["command"][1] = 5000
        elif change == "pressure":
            e = next(e for e in events if "Pressure_R" in e and e["Current_command"] == 9)
            e["Tar_refuel"] = 2075
        elif change == "position":
            e = next(e for e in events if "P" in e and e["Current_command"] == 9 and e["R"] == 500)
            e["R"] = 340
        elif change == "status":
            events[0]["session"] += 1
        else:
            e = [e for e in events if e["case"] == "vacuum" and "Pressure_R" in e][100]
            e["Pressure_R"] = 1638
    with pytest.raises(ValueError):
        candidate.assess(image, **inputs)


def test_individually_valid_but_unrelated_exit(image, collect):
    from tests.fakes.pressure_exit import capture, terminal

    inputs = collect("D03")
    e = inputs["work"]["events"]
    session = e[0]["session"]
    sent = [sum(x["kind"] == "status" and field in x for x in e) for field in ("cmd_depth", "P")]
    ids = [11, e[0]["seq"], 12]
    tx = next(x for x in e if x["kind"] == "tx" and x["seq"] == 9)
    request = (tx["at_ns"] - e[0]["at_ns"]) // 10**6

    def mismatched(identity, name):
        for line in terminal(identity, name):
            yield line.replace("session=101 ", f"session={session} ").replace("ms=60500 ", f"ms={request} ")

    raw = capture("D03", ids=ids, sent=sent, emit=mismatched, duration_ms=67460)
    parsed = v5.review(raw, case="D03", image=image, boot=75, runs=ids, regulator_session=session)
    assert parsed["sessions"][1]["vacuum_exit"]["published_ms"] == 1561
    inputs["item"]["observer"]["log"] = base64.b64encode(raw).decode()
    with pytest.raises(ValueError, match="Unexpected regulation|after recorded publication"):
        candidate.assess(image, **inputs)


@pytest.mark.parametrize("changed", ["merge-base", "diff", "ls-files"])
def test_source_binding_rejects_divergence(image, tmp_path, monkeypatch, changed):
    from types import SimpleNamespace

    def git(args, **kwargs):
        assert args[0] == "git" and args[1] in {"merge-base", "diff", "ls-files"}
        if args[1] == changed:
            return SimpleNamespace(returncode=int(changed == "merge-base"), stdout=b"firmware/changed")
        return SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(candidate.subprocess, "run", git)
    with pytest.raises(ValueError, match="source|Changed firmware"):
        candidate.local_image()


def _clocks(rate=1.008):
    # Twenty seconds of matching status messages. The app and MCU use
    # distinct time origins and the recorder timer wraps during the run.
    start = 50_000_000_000
    origin = 0xff000000
    events = [dict(kind="tx_HELLO", at_ns=start), dict(kind="HELLO_ACK", at_ns=start+10_000_000)]
    events += [dict(kind="status", at_ns=start+i*50_000_000, Last_retired=0) for i in range(1, 402)]
    events.extend([dict(kind="tx_GOODBYE", at_ns=start+21_000_000_000),
                   dict(kind="BYE_DONE", at_ns=start+21_510_000_000)])
    timer = lambda us: (origin + round(us*rate)) & v5.MASK
    shutdown = dict(origin_us=origin, ports=[dict(open_us=timer(21_001_000)), dict(close_us=timer(21_501_000))])
    return events, dict(shutdown=shutdown, vacuum_exit=None,
                        intervals=dict(statusGap=dict(n=400, mean_us=int(50000*rate))))


@pytest.mark.parametrize("rate", [1, 1.008, 1.0096, 0.991])
def test_one_independent_rate_for_vent_and_exit(rate):
    events, middle = _clocks(rate)
    original = deepcopy(events)
    actual, lo, hi = candidate._app_clock(events, middle, "C04")
    assert lo <= hi and actual == pytest.approx(rate, abs=0.00002)
    assert candidate._app_clock(events, middle, "D01+D02")[0] == actual
    assert candidate._app_clock(events, middle, "D03")[0] == actual
    assert events == original
    events.insert(202, dict(kind="tx", seq=13, at_ns=events[0]["at_ns"]+10_000_000_000))
    for e in events[203:]:
        if e["kind"] == "status" and e["at_ns"] >= events[0]["at_ns"] + 12_050_000_000:
            e["Last_retired"] = 13
    middle["vacuum_exit"] = dict(sequence=13, request_ms=round(10002*rate), published_ms=round(2000*rate))
    assert candidate._app_clock(events, middle, "C03")[0] == actual
    middle["vacuum_exit"]["published_ms"] += 120
    with pytest.raises(ValueError, match="clocks disagree"):
        candidate._app_clock(events, middle, "C03")


@pytest.mark.parametrize("fault", ["rate", "wrong-span", "short", "missing", "early", "late", "other"])
def test_cross_clock_comparison_cannot_fit_arbitrary_evidence(fault):
    events, middle = _clocks(1.025 if fault == "rate" else 1.008)
    if fault == "wrong-span":
        middle["intervals"]["statusGap"]["mean_us"] = 50000
    elif fault == "short":
        del events[100:-2]
        middle["intervals"]["statusGap"]["n"] = 97
    elif fault == "missing":
        del events[10]
    elif fault == "early":
        middle["shutdown"]["ports"][0]["open_us"] -= 40_000
    elif fault == "late":
        middle["shutdown"]["ports"][1]["close_us"] += 40_000
    with pytest.raises(ValueError, match="clock|status span"):
        candidate._app_clock(events, middle, "unknown" if fault == "other" else "C04")


def test_offline_cli(image, collect, tmp_path, monkeypatch, capsys):
    from tools.qualification.hil import __main__ as cli

    # A new firmware commit or a concurrent build in the main worktree
    # must not decide whether this fixed diagnostic fixture is replayable.
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    (tmp_path / "firmware").mkdir()
    source = tmp_path / "firmware" / "source.cpp"
    source.write_text("// synthetic pinned source")
    git("add", "--", "firmware/source.cpp")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "--no-gpg-sign", "-qm", "offline test fixture")
    monkeypatch.setattr(candidate, "ROOT", tmp_path)
    monkeypatch.setattr(contract, "EXIT_REVIEW_SOURCE", git("rev-parse", "HEAD"))
    binary = tmp_path / "image.bin"
    binary.write_bytes(image)
    monkeypatch.setattr(candidate, "IMAGE", binary)
    monkeypatch.setattr("sys.argv", ["hil", "preview-v5"])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["admitted"] is False
    inputs = collect("C01")
    target = tmp_path / "observations.json"
    target.write_text(json.dumps(inputs))
    monkeypatch.setattr("sys.argv", ["hil", "replay-v5", "C01", str(tmp_path)])
    assert cli.main() == 2
    assert json.loads(capsys.readouterr().out)["physical_qualification"] is False
    target.write_text('{"case":"C01","case":"C02"}')
    assert cli.main() == 1
    assert "Duplicate" in json.loads(capsys.readouterr().out)["error"]
    source.write_text("// different firmware")
    monkeypatch.setattr("sys.argv", ["hil", "preview-v5"])
    assert cli.main() == 1
    assert "Changed firmware" in json.loads(capsys.readouterr().out)["error"]
