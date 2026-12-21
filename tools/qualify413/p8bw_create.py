#!/usr/bin/env python3
"""4.3.0, W7 (contract 4.3.0 D18): the Linux half of P8-B-W, on a disposable GitHub-hosted runner, stdlib only.

The PUBLISHED 4.4.1 wheel is downloaded from PyPI by pip (``--no-deps``, binary only) and admitted only if its SHA-256
is the one recorded at the 4.4.1 qualification (``P8BW_WHEEL_441``: P2 build = PyPI digest); it is installed by the
README's manual route (``python -m venv`` of the CPython of uv, the wheel without dependencies, then its own lexical
lock through ``memory-os-constraints lexical``, ``pip check``); ``p8bw_worker.py create`` makes the synthetic store.
The store, the worker's report and this tool's report are written to ``--output`` with a ``SHA256SUMS`` over every
file: the artifact is handed to the Windows job BY THESE DIGESTS (``windows_cell.py`` refuses any other byte).

    python -B tools/qualify413/p8bw_create.py --cpython 3.11.18 --output p8bw-store
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
P8BW_WHEEL_441 = {"filename": "memory_os_ai-4.4.1-py3-none-any.whl", "version": "4.4.1",
                  "sha256": "40e8964ad5269287da735344ce4125277b3ef4fd307ec29ac2a872d9141e77bb"}
STORE_DIR = "store"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sums_text(root: Path) -> str:
    """``sha256sum`` lines over every regular file under ``root`` (POSIX relative paths, sorted), SHA256SUMS excluded."""
    lines = [f"{sha256(path)}  {path.relative_to(root).as_posix()}" for path in sorted(root.rglob("*"))
             if path.is_file() and not path.is_symlink() and path.name != "SHA256SUMS"]
    return "\n".join(lines) + "\n"


def run(argv, log: Path, **kwargs):
    with open(log, "ab") as stream:
        done = subprocess.run([str(a) for a in argv], stdout=stream, stderr=subprocess.STDOUT, **kwargs)
    if done.returncode:
        raise SystemExit(f"{argv[0]} failed ({done.returncode}): see {log}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cpython", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if not sys.platform.startswith("linux"):
        print("refused: the 4.4.1 store is made on a Linux runner (D18, kept: in 4.3.0 the base 4.2.0 refused Windows)", file=sys.stderr)
        return 2
    out = args.output.resolve()
    work = Path(os.environ.get("RUNNER_TEMP", "/tmp")).resolve() / "p8bw-create"
    if out.exists() or work.exists():
        print("refused: fresh output and work directory required", file=sys.stderr)
        return 2
    out.mkdir(parents=True)
    work.mkdir(parents=True, mode=0o700)
    log = out / "create.log"
    uv = shutil.which("uv")
    env = {**os.environ, "UV_NO_CONFIG": "1"}
    run([uv, "python", "install", args.cpython], log, env=env, timeout=900)
    python = subprocess.run([uv, "python", "find", args.cpython], capture_output=True, text=True, env=env,
                            check=True).stdout.strip().splitlines()[-1]
    venv = work / "venv441"
    run([python, "-I", "-m", "venv", venv], log, timeout=300)
    vpy = venv / "bin/python"
    pip_env = {**os.environ, "PIP_CONFIG_FILE": os.devnull, "PIP_NO_CACHE_DIR": "1"}
    pip = [vpy, "-I", "-m", "pip", "--disable-pip-version-check", "--no-input"]
    download = work / "download"
    run([*pip, "download", "--no-deps", "--only-binary", ":all:", "-d", download,
         f"memory-os-ai=={P8BW_WHEEL_441['version']}"], log, env=pip_env, timeout=600)
    files = sorted(download.iterdir())
    report = {"format": "qualify430-p8bw-store-v1", "tool": "tools/qualify413/p8bw_create.py",
              "commit": os.environ.get("GITHUB_SHA"), "run_id": os.environ.get("GITHUB_RUN_ID"),
              "expected_wheel": P8BW_WHEEL_441, "downloaded": {p.name: sha256(p) for p in files}, "ok": False}
    if [p.name for p in files] != [P8BW_WHEEL_441["filename"]] or sha256(files[0]) != P8BW_WHEEL_441["sha256"]:
        report["error"] = "the downloaded wheel is not the published 4.4.1 wheel (name or SHA-256)"
    else:
        wheel = files[0]
        run([*pip, "install", "--no-deps", "--only-binary", ":all:", wheel], log, env=pip_env, timeout=600)
        located = subprocess.run([venv / "bin/memory-os-constraints", "lexical"], capture_output=True, text=True,
                                 check=True).stdout.strip().splitlines()[-1]
        report["constraints"] = {"path": located, "sha256": sha256(Path(located))}
        run([*pip, "install", "--only-binary", ":all:", "-c", located, f"{wheel}[ops,brief]"], log, env=pip_env,
            timeout=900)
        run([vpy, "-I", "-m", "pip", "check"], log, env=pip_env, timeout=120)
        facts = subprocess.run([vpy, "-I", "-c", "import json, platform, sqlite3; print(json.dumps({'python': "
                                "platform.python_version(), 'sqlite': sqlite3.sqlite_version}))"],
                               capture_output=True, text=True, check=True).stdout
        report["interpreter"] = json.loads(facts)
        home = work / "home"
        home.mkdir()
        store = work / STORE_DIR
        worker_env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONOPTIMIZE": "0",
                      "MEMORY_V4_DIR": str(store), "MEMORY_V4_OPS_DIR": str(work / "ops"),
                      "MEMORY_V4_TOKEN_FILE": str(work / "never-a-real.token")}
        created = out / "create.json"
        done = subprocess.run([vpy, "-I", "-B", HERE / "p8bw_worker.py", "create", "--store", store,
                               "--output", created], env=worker_env, cwd=work, stdout=open(log, "ab"),
                              stderr=subprocess.STDOUT, timeout=900)
        worker = json.loads(created.read_text(encoding="utf-8"))
        report["worker_rc"] = done.returncode
        if done.returncode == 0 and worker.get("ok") and worker.get("version") == P8BW_WHEEL_441["version"]:
            shutil.copytree(store, out / STORE_DIR)
            report["store_files"] = sorted(p.name for p in (out / STORE_DIR).iterdir())
            report["ok"] = True
        else:
            report["error"] = f"the 4.4.1 worker failed: {worker.get('error')}"
    (out / "report.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (out / "SHA256SUMS").write_text(sums_text(out), encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("ok", "error", "store_files")}, indent=1).replace("#", "\\u0023"))     # no ``##[command]``
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
