# Installers and images: what exists, what is only specified

**No graphical or system installer of Memory OS ai exists**, signed or not: no `.dmg`, `.msi`, `.AppImage` or `.deb`, no
Homebrew tap, no published container image. Today you install from PyPI or from the GitHub Release
([README](../README.md#install)). This page says what is prepared in the repository and what each format would need.

| Channel | State in 4.5.0 | What is missing |
|---|---|---|
| Container image on GHCR, amd64 and arm64 | workflow written, **never executed** | the maintainer's decision, then a first run |
| Homebrew formula in a personal tap | template and renderer, **never installed with `brew`** | a public tap repository, a trial of the formula |
| `.dmg`, `.msi`, `.AppImage`, `.deb` | specification below, no code | an embedded Python, a qualification, a signature |

## Container image (prepared)

`.github/workflows/container-image.yml` builds the image from the qualified wheel of a published Release, once per
architecture, on a native runner. It runs only for a tag `vX.Y.Z` of this repository **and** when the repository variable
`MEMORY_OS_IMAGE_PUBLISH` names that very tag; a branch or a pull request publishes nothing. That variable is the only
approval: with one maintainer there is no second reviewer (no protected environment). Base images are pinned by
digest, actions by commit. The image runs as uid 10001; the token is a mounted file, never a variable.

Once an image is published, anyone can check who built it (no key to trust, the identity is the workflow on the tag):

```bash
IMAGE=ghcr.io/roamins/memory-os-ai:X.Y.Z
cosign verify "$IMAGE" \
  --certificate-identity https://github.com/RoaminS/Memory-os-ai/.github/workflows/container-image.yml@refs/tags/vX.Y.Z \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
gh attestation verify "oci://$IMAGE" --repo RoaminS/Memory-os-ai          # provenance; the SBOM is attached per architecture
```

A signature or an attestation proves the origin of an image, not that it is harmless.

## Homebrew formula (prepared)

`distribution/homebrew/memory-os-ai.rb.in` is the template; the version, URL and SHA-256 are filled at the Release:

```bash
python3 scripts/render_homebrew_formula_450.py --wheel memory_os_ai-X.Y.Z-py3-none-any.whl --output memory-os-ai.rb
```

It installs the Release's wheel and the 36 wheels of the lexical lock for macOS arm64, Python 3.11, each by URL and
SHA-256, in an environment of its own; `brew test` opens a store and lists the tools. The file goes to `Formula/` of a public
repository named `homebrew-<name>`; users then run `brew install <user>/<name>/memory-os-ai`. Homebrew asks them to trust a
tap that is not its own. After an installation, Homebrew renames every library to an absolute path; two compiled modules
of the lock (`rpds-py` 0.30.0 and `tiktoken` 0.12.0) have no room for it, so the formula keeps their names
(`preserve_rpath`). This was checked on the files of those versions with Apple's `install_name_tool` and by reading
Homebrew's code; **no installation by `brew` was made**, so the formula stays unproven until one is. The Homebrew interpreter is not one that the gates of the macOS cells ran; the product
checks its SQLite before writing anything.

## Specifications of the system packages

Common to the four: the product is a Python server with command-line tools, without a window. Each package would embed a
CPython 3.11 (python-build-standalone, the build of the cell), the wheels of the lock and the product's wheel, all by
SHA-256; install files only; start nothing and write no client configuration (`quickstart` keeps its preview and its
confirmation); leave the store, the token and the backups in place when removed; and pass an install, update and removal
on a clean machine before any claim. Each new embedded environment is a new cell to qualify.

| | Contents and place | Signature required | Cost | Missing |
|---|---|---|---|---|
| macOS `.dmg` (arm64) | an application bundle that only holds the runtime and opens the instructions; links created on request | Developer ID for every binary, hardened runtime, notarization, stapling | Apple Developer Program, 99 USD a year, identity checked by Apple | the account; the bundle; entitlements of the embedded Python; a Cask would need the same signature |
| Windows `.msi` (x86_64) | per-user package under `%LOCALAPPDATA%\Programs`, no elevation; the logon task stays a separate command | Authenticode on the package and on every `.exe`, `.dll`, `.pyd` | Azure Artifact Signing: closed to individuals outside the United States and Canada. SignPath Foundation: free, on application, the Foundation appears as the publisher. A classic certificate: paid, price not checked | an accepted application or an organization; the WiX sources; `winget` only after a signed package |
| `.AppImage` (x86_64, arm64) | one executable file, the runtime mounted read only | none required; `SHA256SUMS` and an attestation | none | a stable path for the service: the mount point changes at each start, so `quickstart` could not record it as it is |
| `.deb` (Ubuntu 24.04, amd64 and arm64) | `/opt/memory-os-ai`, links in `/usr/bin`, no maintainer script that starts a service; the `systemd --user` unit stays written by `quickstart` | none for a downloaded file; a GPG key to keep for an APT repository | none for a file; hosting and a key for a repository | the packaging files; tests of update and removal |

Unsigned, a `.dmg` is blocked by Gatekeeper and an `.msi` shows a SmartScreen warning: such files would be named
`unsigned`, and would not be offered on the installation page. Prices and conditions were read on 2026-12-17 on the pages
of [Apple](https://developer.apple.com/programs/whats-included/),
[Microsoft](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart) and
[SignPath](https://signpath.org/terms).
