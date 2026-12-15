"""Environment-driven settings shared by the ops tools (no machine-specific defaults)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
# The one message of an invalid MEMORY_V4_URL (fixed: never the value, which urlsplit may quote).
URL_RULE = "MEMORY_V4_URL must be http://<loopback>:<port>/mcp/ (no userinfo, query or fragment)"


def _path(name: str, default: str) -> Path:
    return Path(os.path.expanduser(os.environ.get(name, default)))


def validate_url(url: str) -> str:
    """The bearer token may only ever be sent to the local server: plain HTTP on a loopback host, explicit port,
    path exactly ``/mcp/``, no userinfo, query or fragment."""
    parts = urlsplit(url)
    if (
        parts.scheme != "http"
        or parts.hostname not in LOOPBACK_HOSTS
        or parts.port is None
        or parts.username is not None
        or parts.password is not None
        or parts.path != "/mcp/"
        or parts.query
        or parts.fragment
    ):
        raise ValueError(URL_RULE)
    return url


@dataclass(frozen=True)
class OpsSettings:
    url: str
    token_file: Path
    store_dir: Path
    backup_dir: Path
    backup_key: Path
    ops_dir: Path
    service_label: str | None

    def __post_init__(self) -> None:
        validate_url(self.url)

    @property
    def base_url(self) -> str:
        return self.url.rsplit("/mcp/", 1)[0]

    @property
    def health_url(self) -> str:
        return self.base_url + "/health"

    @property
    def ready_url(self) -> str:
        return self.base_url + "/ready"

    @property
    def port(self) -> int:
        return urlsplit(self.url).port or 0

    @property
    def launchd_plist(self) -> Path | None:
        if not self.service_label:
            return None
        from .service import Launchd
        return Launchd().definition_path(self.service_label, Path.home())

    @property
    def service_definition(self) -> Path | None:
        """Definition of the service under the manager of THIS machine (plist or systemd unit); None without one."""
        if not self.service_label:
            return None
        from .service import host_manager
        manager = host_manager()
        return manager.definition_path(self.service_label, Path.home()) if manager else None

    @classmethod
    def from_env(cls) -> "OpsSettings":
        return cls(
            url=os.environ.get("MEMORY_V4_URL", "http://127.0.0.1:8765/mcp/"),
            token_file=_path("MEMORY_V4_TOKEN_FILE", "~/.config/memory-os/http.token"),
            store_dir=_path("MEMORY_V4_DIR", "~/.memory-os-v4"),
            backup_dir=_path("MEMORY_V4_BACKUP_DIR", "~/memory-os-backups"),
            backup_key=_path("MEMORY_V4_BACKUP_KEY", "~/.config/memory-os/backup.key"),
            ops_dir=_path("MEMORY_V4_OPS_DIR", "~/.local/state/memory-os"),
            service_label=os.environ.get("MEMORY_V4_SERVICE_LABEL") or None,
        )


# ------------------------------------------------------------------ 4.4.0 (Lot 5, arbitrage P3): relay timing
# The six variables of the relay PROCESS (stdio relay, ``memory-os-admin ui``, ``memory-os-admin bridge verify``),
# like ``MEMORY_V4_RELAY_JOURNAL_*``: never part of ``quickstart.RELAY_ENV`` (still 4 variables, C4 of Lot 4), never
# written into a client fragment. One table: (variable, field, kind, default, minimum, maximum). Durations in seconds.
RELAY_TIMING_ENV = (
    ("MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", "connect_timeout_s", "seconds", 3.0, 0.5, 120.0),
    ("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "control_timeout_s", "seconds", 4.0, 0.5, 120.0),
    ("MEMORY_V4_RELAY_CALL_TIMEOUT_S", "call_timeout_s", "seconds", 300.0, 1.0, 3600.0),
    ("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "reconnect_attempts", "count", 4, 1, 10),
    ("MEMORY_V4_RELAY_BACKOFF_BASE_S", "backoff_base_s", "seconds", 0.25, 0.05, 10.0),
    ("MEMORY_V4_RELAY_BACKOFF_MAX_S", "backoff_max_s", "seconds", 2.0, 0.05, 60.0),
)
# Strict forms: plain decimal digits (no sign, exponent, space, unit, nan or inf), at most 3 decimals.
_SECONDS = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,3})?")
_COUNT = re.compile(r"[0-9]{1,2}")


class RelayTimingError(ValueError):
    """Invalid relay timing variables. ``names``: the variable NAMES only (sorted as in the table); a value is never
    repeated (it may be anything the environment holds)."""

    def __init__(self, names):
        self.names = tuple(names)
        super().__init__("relay_settings_invalid: " + ", ".join(self.names))


def relay_timing_refusal(names) -> str:
    """The one refusal text of the three surfaces (``memory-os-relay``, ``memory-os-admin ui``, ``bridge verify``):
    the names only, before any contact."""
    return f"relay_settings_invalid: {', '.join(names)}; nothing was contacted"


@dataclass(frozen=True)
class RelayTiming:
    """The relay's bounds (arbitrage P3). Defaults reproduce 4.3.1 except the new ones; with
    ``reconnect_attempts=1`` the reconnection is the single attempt of 4.3.1."""
    connect_timeout_s: float = 3.0       # initialize of one attempt
    control_timeout_s: float = 4.0       # a control read (status, local inventory, resources), the connection probe
    call_timeout_s: float = 300.0        # any upstream request (ClientSession read timeout -> call_timeout)
    reconnect_attempts: int = 4          # attempts of one bounded reconnection sequence
    backoff_base_s: float = 0.25         # first pause cap; doubled per attempt
    backoff_max_s: float = 2.0           # pause cap

    def as_dict(self) -> dict:
        return {field.name: getattr(self, field.name) for field in fields(self)}

    def startup_bound_s(self) -> float:
        """Upper bound of a whole bounded sequence: every attempt (initialize, then the identity probe) plus every
        pause (each below its cap)."""
        pauses = sum(min(self.backoff_max_s, self.backoff_base_s * 2 ** k) for k in range(self.reconnect_attempts - 1))
        return self.reconnect_attempts * (self.connect_timeout_s + self.control_timeout_s) + pauses

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "RelayTiming":
        """Read the six variables (absent: the default). Every present and invalid value is refused AT ONCE:
        :class:`RelayTimingError` names all of them (empty, sign, exponent, nan/inf, space, unit, out of bounds, a
        decimal count, a base above the maximum). Pure: no I/O."""
        environ = os.environ if environ is None else environ
        values, bad = {}, []
        for name, attribute, kind, default, low, high in RELAY_TIMING_ENV:
            raw = environ.get(name)
            if raw is None:
                values[attribute] = default
                continue
            pattern = _COUNT if kind == "count" else _SECONDS
            if not isinstance(raw, str) or pattern.fullmatch(raw) is None:
                bad.append(name)
                continue
            value = int(raw) if kind == "count" else float(raw)
            if not low <= value <= high:
                bad.append(name)
                continue
            values[attribute] = value
        names = dict((attribute, name) for name, attribute, *_ in RELAY_TIMING_ENV)
        if ("backoff_base_s" in values and "backoff_max_s" in values
                and values["backoff_base_s"] > values["backoff_max_s"]):
            bad.extend(n for n in (names["backoff_base_s"], names["backoff_max_s"]) if n not in bad)
        if bad:
            order = [name for name, *_ in RELAY_TIMING_ENV]
            raise RelayTimingError(sorted(set(bad), key=order.index))
        return cls(**values)
