"""Read-only HIL-5C audit of the source checkout and optional saved evidence."""

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re

from ... import firmware_safe_hil as safe
from ..manifest import load_manifest
from .cases import CASES
from .evidence import replay, _unique
from .factory import inspect_full

ROOT = Path(__file__).resolve().parents[3]


def _registry(source):
    """Follow both sides of the current flat build guards. Reject unknown directives."""
    custom = re.search(r"kPressureTraceCustomTestId = (\d+)u;", source).group(1)
    table, end, _ = source.split(" kDiagnosticTests[] = {", 1)[1].partition("};")
    if not end:
        raise ValueError("Truncated diagnostic registry")
    developer = False
    result = {}
    for line in map(str.strip, table.splitlines()):
        if not line:
            continue
        if line == "#if !LC_PRODUCTION_DIAGNOSTICS" and not developer:
            developer = True
            continue
        if line == "#endif" and developer:
            developer = False
            continue
        row = re.fullmatch(r'\{(\d+)u, "([^"]+)", "([^"]+)", "(SAFE|FULL)", "[^"]+"\},?',
                           line.replace("kPressureTraceCustomTestId", custom + "u"))
        if not row or int(row[1]) in result:
            raise ValueError(f"Unexpected diagnostic descriptor or build guard: {line}")
        result[int(row[1])] = (*row.groups()[1:], "Developer only" if developer else "Shared")
    if developer or not result:
        raise ValueError("Incomplete diagnostic registry")
    return result


def inventory(root=ROOT):
    live = _registry((root / "firmware/Core/Src/Diagnostics.cpp").read_text(encoding="utf-8"))
    users = defaultdict(set)
    manifests = Counter()
    for path in (root / "tools/qualification/manifests").glob("*.json"):
        manifest = load_manifest(path)
        manifests[manifest.lifecycle] += 1
        if manifest.lifecycle == "active":
            for number in manifest.expected_test_ids:
                users[number].add(manifest.manifest_id)
    with (root / "docs/hil_1_inventory.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if (len(rows) != len(live) or {int(r["id"]) for r in rows} != live.keys()
            or (set(users) | safe.EXPECTED_TEST_IDS) - live.keys()):
        raise ValueError("Registry, SAFE or manifest IDs differ from HIL-1")
    for row in rows:
        number = int(row["id"])
        role = ("Checked" if number in safe.SAFE_TEST_IDS else
                "Gated" if number in safe.GATED_ACTUATION_METRICS else "Outside")
        if (live[number] != tuple(row[key] for key in ("name", "family", "registry_mode", "build"))
                or role != row["plain_safe"]
                or set(filter(None, row["active_expected_ids_in"].split(" | "))) != users[number]):
            raise ValueError(f"Refresh HIL-1 before using the comparison for {number}")
    return dict(descriptors=len(rows), manifests=manifests, active_ids=sum(bool(v) for v in users.values()),
                build=Counter(r["build"] for r in rows), safe=Counter(r["plain_safe"] for r in rows),
                assessment=Counter(r["disposition"] for r in rows),
                comparison_candidates=[int(r["id"]) for r in rows if r["disposition"] == "Python"])


def _train(folder):
    result = replay(CASES["sustained"], folder)
    if result["status"] not in ("passed", "review") or result["source"] != "archived":
        raise ValueError(result.get("error", "Expected a verified attended 200-pair capture"))
    raw = (folder / "pressure-performance.log").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if result["inputs"]["pressure-performance.log"] != digest:
        raise ValueError("Recorder changed after validation")
    # verify() checked the full three-generation log. Only generation 2 covers the train.
    workload = raw.decode("ascii").split(" generation=2 ms=", 1)[1].split(" generation=2 flags=", 1)[0]
    holds = re.findall(r"port=[01] rejects=0 starts=200 holds=([\d,]+)", workload)
    bins, = re.findall(r" phase n=399 us=[\d,]+ bins=([\d,]+)", workload)
    histogram = list(map(int, bins.split(",")))
    perf = result["observed"]["perf"]
    if (len(holds) != 2 or any(histogram[:4]) or bool(histogram[-1]) != (perf["adjacent"]["max_us"] > 50000)):
        raise ValueError("Inconsistent train counters")
    reasons = "invalid stale safety inactive vent settling pressure".split()
    polls = [dict(zip(reasons, map(int, row.split(",")), strict=True)) for row in holds]
    original = result.get("original_assessment", {})
    return dict(run=result["transaction"], image=result["image"], plan=result["plan_sha256"],
                recorder_sha256=digest, original=original.get("status", result["original"]),
                original_review=original.get("review", []),
                status=result["status"], review=result["review"], intervals=perf, peaks_us=result["peaks_us"],
                over_50_ms=histogram[-1], gaps_over_75_ms=result.get("peak_windows", {}).get("adjacent", {}).get("over"),
                print_polls=polls[0], refuel_polls=polls[1],
                estimated_pairs_per_s=500000 / perf["adjacent"]["mean_us"])


def compare_trains(reference, candidate):
    old, new = _train(reference), _train(candidate)
    if (old["run"] == new["run"] or old["recorder_sha256"] == new["recorder_sha256"]
            or old["image"] != new["image"] or old["plan"] != new["plan"]):
        raise ValueError("Expected distinct, matched recorder runs")
    return dict(reference=old, candidate=new,
                rate_change_percent=100 * (new["estimated_pairs_per_s"] / old["estimated_pairs_per_s"] - 1),
                longest_gap_cause=None, gaps_over_75_ms=new["gaps_over_75_ms"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trains", nargs=2, type=Path, metavar=("REFERENCE", "CANDIDATE"))
    parser.add_argument("--full", type=Path, action="append", default=[], help="One original FULL self-test JSON")
    args = parser.parse_args()
    report = dict(scope="offline comparison only", retirement_approved=[], full=[])
    try:
        report["inventory"] = inventory()
        if args.trains:
            report["trains"] = compare_trains(*args.trains)
        for path in args.full:
            data = path.read_bytes()
            item = inspect_full(json.loads(data, object_pairs_hook=_unique))
            if any(other["run_id"] == item["run_id"] for other in report["full"]):
                raise ValueError("Repeated FULL run identity")
            report["full"].append(dict(item, sha256=hashlib.sha256(data).hexdigest()))
        review = args.trains and any("review" in (run["original"], run["status"])
                                     for run in (report["trains"]["reference"], report["trains"]["candidate"]))
        if any(r["failures"] for r in report["full"]):
            report["status"] = "failed"
        else:
            report["status"] = "review" if review or any(r["review"] for r in report["full"]) else "compared"
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, AssertionError) as exc:
        report.update(status="invalid", error=str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return {"compared": 0, "invalid": 1, "failed": 1, "review": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
