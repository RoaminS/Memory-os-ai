# Security policy

## Supported versions

Security fixes are made on the latest published release only. Older versions are not maintained; please upgrade
before reporting.

## Reporting a vulnerability

Please report vulnerabilities **privately**, through GitHub's private vulnerability reporting: on
<https://github.com/RoaminS/Memory-os-ai>, open the **Security** tab, then **Report a vulnerability**. Do not open a
public issue, pull request or discussion for a suspected vulnerability.

A useful report gives the affected version and platform cell, the steps to reproduce, and the impact you observed.
Never include a real secret (token, API key, password) in a report: describe it instead.

This is a single-maintainer project: reports are handled on a best-effort basis, and a fix is published with a
release note once it is ready.

## Scope

In scope: the `memory-os-ai` package and its service, the install and bootstrap scripts of this repository, and the
release artifacts published from it. The intended security model is described in the README
([Security model](README.md#security-model)): a loopback-only service, a bearer token kept in a `0600` file and never
written into client configurations, no secret stored in memory by policy (from 4.4.0 enforced at write time: the
write guard refuses credential-like content before any write; catalog `secret-guard-v1`, its blind spots documented
in [v4/docs/SECRET_GUARD_v1.md](v4/docs/SECRET_GUARD_v1.md)).

Out of scope: third-party MCP clients and AI assistants, models and datasets fetched from other sites, and
deployments that expose the service beyond loopback against that model.
