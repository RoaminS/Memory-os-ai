#!/usr/bin/env python3
"""4.2.0, replay R1: acquire the Granite snapshot of H2 into a DEDICATED hub cache (v4/bench/e2e/r1_acquire.py).

    python3.11 -I -B scripts/acquire_granite_r1.py --cache-root <dedicated, existing directory>            # plan only
    python3.11 -I -B scripts/acquire_granite_r1.py --cache-root <...> --romain-download-go "<dated GO>"   # download

Without --romain-download-go nothing touches the network: the plan is printed. With it, each file of the frozen
revision is downloaded once and must have exactly the SHA-256 recorded in the H2 freeze v3
(v4/bench/e2e/r1_granite_snapshot_v1.json); the snapshot is moved into place only when all of them match. The cache
root must be outside production (never the shared ~/.cache/huggingface).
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
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument("--romain-download-go", help="Romain's dated download GO, verbatim; never inferred")
    args = parser.parse_args(argv)
    try:
        if not args.romain_download_go:
            print(json.dumps({"plan_only": True, **r1_acquire.plan_granite(args.cache_root.resolve())}, indent=2))
            return 0
        ensure_priority(Limits())
        print(json.dumps(r1_acquire.acquire_granite(args.cache_root, args.romain_download_go), indent=2,
                         sort_keys=True))
        return 0
    except (ValueError, OSError, ResourceStop) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
