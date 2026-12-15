"""Allow-listed diagnostics (SETUP_4_1_0.md §8): a closed, explicit list of exception names.

One cannot mask a secret one does not know, so nothing free-form coming from a log, a
subprocess or a foreign exception reaches a journal, a result or a command output. An exception
is reduced to a name of this list, or to the constant ``"other"``: an unknown class name is
never echoed (a foreign class that merely shares a listed name is unknown too).

4.4.0 (#234): ``os_error_label`` adds the Windows error NUMBER of an ``OSError`` to that name, never
its text (localized, naming a path); it is the one reader of ``winerror`` for the Windows foreground
path of ``quickstart`` and for the forwarding of ``serve``.
"""
from __future__ import annotations

import re

OTHER = "other"

# label -> (module, qualified name) of the ONE class it stands for. No dynamic discovery.
_KNOWN = {
    "AssertionError": ("builtins", "AssertionError"),
    "AttributeError": ("builtins", "AttributeError"),
    "ConnectionError": ("builtins", "ConnectionError"),
    "FileNotFoundError": ("builtins", "FileNotFoundError"),
    "ImportError": ("builtins", "ImportError"),
    "IndexError": ("builtins", "IndexError"),
    "KeyError": ("builtins", "KeyError"),
    "KeyboardInterrupt": ("builtins", "KeyboardInterrupt"),
    "MemoryError": ("builtins", "MemoryError"),
    "ModuleNotFoundError": ("builtins", "ModuleNotFoundError"),
    "NotImplementedError": ("builtins", "NotImplementedError"),
    "OSError": ("builtins", "OSError"),
    "PermissionError": ("builtins", "PermissionError"),
    "ProfileError": ("memory_os_v4.config", "ProfileError"),
    "ProvisionError": ("memory_os_v4.ops.provision", "ProvisionError"),
    "QuickstartError": ("memory_os_v4.ops.quickstart", "QuickstartError"),
    "RuntimeError": ("builtins", "RuntimeError"),
    "SecretFileError": ("memory_os_v4.ops.auth", "SecretFileError"),
    "SyntaxError": ("builtins", "SyntaxError"),
    "SystemExit": ("builtins", "SystemExit"),
    "TimeoutError": ("builtins", "TimeoutError"),
    "TypeError": ("builtins", "TypeError"),
    "UninstallError": ("memory_os_v4.ops.uninstall", "UninstallError"),
    "ValueError": ("builtins", "ValueError"),
    "sqlite3.DatabaseError": ("sqlite3", "DatabaseError"),
    "sqlite3.OperationalError": ("sqlite3", "OperationalError"),
}
EXCEPTION_TYPES = frozenset(_KNOWN)
_BY_CLASS = {identity: label for label, identity in _KNOWN.items()}
_BY_DOTTED = {f"{module}.{qualname}": label for label, (module, qualname) in _KNOWN.items()}
_LOG_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
                       r"(?:Error|Exception|Failure|Exit|Interrupt)): ")
# 4.4.0 (I9): the form of ``logsafe.exception_summary``, which the server's log formatter (``logfile.SafeFormatter``)
# gives every exception it logs, ``uvicorn``'s startup failures included: ``<module>.<qualified name> (message
# withheld)``, alone on its line (a class defined in a function has ``<locals>`` in its qualified name: any name
# without a space counts, and only a listed class is ever named).
_WITHHELD_LINE = re.compile(r"^(\S+) \(message withheld\)$")


def exception_label(exc: BaseException) -> str:
    """Name of the exact class when it is on the list, else the constant ``"other"``."""
    kind = type(exc)
    return _BY_CLASS.get((getattr(kind, "__module__", None), getattr(kind, "__qualname__", None)), OTHER)


def os_error_label(exc: BaseException) -> str:
    """4.4.0 (#234): ``exception_label`` plus the Windows error NUMBER, never its text: ``"PermissionError (winerror
    5)"``. ``winerror`` exists only on Windows (``None`` elsewhere, and for an ``OSError`` built without it); a value
    whose type is not exactly ``int`` (a foreign attribute, a ``bool``, a subclass that could format itself as any
    text) or that cannot be read is ``None``."""
    try:
        number = exc.winerror
    except Exception:      # noqa: BLE001 - absent on POSIX, or a foreign property that raises
        number = None
    if type(number) is not int:
        number = None
    return f"{exception_label(exc)} (winerror {number})"


def exception_types(text: str) -> list[str]:
    """Class names found at the start of the lines of a log: listed names sorted, then ``"other"``.

    A line counts when it starts with a dotted identifier ending in Error, Exception, Failure,
    Exit or Interrupt, followed by ``": "`` (a raw traceback). 4.4.0: a line that is exactly
    ``<module>.<qualified name> (message withheld)`` (``logsafe.exception_summary``, the form of the
    server's own log) counts too, under the label of that exact class (``builtins.RuntimeError`` is
    ``RuntimeError``), else ``"other"``. The message is never returned.
    """
    known, unknown = set(), False
    for line in text.splitlines():
        match = _LOG_LINE.match(line)
        if match:
            label = match.group(1) if match.group(1) in EXCEPTION_TYPES else None
        else:
            withheld = _WITHHELD_LINE.match(line.rstrip("\r"))
            if not withheld:
                continue
            label = _BY_DOTTED.get(withheld.group(1))
        if label is not None:
            known.add(label)
        else:
            unknown = True
    return sorted(known) + ([OTHER] if unknown else [])
