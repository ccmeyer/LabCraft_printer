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
            sub.add_argument("--peaks", action="store_true", help="synthetic sustained timing review")
        if mode == "replay":
            sub.add_argument("folder", type=Path)
    args = parser.parse_args()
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
                simulate(case, folder, peaks=args.peaks)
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
