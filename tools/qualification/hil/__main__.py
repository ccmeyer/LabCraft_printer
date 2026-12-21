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
    from .batch import PROFILES
    for mode in ("preview-session", "simulate-session"):
        modes.add_parser(mode).add_argument("profile", choices=PROFILES)
    modes.add_parser("replay-session").add_argument("folder", type=Path)
    modes.add_parser("preview-qualification")
    modes.add_parser("simulate-qualification")
    modes.add_parser("replay-qualification").add_argument("folder", type=Path)
    args = parser.parse_args()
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
    case = CASES[args.case]
    if args.mode == "preview":
        print(json.dumps(dict(revision=case.revision, **case.plan().preview()), indent=2))
        return 0
    if args.mode == "simulate":
        if not __debug__:
            parser.error("Python assertions disabled")
        from .simulation import simulate
        folder = Path(tempfile.mkdtemp(prefix="labcraft-hil-sim-"))
        try:
            with (folder / "application.txt").open("x", encoding="utf-8") as stream, redirect_stdout(stream):
                simulate(case, folder, peaks=args.peaks, pressure_v4=args.pressure_v4)
        except Exception as exc:
            report = dict(case=case.name, revision=case.revision, source="synthetic", authority="offline only",
                          status="failed", error=f"{type(exc).__name__} {exc}")
        else:
            report = replay(case, folder)
        with (folder / "report.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
    else:
        folder = args.folder
        report = replay(case, folder)
    report["folder"] = str(folder.resolve())
    print(json.dumps(report, indent=2, allow_nan=False))
    return {"passed": 0, "review": 2, "failed": 1}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
