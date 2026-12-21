# Distribution qualification

Applies from 4.1.3; 4.1.2 had only the `ci.yml` workflow below, and the Linux cells workflow is new in 4.1.3.
Earlier versions of this page described a GitHub CI matrix and a PyPI workflow; neither runs any more.

## What GitHub CI runs

`.github/workflows/ci.yml` runs six jobs on every push and pull request, and once a week, with tools and actions
pinned:

- `lint`: `ruff check tests v4/src v4/tests v4/bench scripts --select E9,F`, then `ruff check tests scripts`,
  then, since 4.5.0, the security rules on the product, `ruff check v4/src --select S` (each exception on its line);
- `secrets-scan`: trufflehog with `--only-verified`. An empty result does not prove that no secret exists; on a push,
  only the pushed commits are scanned;
- `dependencies` (4.5.0): `pip-audit` on the seven locks, with the dated exceptions of `tools/pip_audit_exceptions.json`
  (what PyPI knows that day, not a proof), and one CycloneDX inventory per lock, compared with it
  (`tools/supply_chain_450.py`). The inventories are reproducible and not deposited; they carry no artifact hash;
- `ui` (4.5.0): the Node tests of the two pages, and the built pages identical to their sources;
- `ui-browser` (4.5.0): the pages in Chromium, Firefox and WebKit with axe-core;
- `formal` (4.5.0): the Lean models and their comparison with the Python code.

Every job is played whole at every run: no list says which files matter to a job. The last two are the long ones, bounded at
40 and 45 minutes.
`ci.yml` runs no Python test suite, builds no distribution, deposits no artifact and publishes nothing.

Since 4.1.3, `.github/workflows/linux-cells.yml` qualifies the two Ubuntu 24.04 cells on GitHub-hosted runners
(maintainer decision D6), with actions pinned by commit SHA and tools by exact version:

- `build`: the wheel and the sdist of the pushed commit, with their `SHA256SUMS`, kept as a workflow artifact;
- `resolve-lock-x86_64`: the frozen 4.1.1 lock recipe replayed for x86_64, its outputs kept as a workflow artifact;
  the embedded lock was generated offline from those of run 45879240439 (`scripts/generate_cell_locks_411.py`);
- `qualify-arm64` (`ubuntu-24.04-arm`) and `qualify-x86_64` (`ubuntu-24.04`, on manual request): gates P1 and P3–P7
  of the cell (`tools/qualify413/linux_cell.py`); each report records the SHA-256 values of the artifacts it tested,
  for the P9 manifest;
- `container-arm64` and, since 4.2.0, `container-x86_64`: the minimal image built from that wheel and tried
  (readiness, non-root user, token required, foreign `Host` refused, persistence after a restart, exit code 0). It is
  never pushed to any registry;
- since 4.2.0, `tz-matrix` (one job per zone: UTC, Europe/Paris, America/New_York, America/Los_Angeles, Asia/Tokyo,
  on `ubuntu-24.04`) runs gate TZ of `tools/qualify413/linux_cell.py`, which also readmits the time-policy and
  read-only-opening test files that P1 deselects; `tz-aggregate` gives one strict verdict for the five zones.

This workflow publishes nothing either.

Since 4.3.0, two more workflows run on GitHub-hosted `windows-2025` runners (a fixed label, never `windows-latest`;
the version of the image is recorded in each report, since a hosted image cannot be pinned), with the same pins:

- `windows-cell.yml` qualifies the cell `windows-x86_64-py311` (lexical profile): `build` (Linux) builds the wheel and
  the sdist of the pushed commit as `linux-cells.yml` does, and the Windows jobs check every byte against
  `SHA256SUMS` (nothing is rebuilt on Windows); `p8bw-store` (Linux) makes a synthetic store with the published 4.4.1
  wheel; `windows-gates` runs gates P3, P4, P5W, P6W, P7 and P8-B-W, and `windows-p1` gate P1
  (`tools/qualify413/windows_cell.py`). A push of the release branch runs them as a trial; a run is qualifying only for
  a push of the dedicated branch `qualify/4.5.0`, at its first attempt, in this repository, on the exact head of the
  release branch, with a `windows-dev.yml` run of that commit completed with success;
- `windows-dev.yml` (a measure, without gate value) runs the native Windows tests step by step, with exact
  inventories and no skip accepted in the service, client and bootstrap steps.

Neither publishes anything.

Since 4.5.0, `windows-task.yml` runs the native tests of the Windows logon task, without gate value (the qualified mode
of the Windows cell stays the foreground), and `container-image.yml` is prepared to publish the container image of a
Release: it is the only workflow that could publish something, it has never run, and it does nothing unless the
maintainer sets a repository variable to the exact tag ([what exists and what does not](INSTALLERS.md)).

Since 4.4.0 every uploaded artifact is kept 7 days (retention-days: 7): the evidence of a release is downloaded and
sealed locally the same day; the P9 manifest and the Release assets are the durable record.

## How a release is qualified

Qualification runs per retained [platform cell](../README.md#platform-cells), on the exact commit and the exact
artifacts that are published: locally for the macOS cells, on GitHub Actions for the two Ubuntu cells since 4.1.3
and for the Windows cell since 4.3.0:

- a sealed build of the wheel and the sdist from a clean Git checkout, `twine check --strict`, and the wheel rebuilt
  identical from the sdist;
- the v4 test suite and the installation, service, client and uninstall gates of each cell, with throwaway home
  directories: under `sandbox-exec` on macOS (deprecated by Apple; its limits are declared in the release notes); on
  disposable GitHub-hosted runners for the Ubuntu cells since 4.1.3 (in a virtual machine for Ubuntu 24.04 arm64 up to
  4.1.2) and for the Windows cell since 4.3.0;
- since 4.1.2, gate P10-a: an MCP client (the official Python SDK) launches the registry command of `server.json`,
  `uvx --from memory-os-ai[ops,brief]==4.5.0 memory-os-relay memory-os-ai` (its runtime arguments plus the
  package identifier the consumer appends, here for 4.5.0), offline, confined, against
  a throwaway service on macOS arm64 with Python 3.11; since 4.1.3 it also requires the compact brief through the
  relay, without `MEMORY_V4_CL100K_PATH`;
- since 4.5.0, on macOS, two gates under the real launchd, through a broker that refuses the production label and
  port (a throwaway label, port 18411 and a throwaway home): P4-R (the killed service is started again by launchd)
  and P5-M (the published previous release replaced by the candidate on the same store); the cells refuse to read
  the private model folder of the real home and impose `MEMORY_V4_MODEL_CACHE` under their throwaway root;
- since 4.5.0, the experimental ONNX encoder and the Lean models are annex proofs of gate P9, outside the seven
  (cell, profile) pairs, recorded in its internal manifest only (the format of the public P9 manifest is unchanged);
- a P9 manifest that records the per-cell gates, their artifacts and their SHA-256 values. It is not signed. Gates
  P10-a and P10-c are not in it: since 4.1.2 they are recorded in a separate proof complement of the Release, with
  its own checksum file.

## How a release is published

Publication is manual, by the maintainer, after the gates: the exact qualified wheel and sdist are uploaded to PyPI,
then the qualified commit is pushed without force, tagged, and a GitHub Release carries the release assets. A change
of a single byte after a gate invalidates its evidence: the candidate is rebuilt and fully requalified.

The release assets of version `X.Y.Z`: six files that `SHA256SUMS` covers, and `SHA256SUMS` itself, seven assets in
all (since 4.3.0; in 4.1.3 and 4.2.0 the same list without `install.ps1`, and up to 4.1.2 also without `install.sh`):

| Asset | What it is |
|---|---|
| `memory_os_ai-X.Y.Z-py3-none-any.whl`, `memory_os_ai-X.Y.Z.tar.gz` | the qualified wheel and sdist, same bytes as PyPI |
| `memory_os_bootstrap.py` | the bootstrap with its release pin filled (state `release`, version `X.Y.Z`, the wheel's name, SHA-256 and size) |
| `memory-os-ai-X.Y.Z.p9-manifest.json` | the unsigned P9 manifest, naming the wheel's SHA-256 |
| `install.sh` | the one-command install, pinned to its release by `RELEASE_TAG="vX.Y.Z"` |
| `install.ps1` | the one-command install on Windows, pinned to its release by `$ReleaseTag = 'vX.Y.Z'`, its first and last lines guarding against truncation |
| `SHA256SUMS` | one `<sha256>  <name>` line per asset above, sorted by name, never a line for itself |

`install.sh` and `install.ps1` download `memory_os_bootstrap.py` and `SHA256SUMS` from the release their tag names
and require exactly one `SHA256SUMS` line for the bootstrap. Both are in `SHA256SUMS`, which the manual route can
check; the one command cannot check the script it runs.

`scripts/release_assets_430.py <directory>` (since 4.3.0; `scripts/release_assets_413.py` for 4.1.3 and 4.2.0)
writes that `SHA256SUMS` at publication, once the six covered files are in one directory. It refuses, writing nothing,
when a file is missing, duplicated or extra (the proof complement has its own checksum file), when the wheel and the
sdist do not name the same version, when `install.sh` does not carry exactly `RELEASE_TAG="v<that version>"` or
`install.ps1` exactly `$ReleaseTag = 'v<that version>'` with its truncation guard, when the bootstrap pin is not the
release pin of that wheel or does not name exactly the retained cell and profile pairs (since 4.3.0: six lexical,
`windows-x86_64-py311` included, and one semantic; in 4.1.3 and 4.2.0: five lexical, one semantic), when the P9
manifest does not prove every one of them, or when a `SHA256SUMS` is already there. The pin and
the manifest are judged by the readers of the bootstrap template of this repository, compiled from its source bytes
(never from a `__pycache__`): `load_pin`, then `proof_state`, which must give `PASS` with
`manifest_matches_artifact_cell_and_lock` for each cell and profile (the 4.1.2 publication rule); the
published bootstrap itself is read as text and never executed. The freeze test
`v4/tests/test_release_assets_413.py` requires `RELEASE_TAG` to equal `v` plus the version of both `pyproject.toml`
files, and the one-command URLs of the README and of the release notes to use that tag; since 4.3.0,
`v4/tests/test_release_assets_430.py` requires the `$ReleaseTag` of the shipped `install.ps1` to be that tag and its
truncation guard on its first and last lines.

Since 4.1.2, gate P10-c follows the PyPI publication and comes before any entry in the MCP registry: the P10-a recipe
is replayed with the wheel resolved from PyPI (fresh cache, dependencies constrained by the cell lock), and the wheel
`uv` downloaded must have the SHA-256 of the qualified one. Its report is a complement linked to the P9 manifest by
its digest; the P9 manifest is never rewritten. A P10-c failure blocks the registry entry, not the published
version.

## Antigravity plugin

The Antigravity plugin bundle lives in `integrations/antigravity-plugin/` (Git only: in neither the wheel nor the
sdist, and not a release asset). Its `plugin.json` version, the `memory-os-ai[ops,brief]==X.Y.Z` pin of its
`mcp_config.json` and the versions its texts name equal the package version, and its rules carry the `agents-md`
block byte for byte (`v4/tests/test_antigravity_plugin_440.py`). Before a release it passes
`agy plugin validate --strict` on the maintainer's Mac. It is submitted to the Antigravity plugin marketplace only
after the PyPI publication, the GitHub Release and P10-c, as a separate decision.

## License provenance

The initial commit `a3a23e4` carried a GPLv3 `LICENSE`, while packaging and README
advertised LGPLv3. On 2026-10-09 the maintainer explicitly confirmed
`LGPL-3.0-or-later`, matching the announced package license. `LICENSE` now contains
the official GNU LGPLv3 text downloaded from
<https://www.gnu.org/licenses/lgpl-3.0.txt>. The former GPLv3 text is preserved in
`LICENSE.GPL-3.0`, the required companion. Package metadata includes both files
and the SPDX expression. Copyright/attribution remain unchanged.
