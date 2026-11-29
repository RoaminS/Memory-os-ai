#!/usr/bin/env python3
"""4.2.0, replay R1: build the DEDICATED runtime, offline, from the frozen semantic pylock (v4/bench/e2e/r1_runtime.py).

    python3.11 -I -B scripts/build_r1_runtime.py --venv <absent dir> --pylock <pylock> --wheelhouse <dir> \
        --python <CPython 3.11> --uv <uv>                                     # plan only
    ... --romain-build-go "<dated GO>"                                        # build

Without --romain-build-go nothing is written: the plan is printed. With it: the pylock SHA-256 and every wheel are
verified, uv installs offline with hashes and no dependency resolution, and the venv must hold exactly the locked
distributions. Nothing is downloaded. Every path must be outside production. The output ends with
``record_to_review``: the runtime is admitted by scripts/run_beam_h2.sh only once that record is reviewed and
committed as v4/bench/e2e/r1_runtimes/<name>.json (reviewed_by filled).
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v4"))
from bench.e2e import r1_runtime  # noqa: E402
from bench.e2e.guard import Limits, ResourceStop, ensure_priority  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for name in ("--venv", "--pylock", "--wheelhouse", "--python", "--uv"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--romain-build-go", help="Romain's dated build GO, verbatim; never inferred")
    args = parser.parse_args(argv)
    try:
        if not args.romain_build_go:
            print(json.dumps({"plan_only": True, **r1_runtime.plan(args.venv, args.pylock, args.wheelhouse,
                                                                   args.python)}, indent=2))
            return 0
        ensure_priority(Limits())
        print(json.dumps(r1_runtime.build(args.venv, args.pylock, args.wheelhouse, args.python, args.uv,
                                          args.romain_build_go), indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError, ResourceStop) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
