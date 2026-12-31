# SSH bridge V1: one memory server, two machines (4.4.0)

`memory-os-admin bridge prepare|verify` (module `memory_os_v4.ops.ssh_bridge`). Contract 4.4.0, Chantier 4; decisions
D13 (the same port number on both ends, the server's Host check unchanged) and D14 (macOS and Linux only).

## 1. Scope

- **One store, one server, on one machine.** The clients of the other machine reach that server through an `ssh`
  tunnel that the operator starts and stops. Nothing is synchronized or merged: two machines that each run their own
  server have two memories.
- **macOS and Linux, on both ends.** On Windows, `bridge` is refused before anything is read
  (`bridge_unsupported_platform`, exit 2); a Windows client cannot use the bridge in 4.4.0.
- **The tool manages no daemon.** `prepare` prints the exact `ssh` command and the steps; `verify` checks a running
  tunnel from the machine of the clients. Neither starts, stops or watches a process, writes a file, keeps a journal
  or prints the token it reads (declared limit: section 2).

## 2. Threat model

What the bridge protects:

- **The bearer token.** The tool never puts it in a command line, an output, a report or a journal (a listener that
  already holds it may send it back in a form `verify` does not recognize, then printed as received: the declared
  limit below). The operator copies the token FILE out of band (mode 0600); `prepare` never reads it; `verify` reads it, checks the file (regular, this user,
  0600, one link) before any connection, and sends it only to a listener that answered the unauthenticated probe as
  the memory server's guard does (HTTP 401 with `WWW-Authenticate: Bearer`).
- **One token for the whole verification.** `verify` reads the token file ONCE, at its step 2: that one token is sent
  by every authenticated request of the verification (the authenticated `/health`, then the identity read with all
  its connections and reconnections) and is the one every received value is checked against (below); the file is
  never read again while `verify` runs. A rotation of the token file during `verify` is therefore not seen (its
  requests keep the token read first: a server that already expects the new one refuses them,
  `authentication_rejected`); the next `verify` reads the new token.
- **No public port.** Both ends of the forwarding are `127.0.0.1`; sshd must keep `GatewayPorts no` (its default). On
  Linux, `verify` reads `/proc/net/tcp` and `tcp6` and refuses, before the token is sent, a listener on a
  non-loopback address (`listener_public`) or a listener of another user (`listener_foreign_owner`).
- **The store.** `verify` reads the identity of the server through the relay's own wiring: `serverInfo` (name,
  version) and the `store_instance_id` attested by `memory_request_status {}` (contract `l3-v2`, a read without
  receipt). Pin it with `--expect-store-instance-id`: another store behind the port is refused
  (`store_identity_mismatch`). The relays of the clients verify the same identity at every connection and before every
  request (see section 8).
- **The Host check of the server is never relaxed (D13).** The server accepts only the Host `127.0.0.1:<its own
  port>`; the tunnel therefore uses the SAME port number on both ends. Different numbers are refused by the server
  (HTTP 421, `host_rejected`).

Trusted, outside the model: the accounts that run the server and the tunnel on each machine, and root (as for a local
installation, D7); ssh itself (host keys, authentication, `~/.ssh/config`: the tool never reads them); anyone holding
the operator's ssh credentials. The token is shared by every client: it is not a per-user access control.

Declared limits (section 9): on macOS the listener is not inspected, so a process of another local user that listens
on the port first and imitates the guard's HTTP 401 would receive the token (not covered); on Linux, a legitimate
listener owned by another account (a Docker userland proxy, for example) is refused (a false refusal by design, never
a leak). Only `verify` inspects the listener, and only before its first authenticated request (its identity read
reconnects without checking the listener nor the guard again): the relays of the clients send the token at every
(re)connection and with every HTTP request of a session (the `initialize`, its notification, each probe, each request,
the closing `DELETE`), before any identity check. Since 4.5.0 a relay first sends `GET /health` without the token,
before every connection attempt and every new TCP connection, and goes on only if the answer is the one of a memory
server's guard (HTTP 401 `Bearer`). It is a filter, not a proof of identity: it keeps the token from a service that
merely took the port, not from a process that imitates the guard. When
the tunnel goes (with `-L`, ssh ends about 45 s after the link is lost, a sleep of the machine included; with `-R`,
when the sshd of DEST drops the session, section 3), P is free; on a machine shared with other accounts (the VPS of
direction `-R`, typically), another account can bind it, imitate the guard and collect the token from the next relay
connection (not covered; a relay before 4.5.0 sends it to whatever listens there). On such a machine, stop the clients
while the tunnel is down. A listener that holds the token may send it back: `verify` refuses a received value that
holds 24 consecutive characters of it in order, case ignored, whatever lies between them (never printed): a whole copy,
a truncated, prefixed or upper-cased one, one cut into pieces or interleaved with any other characters (a dot, a space,
a hyphen, a letter of the token's own alphabet, every other character). Not recognized (declared limit, Point B): a
copy reordered or encoded otherwise (another alphabet, a transposition); a copy spread over several received values,
each holding fewer than 24 consecutive characters of the token in order (each value is checked alone: the token then
reads across the printed values, two of them for a token of 43 characters); a copy deprived of one character in every
24 consecutive ones (for a token of 43 characters, all of it but one or two characters). Measured, never reached by
chance: by a store id the server creates (a uuid4), nor by random values of 200 characters.

## 3. The two directions and the exact command

`DEST` is `host` or `user@host` (letters, digits, `.`, `_`, `-`; never a leading `-`, a port, a URL, a path or an IPv6
literal): prefer an alias of your ssh configuration. `P` is the port, the same on both ends (1024 to 65535).

| `--server-on` | Server and store | Tunnel | The port listens on | Clients run on |
|---|---|---|---|---|
| `remote` | on DEST | `ssh -L` | 127.0.0.1 of this machine | this machine |
| `local` | on this machine | `ssh -R` | 127.0.0.1 of DEST (its sshd) | DEST |

The command is always exactly this one (no other option, no remote command, no token):

```sh
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -L 127.0.0.1:P:127.0.0.1:P DEST
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -R 127.0.0.1:P:127.0.0.1:P DEST
```

`-N`: no remote command. `ExitOnForwardFailure=yes`: ssh exits when the port cannot be forwarded (taken, refused by
sshd) instead of running a useless tunnel. `ServerAliveInterval=15` and `ServerAliveCountMax=3`: ssh ends about 45 s
after the link is lost. With `-L` the port, on this machine, is then free again; with `-R` the port is held by the sshd
of DEST, which frees it only when it drops the session (below).

**8765 already taken where the tunnel listens** (a Mac that runs its own service on the default port, for example):
use another number on BOTH ends, `--port 8766`, the server listening on `127.0.0.1:8766`, and
`MEMORY_V4_URL=http://127.0.0.1:8766/mcp/` for the relays of the clients:

```sh
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -L 127.0.0.1:8766:127.0.0.1:8766 user@vps
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -R 127.0.0.1:8766:127.0.0.1:8766 user@vps
```

**Never `-R` on 8765 from a Mac.** It would hand the service of the Mac's default port (its own memory server) to DEST.
`prepare` refuses it on macOS (`reverse_default_port_refused`, exit 2, before any port is read); never type it by hand
either.

### sshd on the other machine

- `AllowTcpForwarding` must allow the forwarding (`yes`, or `local`/`remote` as the direction needs).
- `GatewayPorts no` (the default): with `-R`, the port listens on 127.0.0.1 of DEST only. A Linux `verify` refuses a
  public listener (`listener_public`).
- With `-R`, `ClientAliveInterval 15` and `ClientAliveCountMax 3` are required in the sshd of DEST: sshd then drops a
  dead session about 45 s after the link is lost and frees the port. Without them (sshd's default never checks), the
  port of the clients stays held by a stale session, which accepts and never answers: every request of a relay waits
  its bound (a control read `control_timeout` after `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`; any other request
  `identity_unverified` after `MEMORY_V4_RELAY_CALL_TIMEOUT_S`; a journaled mutation `preflight_unavailable`, "No
  mutation sent on this attempt"), `bridge verify` there answers `tunnel_timeout`, and the next ssh exits
  (`ExitOnForwardFailure`): wait for the session to end, or end it on DEST.

## 4. The token, copied out of band

Copy the token file of the server's machine to the machine of the clients yourself (`scp`, a password manager...),
then `chmod 600` it. If the client machine runs its own memory server, use a file of its own (never over that
server's token) and point `MEMORY_V4_TOKEN_FILE` to it; do it before any `setup` or `token create` there. Never paste
the token into a command line, a configuration or a chat.

## 5. `bridge prepare`

```sh
export MEMORY_V4_URL=http://127.0.0.1:8766/mcp/     # FIRST: the port of the tunnel
memory-os-admin bridge prepare --ssh user@vps --server-on remote --port 8766
```

Usage: `prepare --ssh DEST --server-on remote|local [--port N]`. `--port` defaults to the port of `MEMORY_V4_URL`
(8765 when it is not set); set `MEMORY_V4_URL` before `prepare` (notice `url_not_set` otherwise).

What it checks, in order: the platform; the settings; the six relay timing variables (`OPERATIONS.md`, section 2);
`DEST` and the port; the `-R` on 8765 refusal (macOS); the state of the port on this machine:

- `--server-on remote`: the port must be free here (only a refused connection proves it). If it is taken, `prepare`
  refuses with `local_port_in_use` and names the holder (`memory_os`, `foreign` or `unknown`) by one `GET /health`
  WITHOUT the token. This is why `MEMORY_V4_URL` must be set first: without it and without `--port`, that probe would
  go to the service of the default port 8765.
- `--server-on local`: a memory server must listen on 127.0.0.1 with this port here, and answer the unauthenticated
  probe as the guard does (`local_server_absent`, `local_server_unrecognized` otherwise).

The report (exit 0): `ok`, `code` (`bridge_prepared`), `server_on`, `direction` (`forward` or `reverse`),
`ssh_destination`, `port`, `ssh_argv`, `ssh_command`, `tunnel_listens_on`, `server_listens_on`, `client_machine`,
`client_env` (the `MEMORY_V4_URL` of the clients), `port_state`, `steps` (the token copy, where the server listens,
the command, the client settings) and `notices`.

## 6. `bridge verify`

On the machine of the clients, with the relay's settings (`MEMORY_V4_URL` of the tunnel, `MEMORY_V4_TOKEN_FILE` of the
copied file): `verify [--expect-store-instance-id ID]`. It stops at the first failure (fail-closed), in this order:

1. arguments and settings: `--expect-store-instance-id` (1 to 200 characters, no control, line or paragraph
   separator character; spaces are accepted),
   `MEMORY_V4_URL` on the host `127.0.0.1` (ssh listens in IPv4 here);
2. the token FILE, before any connection (`token_missing`, `token_invalid`), read once for the whole verification
   (section 2);
3. the state of the port (`tunnel_down`: nothing listens, the tunnel is not running);
4. Linux: the listener, from `/proc/net/tcp` and `tcp6` (`listener_public`, `listener_foreign_owner`,
   `listener_unknown`), before the token is sent; macOS: not inspected (notice `listener_not_inspected`);
5. `GET /health` WITHOUT the token: only the guard's HTTP 401 Bearer lets the token go further (`host_rejected`,
   `tunnel_no_upstream`, `tunnel_timeout`, `foreign_service` otherwise);
6. `GET /health` WITH the token (`authentication_rejected`, `health_unrecognized`);
7. the identity, through `relay.start_upstream(..., journal=False)`: the relay's bounded sequence, `serverInfo` and the
   probe `memory_request_status {}`, with no journal and no mutation; compared to `--expect-store-instance-id` when
   given (`store_identity_mismatch`).

**Pinning.** Run `verify` on the machine of the store first (no tunnel: the server's own port), note
`identity.store_instance_id`, then run `verify --expect-store-instance-id <that id>` on the machine of the clients.
Without it, the report carries the notice `identity_not_pinned` and the pinned command in `next`.

The report (exit 0): `ok`, `code` (`bridge_verified`), `url`, `port`, `token_file` (its path and the checks, never its
content), `port_state`, `listener`, `guard`, `health`, `identity` (`server_name`, `server_version`, `contract`,
`store_instance_id`, `pinned`), `local_version`, `control_timeout_s`, `notices`, `relay_env` (the `MEMORY_V4_URL` and
`MEMORY_V4_TOKEN_FILE` the relays need) and `next` (the `snippet` and `setup` commands to run on this machine).

A refusal is one JSON object, `{"ok": false, "code": "...", "step": "...", "error": "..."}` plus fixed details
(`port`, `port_state`, `hint`, `holder`, `names`, `listener`, `identity`, `token_file`); the message is fixed
English text, never a received value, the token or the text of an exception. `step` is one of `platform`,
`settings`, `arguments`, `token`, `port`, `listener`, `probe`, `health`, `identity`, `internal`.

**Exit codes**: 0 success; 1 a refusal of the tunnel or of the server; 2 usage, platform, settings or arguments.

## 7. Codes

Every code of a `bridge` report:

| Code | Command | Exit | Meaning, what to do |
|---|---|---|---|
| `bridge_prepared` | prepare | 0 | The command and the steps are printed; nothing was started. |
| `bridge_verified` | verify | 0 | Token file, port, guard, `/health` and identity verified through the tunnel. |
| `bridge_unsupported_platform` | both | 2 | Windows (D14): nothing was read or contacted. |
| `settings_invalid` | both | 2 | `MEMORY_V4_URL` is invalid (one fixed message, never the URL). |
| `relay_settings_invalid` | both | 2 | A relay timing variable is invalid: the names only (`OPERATIONS.md`, section 2, relay timing). |
| `bridge_failed` | both | 1 (2 from the internal check of `--server-on`) | An unexpected failure: its class name only. |
| `invalid_destination` | prepare | 2 | `DEST` is not `host` or `user@host` (no option, port, URL, path or IPv6 literal). |
| `invalid_port` | prepare | 2 | The port is not 1024 to 65535. |
| `reverse_default_port_refused` | prepare | 2 | `-R` on 8765 from macOS: use `--port 8766` on both ends. |
| `local_port_in_use` | prepare | 1 | The port is taken here (`holder`): another number on both ends, or `verify` if it is this tunnel. |
| `port_state_unknown` | both | 1 | The state of the port could not be read (only a refused connection proves it free). |
| `local_server_absent` | prepare | 1 | `--server-on local`: no server listens here on this port; start it first. |
| `local_server_unrecognized` | prepare | 1 | `--server-on local`: the service on this port is not the memory server's guard. |
| `invalid_expected_identity` | verify | 2 | `--expect-store-instance-id` is not a valid `store_instance_id`. |
| `url_host_unsupported` | verify | 2 | `MEMORY_V4_URL` must be `http://127.0.0.1:<port>/mcp/` for a tunnel. |
| `token_missing` | verify | 1 | No token file at `MEMORY_V4_TOKEN_FILE`: copy it out of band (nothing was contacted). |
| `token_invalid` | verify | 1 | The token file is unsafe or malformed (regular, this user, 0600, one link). |
| `tunnel_down` | verify | 1 | Nothing listens on the port: start the tunnel (ssh ended?). |
| `listener_public` | verify | 1 | Linux: the listener accepts non-loopback addresses (sshd `GatewayPorts yes`?); token not sent. |
| `listener_foreign_owner` | verify | 1 | Linux: the listener belongs to another user; token not sent. |
| `listener_unknown` | verify | 1 | Linux: the listener could not be read in `/proc/net/tcp`; token not sent. |
| `host_rejected` | verify | 1 | HTTP 421: the two ends use different port numbers (D13): the same number on both ends. |
| `tunnel_no_upstream` | verify | 1 | The port accepts, then closes: the tunnel is up, no server answers at its other end. |
| `tunnel_timeout` | verify | 1 | The port accepts, no whole answer within the probe's bounds (`MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` an operation, 3 times it in all): a frozen tunnel or server; with `-R`, a stale sshd session of DEST that holds the port (section 3). |
| `foreign_service` | verify | 1 | Another service holds the port (no guard's 401): token not sent. |
| `authentication_rejected` | verify | 1 | The server refused the token: copy the token file again. |
| `health_unrecognized` | verify | 1 | The authenticated `/health` is not the memory server's answer (a coded answer included, never decoded; or it carries the token back, never printed). |
| `connect_timeout` | verify | 1 | Identity read: no verified connection within the relay's startup wait: the initialize was not answered in time (a frozen tunnel or server), or the server drips its answers and holds the closing of its sessions so that the attempts outlast that wait. |
| `identity_unverified` | verify | 1 | The server did not attest its store (no `l3-v2`, a cold engine: `--warm`), or its identity carries the token back (never printed). |
| `control_timeout` | verify | 1 | Identity read: a control read timed out. |
| `call_timeout` | verify | 1 | Identity read: a request was not handed over to the transport, or not answered, within `MEMORY_V4_RELAY_CALL_TIMEOUT_S`. |
| `upstream_unavailable` | verify | 1 | Identity read: the server could not be reached, or sent a coded answer (any `Content-Encoding` but `identity`: refused unread). |
| `upstream_not_memory_os` | verify | 1 | The MCP service behind the port is not `memory-os-v4`. |
| `store_identity_mismatch` | verify | 1 | Another store than `--expect-store-instance-id`: do not connect clients through it. |

Notices (a successful report may carry them):

| Notice | Meaning |
|---|---|
| `url_not_set` | `prepare`: `MEMORY_V4_URL` is not set, the default port was used: set it BEFORE `prepare`. |
| `url_differs` | `prepare`: `MEMORY_V4_URL` uses another port than `--port`: the clients need the printed `client_env`. |
| `listener_not_inspected` | `verify` on macOS: the owner of the listener is not checked (declared limit). |
| `engine_cold` | `verify`: the server's engine is not loaded yet; the identity read may be slow (`--warm`). |
| `identity_not_pinned` | `verify` without `--expect-store-instance-id`. |
| `version_differs` | `verify`: the server and this command are different versions (the relay talks to every `l3-v2` server). |

## 8. Clients and relays through the tunnel

- **Configure the clients on their own machine.** After `bridge_verified`, on that machine: `memory-os-admin snippet
  <target>` (Hermes Agent, Goose, OpenCode, Cline, any stdio client) or `memory-os-admin setup` (the registry). The
  fragment holds the Python, the `MEMORY_V4_URL` and the token file path of THAT machine; the relay reads the token.
  **Never `quickstart` on the client machine**: it would install a second server and a second store. A second entry
  for the same client (its local server and a remote one) needs a distinct name, edited by hand.
- **On the store's machine only**: `export-md` (it reads the store directly), `doctor`, backups. On the client
  machine, `bridge verify` is the check.
- **The relay through a tunnel** (`OPERATIONS.md`, section 2, relay): the ssh listener always accepts, so the relay
  bounds each upstream request (the probe, the call, the catalog read by which the MCP SDK validates a result, a
  preflight, a mutation, the read of a receipt) at its hand-over to its HTTP transport, then at its answer
  (`MEMORY_V4_RELAY_CALL_TIMEOUT_S` each, default 300 s: at most 600 s per upstream request, `call_timeout`); one tool
  call chains several of them: on an established connection, at most 1500 s (5 x 300 s) for a call that is neither a
  journaled mutation nor a control read (bounded as a whole by `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`), 2400 s (8 x 300 s)
  for a journaled mutation, 3600 s (12 x 300 s) for a compare-and-set mutation whose answer is not a success (the read
  of its receipt follows); a read replayed once adds 1200 s (4 x 300 s), the closing of the connection (5 s) and a
  reconnection sequence (each attempt: its connection, 3 s, its probe, 300 s, its exit, 5 s, plus the pauses: at most
  1233.75 s): at most 3938.75 s in all; a read that first waited for its own reconnection sequence, at most 4877.5 s
  (the exit of the connection found lost, the sequence and the read served without a second probe, 5 + 1233.75 +
  1200 s, then the same for its replay); these figures assume an unchanged token file (each token rotation seen
  before a relayed call is sent adds the exit and a sequence, 1238.75 s, at most once per relayed call: a journaled
  mutation, its preflight, the mutation and the read of its receipt included, is one call; a read replayed once is
  two). A mutation whose preflight failed (not handed over, not answered, refused, a
  coded answer) was not sent ("No mutation sent on this attempt"); once the mutation itself is being handed over, a lost
  transport, a bound reached or a coded answer leaves it *uncertain*, never replayed (resolve it with
  `memory_request_status`); a read is replayed once; a hand-over held on the connection, even absorbed by the request
  in progress (the read of the receipt of a refused compare-and-set mutation), ends the connection once that request
  is answered; with `-L`, once ssh has ended (about 45 s after the link is lost) new requests fail fast with
  "nothing was sent"; with `-R`, until the sshd of DEST drops the stale session (section 3) each request waits its
  bound. A coded answer is refused unread (`upstream_unavailable`). Each time the relay leaves a connection it gives the
  closing of the MCP session (its `DELETE`) 5 s at most: a frozen or hostile remote end never holds the next request; it
  delays it by that bound at most before its reconnection, plus that bound at most for each attempt of the reconnection
  that fails against it (a status or resource read, bounded by `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`, 4 s by default, may
  then end `control_timeout`: a read, so reading again is safe).
- **Identity.** The relay verifies `serverInfo` (name, version) and `store_instance_id` at every connection, and the
  `store_instance_id` before every request: another store behind the port gives `identity_changed`, held until the
  client restarts. Another server version is seen at the relay's next connection only (a server restarted in another
  version on the same store while the relay stays connected is served until then). Check the store, then restart the
  client (its app or session). After an upgrade of the server, restart every client.
  4.5.0, `memory-os-relay`: another VERSION on the same store is verified again, then served, without a restart.
- **Tunnel not up yet, or dropped (4.5.0).** `memory-os-relay` outlives it: its session opens and stays open, a call
  answers an error and "nothing was sent", and the relay reconnects by itself (`OPERATIONS.md`, section 2). The
  fail-closed start below then applies to `memory-os-relay` only when something ANSWERS and is not the expected server.
- **Start.** A relay that cannot verify its server does not start (fail-closed): `memory-os relay: cannot reach <URL>:
  <code>`, exit 1, within 39.75 s at most with the defaults however slowly the server answers or holds its answers (its
  bounded sequence, 29.75 s, plus a margin of 5 s, then 5 s for its owner task to leave the connection; `OPERATIONS.md`,
  section 2).
  Start the tunnel before the clients.

## 9. Limits

- No daemon: when ssh ends, restart it (an `autossh`, launchd or systemd unit is the operator's choice, not provided).
- macOS: the listener is not inspected (no unprivileged reading of socket owners); a port bound but not listening reads
  as `port_state_unknown`.
- Linux: `listener_foreign_owner` refuses legitimate setups where another account owns the listener (a Docker userland
  proxy); fail-closed by design.
- Multi-user hosts: any local user can connect to 127.0.0.1:P; the token is what protects the server.
- ssh multiplexing (`ControlMaster`, `ControlPersist` in your ssh configuration): `ssh -N -L` may attach the forwarding
  to an existing master, which outlives the command and may not honour `ExitOnForwardFailure`. The tool adds no option
  beyond the contract; use a host alias without multiplexing for the tunnel.
- `MEMORY_V4_URL` with `localhost` or an IPv6 address is not supported for a tunnel (`url_host_unsupported`).
- Identity is the lineage of a store, not of a copy: two byte copies of a store share their `store_instance_id` (one
  store, one authority: never serve a copy alongside its original). On a JSONL store an unreadable `meta.json` yields a
  new identity, so the relays answer `identity_changed`.
- Residual windows of the relays, not seen: a reconnection between the probe and the request it precedes (a read is
  then served by the new upstream); and between a journaled mutation's preflight and the mutation itself (two
  requests, a journal scan and two fsyncs apart): a mutation that reaches another store in that window (ssh
  reconnected elsewhere, another server on the port) is applied THERE and journaled `completed` under the verified
  identity; the relay locks at its next request (`identity_changed`). Never switch the target of a tunnel under
  running clients; closing this window needs the server (4.5.0).
- The token and the relays: see section 2 (sent with every HTTP request of the relays, on a connection opened since 4.5.0
  only after a guard answered on P without the token, which a local process can imitate; only `verify` inspects the listener, before its first authenticated request; `verify` reads the token file once and sends
  that one token with all its authenticated requests (the unauthenticated probe sends none), so a rotation during `verify` is seen by the next one; a received value that
  holds 24 consecutive
  characters of the token in order, case ignored, whatever lies between them, is refused; not recognized, Point B: a
  copy reordered or encoded otherwise, spread over several received values (each value is checked alone) or deprived
  of one character in every 24 consecutive ones).
- Duration, the worst case with the default relay timing, however slowly the listener answers or holds its answers
  (the sum of the bounds of the code; the processing comes on top: at most 64 KiB plus one read (128 KiB), raw, never
  decoded, for a `/health` probe; for the identity read, what the listener sends within its bounds, see below): each `/health` probe
  is bounded as a whole by ONE deadline over the connection, the request, the status line, the headers and the body (a
  listener that drips any of them byte by byte ends `tunnel_timeout` there): 3 times
  `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`, 12 s (the unauthenticated one reads no body). `verify` waits on: the port state, one connection attempt, 0.5 s; the
  unauthenticated probe, 12 s; the authenticated probe, 12 s; the identity read, 39.75 s (the relay's startup bound,
  29.75 s: 4 attempts of an initialize, 3 s, and a store probe, 4 s, plus the pauses, 1.75 s; then its margin, 5 s;
  then 5 s for the owner to leave its connection): at most 64.25 s in all. `prepare` waits on the port state, 0.5 s,
  then at most one unauthenticated probe, 12 s: at most 12.5 s. The token file and `/proc/net` are local reads. A coded
  answer (any `Content-Encoding` but `identity`) is never read nor decoded: `health_unrecognized` for `/health`,
  `upstream_unavailable` at once for the identity read (each attempt of its sequence).
- Not bounded (Point B): the VOLUME of a plain-text answer to the identity read, and to any request of a relay (the MCP
  SDK reads an answer whole, without a size cap): a listener that floods it within the bounds above is limited only by
  its throughput, in memory and processing time.
- Windows: refused (D14).

## 10. Manual run (non-blocking)

Not a gate: the automated proof is the fault-proxy suite of the tests (macOS and Linux). This is the ONE manual
recipe, with a real `ssh`, between the operator's Mac and a Linux VPS. Mandatory rules:

- **Port 8766 on both ends**, in both directions. Never 8765: on the Mac, 8765 is its own (production) service.
- **`MEMORY_V4_URL=http://127.0.0.1:8766/mcp/` is set BEFORE any `bridge prepare`**, and `--port 8766` is passed: see
  section 5.
- **Throwaway server and files on both sides**: a 4.4.0 candidate installed in a throwaway virtual environment; a
  throwaway directory (mode 0700) for HOME, the store, the ops directory and the token; the lexical profile. Never an
  existing service, store or token.
- **The two directions one after the other**, never at the same time (both use 8766).
- **Never `-R` on 8765 from the Mac.**
- Record codes and states only: never a token, never a store content. The operator keeps the report of the run
  outside the repository.

**Shell A** (on each machine, for `memory-os-admin`, the server and the pilot; `R` is `fwd` for direction 1, `rev`
for direction 2). ssh runs in **terminal B**, with your usual environment (it needs your ssh configuration):

```sh
R="$HOME/mos-recette-440/fwd" && (umask 077 && mkdir -p "$R/home")
export HOME="$R/home" MEMORY_V4_DIR="$R/store" MEMORY_V4_OPS_DIR="$R/ops" MEMORY_V4_TOKEN_FILE="$R/token" \
       MEMORY_V4_URL=http://127.0.0.1:8766/mcp/ MEMORY_V4_RETRIEVAL_PROFILE=lexical \
       MEMORY_V4_STORE_BACKEND=sqlite_s1 MEMORY_V4_WORK_STATE=true MEMORY_V4_LOG_FILE=-
```

The throwaway server (on the store's machine, shell A, foreground, `python` being the candidate's; Ctrl+C stops
it):

```sh
memory-os-admin token create
python -m memory_os_v4.server --transport http --host 127.0.0.1 --port 8766 --warm
```

### Direction 1: server on the VPS, clients on the Mac (`ssh -L`)

1. VPS: start the throwaway server. In a second shell A: `memory-os-admin bridge verify`: `bridge_verified`,
   `listener.inspected` true (Linux); note `identity.store_instance_id` (ID).
2. Copy `$R/token` from the VPS to `$R/token` on the Mac, out of band; `chmod 600`.
3. Mac, shell A: `memory-os-admin bridge prepare --ssh user@vps --server-on remote --port 8766`: `bridge_prepared`,
   `port_state` `free`, no notice; `ssh_command` is the `-L` command of section 3 with port 8766.
4. Mac, terminal B: run that command.
5. Mac, shell A: `memory-os-admin bridge verify --expect-store-instance-id ID`: `bridge_verified`, `pinned` true,
   notice `listener_not_inspected`. VPS: `ss -ltn` shows the server on `127.0.0.1:8766` only.
6. Optional, the relay through the tunnel (Mac, shell A): the pilot below, `python "$R/pilot.py"`.
7. Faults (Mac, shell A), restoring the tunnel and the server after each one:
   - `memory-os-admin bridge verify --expect-store-instance-id another-store`: `store_identity_mismatch`, exit 1;
   - `MEMORY_V4_TOKEN_FILE="$R/other.token" memory-os-admin token create`, then the same variable with
     `memory-os-admin bridge verify`: `authentication_rejected`;
   - the VPS server stopped, ssh running: `bridge verify`: `tunnel_no_upstream`;
   - ssh stopped (Ctrl+C in terminal B): `bridge verify`: `tunnel_down`;
   - different port numbers, the ONE command of this recipe that `prepare` never prints, typed in terminal B:
     `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8767:127.0.0.1:8766 user@vps`, then
     `MEMORY_V4_URL=http://127.0.0.1:8767/mcp/ memory-os-admin bridge verify`: `host_rejected` with its hint.
8. Stop ssh and the server.

### Direction 2: server on the Mac, clients on the VPS (`ssh -R`)

New throwaway directories on both sides (`R` ending in `rev`).

Never run `prepare` with `--port 8765` on the Mac, not even to see it refused: the refusal of `-R` on 8765
(`reverse_default_port_refused`, exit 2, before any port is read) is proven by the automated tests, and a regression
would make that command reach the production service.

1. Mac: start the throwaway server (on 8766). In a second shell A: `memory-os-admin bridge verify`:
   `bridge_verified`; note ID.
2. Mac: `memory-os-admin bridge prepare --ssh user@vps --server-on local --port 8766`: `bridge_prepared`;
   `ssh_command` is the `-R` command of section 3 with port 8766.
3. Copy `$R/token` from the Mac to the VPS, out of band; `chmod 600`.
4. Mac, terminal B: run that command. VPS: `ss -ltn` shows `127.0.0.1:8766` only (never `0.0.0.0:8766`).
5. VPS, shell A: `memory-os-admin bridge verify --expect-store-instance-id ID`: `bridge_verified`,
   `listener.inspected` true, verdict `ok` (or `listener_foreign_owner`: record it, see section 9). Then
   `memory-os-admin snippet stdio` (or `hermes`): the fragment names `http://127.0.0.1:8766/mcp/` and the token file
   path, never the token.
6. Optional: the pilot on the VPS. Faults: the Mac server stopped: `tunnel_no_upstream`; ssh stopped: `tunnel_down`.
7. Stop ssh and the server; delete both throwaway directories (`$HOME/mos-recette-440` of each machine, from your usual
   shell).

### The pilot (optional): one relay session through the tunnel

Save it as `$R/pilot.py`; it starts the packaged relay with the throwaway settings of shell A and drives one session,
pausing for the operator between steps:

```python
import json, os, sys
import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def fact(n):
    return {"project": "recette", "request_id": f"recette-{n}",
            "facts": [{"text": f"SSH bridge manual run, fact {n}."}]}


async def call(session, name, arguments):
    result = await session.call_tool(name, arguments)
    text = " ".join(c.text for c in result.content if c.type == "text")
    if name == "memory_request_status" and not result.isError:
        try:
            upstream = json.loads(text)["connection"]["upstream"] or {}
            text = json.dumps({key: upstream.get(key) for key in ("state", "last_sequence", "verifications")})
        except (ValueError, KeyError, TypeError):
            pass
    print(json.dumps({"tool": name, "isError": result.isError, "text": text[:600]}), flush=True)


async def pause(step):
    print(f"PILOT: {step}, then press Enter.", flush=True)
    await anyio.to_thread.run_sync(sys.stdin.readline)


async def main():
    relay = StdioServerParameters(command=sys.executable, args=["-m", "memory_os_v4.ops.relay"],
                                  env=dict(os.environ))
    async with stdio_client(relay) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        await call(session, "memory_add_facts", fact(1))
        await call(session, "memory_search", {"query": "SSH bridge manual run", "project": "recette"})
        await pause("stop ssh")
        await call(session, "memory_add_facts", fact(2))
        await pause("start ssh again")
        await call(session, "memory_add_facts", fact(2))
        await call(session, "memory_request_status", {})
        await pause("replace the server by another throwaway store on 8766 (same token)")
        await call(session, "memory_search", {"query": "SSH bridge manual run", "project": "recette"})


anyio.run(main)
```

Expected: `recette-1` added, then found; ssh stopped: `recette-2` refused with `preflight_unavailable` ("No mutation
sent on this attempt"); ssh back: the same `recette-2` is added; the local status shows `connection.upstream` in state
`ready`; another store behind the port: `identity_changed` (held until the pilot ends). A relay started while the
tunnel is down does not start (`cannot reach ...`, exit 1); from 4.5.0, `memory-os-relay` starts and serves once it is up.
