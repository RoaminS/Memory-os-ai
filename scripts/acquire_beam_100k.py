#!/usr/bin/env python3
"""4.2.0, replay R1: acquire BEAM 100K, pinned and verified (v4/bench/e2e/r1_acquire.py).

    python3.11 -I -B scripts/acquire_beam_100k.py --data-dir <dedicated, absent directory>            # plan only
    python3.11 -I -B scripts/acquire_beam_100k.py --data-dir <...> --romain-download-go "<dated GO>"   # download

Without --romain-download-go nothing touches the network: the plan is printed. With it, the frozen revision is listed,
the parquet with the frozen SHA-256 is downloaded and converted (pyarrow 23.0.0 required), and the result is moved
to the destination only if the JSONL is exactly the frozen corpus (613b85b9…). The destination must be absent and
outside production; the resource thresholds are checked before and during the download.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v4"))
from bench.e2e import r1_acquire  # noqa: E402
from bench.e2e.guard import Limits, ResourceStop, ensure_priority  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--romain-download-go", help="Romain's dated download GO, verbatim; never inferred")
    args = parser.parse_args(argv)
    try:
        if not args.romain_download_go:
            print(json.dumps({"plan_only": True, **r1_acquire.plan_beam(args.data_dir.resolve())}, indent=2))
            return 0
        ensure_priority(Limits())
        print(json.dumps(r1_acquire.acquire_beam(args.data_dir, args.romain_download_go), indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError, ResourceStop) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
