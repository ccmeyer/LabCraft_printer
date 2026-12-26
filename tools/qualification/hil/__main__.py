"""Source-checkout CLI. There is deliberately no port, permit or live mode."""

import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import tempfile

from .cases import CASES
from .evidence import replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("preview", "simulate", "replay"):
        sub = modes.add_parser(mode)
        sub.add_argument("case", choices=sorted(CASES))
        if mode == "simulate":
            recorder = sub.add_mutually_exclusive_group()
            recorder.add_argument("--peaks", action="store_true", help="synthetic sustained timing review")
            recorder.add_argument("--pressure-v4", action="store_true", help="synthetic C03 or C04 shutdown capture")
        if mode == "replay":
            sub.add_argument("folder", type=Path)
    from . import dry
    for mode in ("preview-dry", "simulate-dry", "replay-dry"):
        sub = modes.add_parser(mode)
        sub.add_argument("case", choices=dry.PROFILES)
        if mode == "replay-dry":
            sub.add_argument("folder", type=Path)
    from .batch import PROFILES
    for mode in ("preview-session", "simulate-session"):
        modes.add_parser(mode).add_argument("profile", choices=PROFILES)
    modes.add_parser("replay-session").add_argument("folder", type=Path)
    water = modes.add_parser("replay-water96", help="check recorded Water96 credits against the saved experiment")
    water.add_argument("trace", type=Path)
    water.add_argument("experiment", type=Path)
    telemetry = modes.add_parser("replay-telemetry", help="summarize a saved Water96 telemetry recording")
    telemetry.add_argument("trace", type=Path)
    telemetry.add_argument("--session", required=True)
    telemetry.add_argument("--roundtrip", type=Path, help="compare Production MCU observations with the saved owner receipt")
    modes.add_parser("preview-qualification")
    modes.add_parser("simulate-qualification")
    modes.add_parser("replay-qualification").add_argument("folder", type=Path)
    from .exit_evidence import ORDER
    modes.add_parser("preview-v5")
    v5 = modes.add_parser("replay-v5")
    v5.add_argument("case", choices=ORDER)
    v5.add_argument("folder", type=Path)
    pair = modes.add_parser("compare-water96", help="Compare two saved M56 Windows roundtrip.json files")
    pair.add_argument("baseline", type=Path)
    pair.add_argument("checkpoints", type=Path)
    args = parser.parse_args()
    if args.mode == "compare-water96":
        from .water96_overhead import compare
        try:
            comparison = compare(args.baseline, args.checkpoints)
        except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
            parser.error(f"Water96 comparison unavailable: {exc}")
        print(json.dumps(comparison, indent=2, allow_nan=False))
        return 0
    if args.mode == "replay-telemetry":
        from .telemetry_report import MAX_BYTES, _unique, _reject_constant, summarize
        if not args.trace.is_file():
            parser.error("Expected a saved telemetry file")
        receipt = None
        if args.roundtrip is not None:
            try:
                if not args.roundtrip.is_file() or args.roundtrip.stat().st_size > MAX_BYTES:
                    raise ValueError
                record = json.loads(args.roundtrip.read_bytes(), object_pairs_hook=_unique, parse_constant=_reject_constant)
                receipt = record.get("remote_roundtrip", record)
                if not receipt["performance"]["sha256"]:
                    raise ValueError
            except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
                parser.error("Expected the original Water96 roundtrip with its telemetry digest")
        report = summarize(args.trace, session=args.session, roundtrip=receipt)
        print(json.dumps(report, indent=2, allow_nan=False))
        if receipt and report["mcu"]["coverage"] != "complete":
            return 1
        return 0 if report["coverage"] == "complete" else 1
    if args.mode == "replay-water96":
        from .water96_replay import replay_water96
        try:
            result = replay_water96(args.trace, args.experiment)
        except ValueError as exc:
            print(json.dumps(dict(status="failed", error=str(exc))))
            return 1
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    if args.mode in ("preview-v5", "replay-v5"):
        from . import candidate
        try:
            image = candidate.local_image()
            if args.mode == "preview-v5":
                result = candidate.preview(image)
            else:
                result = candidate.read(args.folder, image, args.case)
            print(json.dumps(result, indent=2, allow_nan=False))
        except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration, OverflowError,
                AttributeError, AssertionError) as exc:
            print(json.dumps(dict(status="failed", admitted=False, error=str(exc))))
            return 1
        return 0 if args.mode == "preview-v5" else 2
    if args.mode.endswith("-qualification"):
        from . import qualification
        if args.mode == "preview-qualification":
            print(json.dumps(qualification.preview(), indent=2))
            return 0
        if args.mode == "simulate-qualification":
            if not __debug__:
                parser.error("Python assertions disabled")
            from tests.fakes.diagnostic_qualification import simulate
            folder = Path(tempfile.mkdtemp(prefix="labcraft-hil-c01-c02-"))
            result = simulate(folder)
        else:
            folder = args.folder
            result = qualification.replay(folder)
        print(json.dumps(dict(result, folder=str(folder.resolve())), indent=2, allow_nan=False))
        return {"passed": 0, "review": 2, "failed": 1}[result["status"]]
    if args.mode.endswith("-session"):
        if not __debug__:
            parser.error("Python assertions disabled")
        if args.mode == "preview-session":
            from .batch import preview
            print(json.dumps(preview(args.profile), indent=2))
            return 0
        if args.mode == "simulate-session":
            from .batch_simulation import simulate_session
            result = simulate_session(args.profile)
        else:
            from .batch_evidence import replay_session
            result = replay_session(args.folder)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result["status"] == "passed" else 1
    is_dry = args.mode.endswith("-dry")
    if is_dry:
        if args.mode == "preview-dry":
            preview = dry.preview(args.case)
            if args.case == "D03":
                preview["review"] = [dry.DIRECT_EXIT_REVIEW]
            print(json.dumps(preview, indent=2))
            return 0
        from .dry_checks import replay as dry_replay
        case, replay_case = args.case, dry_replay
    else:
        case, replay_case = CASES[args.case], replay
    if args.mode == "preview":
        print(json.dumps(dict(revision=case.revision, **case.plan().preview()), indent=2))
        return 0
    if args.mode in ("simulate", "simulate-dry"):
        if not __debug__:
            parser.error("Python assertions disabled")
        from .simulation import simulate
        folder = Path(tempfile.mkdtemp(prefix="labcraft-hil-sim-"))
        try:
            with (folder / "application.txt").open("x", encoding="utf-8") as stream, redirect_stdout(stream):
                if is_dry:
                    from .simulation import simulate_dry
                    simulate_dry(case, folder)
                else:
                    simulate(case, folder, peaks=args.peaks, pressure_v4=args.pressure_v4)
        except Exception as exc:
            report = dict(case=args.case, revision=dry.preview(case)["revision"] if is_dry else case.revision,
                          source=dry.SOURCE if is_dry else "synthetic", authority="offline only",
                          status="failed", error=f"{type(exc).__name__} {exc}")
            if not is_dry and (folder / "incomplete.json").exists():
                report = replay_case(case, folder)
        else:
            report = replay_case(case, folder)
        with (folder / "report.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
    else:
        folder = args.folder
        report = replay_case(case, folder)
    report["folder"] = str(folder.resolve())
    print(json.dumps(report, indent=2, allow_nan=False))
    return {"passed": 0, "review": 2, "failed": 1}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
