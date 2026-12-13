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
release artifacts published from it; since 4.4.0 also the local dashboard (the MCP App resource
`ui://memory-os/dashboard.html` and `memory-os-admin ui`), the SSH bridge commands (`memory-os-admin bridge`) and
the Antigravity plugin bundle of this repository (`integrations/antigravity-plugin/`). The intended security model is
described in the README ([Security model](README.md#security-model)): a loopback-only service, a bearer token kept in
a `0600` file and never written into client configurations, no secret stored in memory by policy (from 4.4.0
enforced at write time: the write guard refuses credential-like content before any write; catalog `secret-guard-v1`,
its blind spots documented in [v4/docs/SECRET_GUARD_v1.md](v4/docs/SECRET_GUARD_v1.md)). The dashboard of
`memory-os-admin ui` is served on `127.0.0.1` only, behind a one-time link and a same-origin session cookie; the
bearer token is never sent to the browser. Another machine is meant to reach the service only through an SSH tunnel
between loopback addresses, never through a public port.

Out of scope: third-party MCP clients and hosts, including how a host that displays the dashboard sandboxes it and
enforces its Content-Security-Policy; AI assistants; SSH clients and servers and the hardening of the other machine
of a tunnel; models and datasets fetched from other sites; and deployments that expose the service beyond loopback
against that model.
