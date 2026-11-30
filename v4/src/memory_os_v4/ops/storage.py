"""Read-only space estimates shared by health, doctor and SQLite S4 guards.

4.3.0 (W2): the S4 machine guard on Windows. "nice 15" reads as the IDLE priority class (``start /low``; nice 15
and above have no other Windows class: BELOW_NORMAL is the reading of nice 10), and the swap in use is the page
files' ``TotalInUse`` (``NtQuerySystemInformation(SystemPageFileInformation)``, what ``Win32_PageFileUsage``
reports), with the same 8.5 GB limit; a reading that fails is refused, as on macOS and Linux.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys

from .. import _winfs

FLOOR = 5_000_000_000
SWAP_LIMIT_BYTES = 8_500_000_000  # one threshold for every swap guard (provision.guard, machine_guard)
PROC_MEMINFO = Path("/proc/meminfo")
IDLE_PRIORITY_CLASS = 0x40
SYSTEM_PAGEFILE_INFORMATION = 18
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


def sys_platform():
    return sys.platform


def statvfs_free_bytes(path, *, statvfs=None):
    """Bytes available to this user on the volume of ``path`` (Linux guards; Windows: ``GetDiskFreeSpaceExW``)."""
    if statvfs is None and _winfs.WINDOWS:
        return _winfs.free_bytes(path)
    usage = (statvfs or os.statvfs)(path)
    return usage.f_bavail * usage.f_frsize


def linux_swap_used_bytes():
    """Swap in use according to ``/proc/meminfo``; a value that cannot be attested is refused."""
    rows = dict(re.findall(r"^(SwapTotal|SwapFree):\s+(\d+) kB$", PROC_MEMINFO.read_text(), re.M))
    if len(rows) != 2 or int(rows["SwapFree"]) > int(rows["SwapTotal"]):
        raise RuntimeError("Swap cannot be attested")
    return (int(rows["SwapTotal"]) - int(rows["SwapFree"])) * 1024


def pagefile_in_use_pages(buffer: bytes) -> int:
    """Pure: the pages in use of every page file in a ``SYSTEM_PAGEFILE_INFORMATION`` list (``NextEntryOffset``,
    ``TotalSize``, ``TotalInUse``, ``PeakUsage`` as ULONG, then a UNICODE_STRING): the sum of ``TotalInUse``. An empty
    buffer is no page file (0). A list that leaves the buffer (each offset moves forward: it ends) or whose usage
    exceeds its size is refused."""
    total, offset = 0, 0
    while buffer:
        if offset + 16 > len(buffer):
            raise RuntimeError("Swap cannot be attested (malformed page file list)")
        following, size, in_use, _peak = struct.unpack_from("<4I", buffer, offset)
        if in_use > size:
            raise RuntimeError("Swap cannot be attested (page file usage above its size)")
        total += in_use
        if not following:
            break
        offset += following
    return total


def windows_pagefile_used_bytes():
    """Windows: bytes in use in the page files (the swap), read by ``NtQuerySystemInformation``; refused if unread."""
    import ctypes
    import mmap

    ntdll = ctypes.WinDLL("ntdll")
    query = ntdll.NtQuerySystemInformation
    query.restype = ctypes.c_ulong
    query.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    size = 4096
    for _ in range(8):
        buffer, returned = ctypes.create_string_buffer(size), ctypes.c_ulong(0)
        status = query(SYSTEM_PAGEFILE_INFORMATION, buffer, size, ctypes.byref(returned))
        if status == STATUS_INFO_LENGTH_MISMATCH:
            size = max(size * 2, returned.value)
            continue
        if status != 0 or returned.value > size:
            raise RuntimeError("Swap cannot be attested; operation refused")
        return pagefile_in_use_pages(buffer.raw[:returned.value]) * mmap.PAGESIZE
    raise RuntimeError("Swap cannot be attested; operation refused")


def windows_priority_class() -> int:
    """Windows: ``GetPriorityClass`` of this process; refused if it cannot be read."""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.GetPriorityClass.restype = ctypes.c_ulong
    kernel32.GetPriorityClass.argtypes = [ctypes.c_void_p]
    value = kernel32.GetPriorityClass(kernel32.GetCurrentProcess())
    if not value:
        raise RuntimeError("Process priority cannot be attested; operation refused")
    return value


def low_priority() -> bool:
    """POSIX: nice 15 or more (``os.getpriority``, as before 4.3.0). Windows: the IDLE priority class."""
    if _winfs.WINDOWS:
        return windows_priority_class() == IDLE_PRIORITY_CLASS
    return os.getpriority(os.PRIO_PROCESS, 0) >= 15


def nearest_existing(path):
    path = Path(path).expanduser().absolute()
    while not path.exists():
        if path == path.parent:
            raise ValueError("No existing storage parent")
        path = path.parent
    return path


def policy(footprint, *, sqlite=True):
    chosen = os.environ.get("MEMORY_V4_SQLITE_STORAGE_POLICY", "legacy5gb")
    if chosen not in {"legacy5gb", "adaptive_v1"}:
        raise ValueError("MEMORY_V4_SQLITE_STORAGE_POLICY must be legacy5gb or adaptive_v1")
    if chosen == "adaptive_v1" and not sqlite:
        raise ValueError("adaptive_v1 requires a SQLite store")
    reserve = FLOOR if chosen == "legacy5gb" else max(3_000_000_000, 2 * footprint)
    # Streaming archive + authenticated compressed/unpacked spools + extracted DB,
    # snapshot and headroom. Budget actual footprint, never the maximum cap.
    working = (6 * max(footprint, 1_048_576) + 32 * 1024**2) if sqlite else max(footprint, 1_048_576) * 3
    return chosen, reserve, working


def margin(settings):
    store = settings.store_dir
    if (store / "store.sqlite3").exists():
        paths = [store / ("store.sqlite3" + suffix) for suffix in ("", "-wal", "-shm")]
    else:
        paths = [
            store / name
            for name in ("items.jsonl", "blocks.jsonl", "requests.jsonl", "meta.json", "embeddings.npy")
        ]
    footprint = 0
    for path in paths:
        if _winfs.is_link(path):
            raise ValueError("Linked storage refused")
        if path.exists():
            footprint += path.stat().st_size
    # Conservative db + encrypted archive + isolated drill; includes source WAL.
    chosen, reserve, working = policy(footprint, sqlite=(store / "store.sqlite3").exists())
    required = reserve + working
    volumes = {}
    for label, path in (("source", store), ("backup", settings.backup_dir), ("ops", settings.ops_dir)):
        existing = nearest_existing(path)
        free = shutil.disk_usage(existing).free
        need = required  # Conservative on every volume, even when devices differ.
        volumes[label] = {
            "free_bytes": free,
            "required_bytes": need,
            "margin_bytes": free - need,
            "device": existing.stat().st_dev,
        }
    return {
        "policy": chosen,
        "reserve_bytes": reserve,
        "non_negotiable_floor_bytes": 3_000_000_000,
        "source_bytes": footprint,
        "estimated_working_bytes": working,
        "required_bytes": required,
        "volumes": volumes,
        "ok": all(v["margin_bytes"] >= 0 for v in volumes.values()),
    }


def machine_guard(settings, *, require_nice=True):
    space = margin(settings)
    if not space["ok"]:
        raise RuntimeError(
            f"storage_margin_insufficient: policy={space['policy']} reserve={space['reserve_bytes']} required={space['required_bytes']} bytes"
        )
    if require_nice and not low_priority():
        raise RuntimeError("SQLite S4 requires nice 15, concurrency 1")
    platform_name = sys_platform()
    if platform_name == "darwin":
        proc = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=3
        )
        match = re.search(r"used\s*=\s*([0-9.]+)([KMG])", proc.stdout)
        if proc.returncode or not match:
            raise RuntimeError("Swap cannot be attested; operation refused")
        swap = float(match[1]) * {"K": 1024, "M": 1024**2, "G": 1024**3}[match[2]]
    elif platform_name.startswith("linux"):
        swap = linux_swap_used_bytes()
    elif platform_name == "win32":
        swap = windows_pagefile_used_bytes()
    else:
        raise RuntimeError("Unqualified swap measurement platform")
    if swap > SWAP_LIMIT_BYTES:
        raise RuntimeError("Swap exceeds 8.5 GB; operation refused")
    return {**space, "swap_bytes": int(swap)}
