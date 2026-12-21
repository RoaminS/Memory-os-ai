"""4.5.0, Lot 7: the native side of the Windows logon task (``ops/service_windows.py``): three small adapters.

- ``Scheduler``: the Task Scheduler 2.0 COM interfaces (``ITaskService``, ``ITaskFolder``, ``IRegisteredTask``) called
  through ``ctypes``: no dependency (C1), no PowerShell, no ``schtasks.exe``. Why not ``schtasks.exe``, the sketch of
  ``WINDOWS_SERVICE_STUDY_v1.md``: it answers 1 for "no such task" and for "access denied" alike, with a localized text
  (C8), so an absence could not be told from a failure (C7); redirected, its XML is written in the console code page,
  which loses the characters of a path that page does not hold; and "create, never replace" is a question on the
  console. The COM interface gives an HRESULT, the XML in Unicode and ``TASK_CREATE``, which fails when the name exists.
  The identifiers and the order of the methods are those of ``taskschd.h`` (read on 2026-12-17 in Microsoft's
  ``windows-rs``, ``Win32/System/TaskScheduler``, and in the ``taskschd.idl`` of mingw-w64); the tests hold them by value.
- ``StopEvent``: a named kernel event, its DACL giving rights to this user's SID only.
- ``send_ctrl_break``: Ctrl+Break to the process group of a child that has a console of its own, from a process that has
  none (``pythonw.exe``): the server stops exactly as under ``serve``.

Status: exercised against fake COM objects (same calling code) on every system; the real interfaces are exercised by
``v4/tests/test_logon_task_windows_450.py`` on a Windows runner only. Until that run: experimental, not qualified.
"""
from __future__ import annotations

import ctypes
import errno
import secrets

from .. import _winfs

TASK_CREATE = 0x2                         # fails when the name is taken: never TASK_UPDATE nor TASK_CREATE_OR_UPDATE
TASK_LOGON_INTERACTIVE_TOKEN = 3
OWNER_AND_DACL = 0x1 | 0x4
STATES = {0: "unknown", 1: "disabled", 2: "queued", 3: "ready", 4: "running"}
CLSID_TASK_SCHEDULER = "0f87369f-a4e5-4cfc-bd3e-73e6154572dd"
IID_ITASKSERVICE = "2faba4c7-4da9-4013-9697-20cc3fd40f85"
# Position in the vtable: 3 methods of IUnknown, 4 of IDispatch, then the interface's own (taskschd.h).
RELEASE = 2
SERVICE_GET_FOLDER, SERVICE_CONNECT = 7, 10
FOLDER_GET_TASK, FOLDER_DELETE_TASK, FOLDER_REGISTER_TASK = 13, 15, 16
TASK_STATE, TASK_ENABLED, TASK_RUN, TASK_LAST_RESULT, TASK_XML, TASK_SECURITY = 9, 10, 12, 16, 20, 21
VT_EMPTY, VT_NULL, VT_BSTR = 0, 1, 8
# Names for a reader; the number is always given with them (Task Scheduler error and success constants, WinError.h).
HRESULTS = {0x00000001: "run_failed", 0x80070002: "not_found", 0x80070005: "access_denied", 0x800700B7: "already_exists",
            0x80041315: "scheduler_not_running", 0x80041326: "task_disabled", 0x8004131F: "already_running",
            0x80041320: "user_not_logged_on", 0x80041328: "start_on_demand_refused", 0x80041318: "xml_invalid_value",
            0x8004131C: "batch_logon_problem", 0x800710E0: "request_refused"}


def hexadecimal(code) -> str | None:
    """An HRESULT or a task result as every report shows it; None for None."""
    return None if code is None else f"{code & 0xFFFF_FFFF:#010x}"


class SchedulerError(OSError):
    """A call of the Task Scheduler failed. ``code``: a name of ``HRESULTS`` or ``failed``; ``hresult``: the number,
    never a localized text."""

    def __init__(self, hresult: int):
        self.hresult = hresult & 0xFFFF_FFFF
        self.code = HRESULTS.get(self.hresult, "failed")
        super().__init__(f"{self.code} (HRESULT {hexadecimal(self.hresult)})")


class VARIANT(ctypes.Structure):
    """A VARIANT as the calls below need it (empty, null, BSTR): two pointer-sized words instead of the union, because
    ``ctypes`` refuses to pass a structure holding a union by value."""
    _fields_ = [("vt", ctypes.c_ushort), ("reserved1", ctypes.c_ushort), ("reserved2", ctypes.c_ushort),
                ("reserved3", ctypes.c_ushort), ("value", ctypes.c_void_p), ("more", ctypes.c_void_p)]


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> "GUID":
        import uuid
        return cls((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))


# name: (DLL, type returned, types of the arguments). A pointer returned without its type would lose its upper half.
COM_SIGNATURES = {
    "CoInitializeEx": ("ole32", ctypes.c_int32, [ctypes.c_void_p, ctypes.c_uint32]),
    "CoUninitialize": ("ole32", None, []),
    "CoCreateInstance": ("ole32", ctypes.c_int32, [ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_uint32,
                                                   ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]),
    "SysAllocStringLen": ("oleaut32", ctypes.c_void_p, [ctypes.c_wchar_p, ctypes.c_uint32]),
    "SysStringLen": ("oleaut32", ctypes.c_uint32, [ctypes.c_void_p]),
    "SysFreeString": ("oleaut32", None, [ctypes.c_void_p]),
}


def declared(dll, name, restype, argtypes):
    function = getattr(dll, name)
    function.restype, function.argtypes = restype, list(argtypes)
    return function


class Com:
    """The functions of ``ole32`` and ``oleaut32`` the scheduler needs; the tests give their own."""

    def __init__(self):
        if not _winfs.WINDOWS:
            raise OSError(errno.ENOSYS, "the Task Scheduler exists only on Windows")
        self.functype = ctypes.WINFUNCTYPE
        dlls = {name: ctypes.WinDLL(name) for name in ("ole32", "oleaut32")}
        for name, (dll, restype, argtypes) in COM_SIGNATURES.items():
            setattr(self, "_" + name, declared(dlls[dll], name, restype, argtypes))
        self.initialized = False

    def service(self) -> int:
        """A connected-to-nothing ``ITaskService``. COM is initialized for this thread when it was not (a thread already
        in another apartment keeps it)."""
        code = self._CoInitializeEx(None, 0)                    # COINIT_MULTITHREADED
        if code >= 0:
            self.initialized = True
        elif code & 0xFFFF_FFFF != 0x80010106:                      # RPC_E_CHANGED_MODE: already initialized, usable
            raise SchedulerError(code)
        out = ctypes.c_void_p()
        code = self._CoCreateInstance(ctypes.byref(GUID.of(CLSID_TASK_SCHEDULER)), None, 1,      # CLSCTX_INPROC_SERVER
                                      ctypes.byref(GUID.of(IID_ITASKSERVICE)), ctypes.byref(out))
        if code < 0:
            self.close()
            raise SchedulerError(code)
        return out.value

    def bstr(self, text: str) -> int:
        units = len(text.encode("utf-16-le")) // 2
        pointer = self._SysAllocStringLen(text, units)
        if not pointer:
            raise MemoryError("SysAllocStringLen")
        return pointer

    def text(self, pointer) -> str:
        return ctypes.wstring_at(pointer, self._SysStringLen(pointer)) if pointer else ""

    def free(self, pointer) -> None:
        self._SysFreeString(pointer)

    def close(self) -> None:
        if self.initialized:
            self.initialized = False
            self._CoUninitialize()


def facts_of_descriptor(sddl: str) -> dict:
    """``{"owner": SID, "aces": [(type, flags, mask, SID)]}`` of a security descriptor in SDDL, read by Windows itself
    (an SDDL alias such as ``LA`` is a SID there); ``aces`` is None for a NULL DACL."""
    if not _winfs.WINDOWS:
        raise OSError(errno.ENOSYS, "security descriptors exist only on Windows")
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    get_owner, get_dacl = advapi32.GetSecurityDescriptorOwner, advapi32.GetSecurityDescriptorDacl
    get_owner.restype = get_dacl.restype = wintypes.BOOL
    get_owner.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
    get_dacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p),
                         ctypes.POINTER(wintypes.BOOL)]
    descriptor = _winfs._Descriptor(sddl)
    try:
        owner, dacl = ctypes.c_void_p(), ctypes.c_void_p()
        present, defaulted = wintypes.BOOL(), wintypes.BOOL()
        if not get_owner(descriptor.pointer, ctypes.byref(owner), ctypes.byref(defaulted)) or not get_dacl(
                descriptor.pointer, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise ctypes.WinError(ctypes.get_last_error())
        aces = None
        if present.value and dacl.value:
            aces = _winfs.parse_acl(ctypes.string_at(dacl.value, _winfs.ACL.from_address(dacl.value).AclSize))
        return {"owner": _winfs._sid_string(owner) if owner.value else None, "aces": aces}
    finally:
        descriptor.close()


class Scheduler:
    """The tasks of the root folder of the local Task Scheduler, one name at a time. A context manager. Every method
    raises ``SchedulerError``; ``read`` alone turns "no such task" into None."""

    def __init__(self, com=None, descriptor=facts_of_descriptor):
        self.com = Com() if com is None else com
        self.descriptor = descriptor
        self._folder = self._service = None
        try:
            self._service = self.com.service()
            empty = [VARIANT()] * 4                                 # this computer, this user: no name, no password
            self._call(self._service, SERVICE_CONNECT, [VARIANT] * 4, *empty)
            self._folder = self._object(self._service, SERVICE_GET_FOLDER, "\\")
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        for name in ("_folder", "_service"):
            pointer = getattr(self, name)
            setattr(self, name, None)
            if pointer:
                self._release(pointer)
        self.com.close()

    # ---- one COM call ----
    def _method(self, pointer, index, restype, argtypes):
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return self.com.functype(restype, ctypes.c_void_p, *argtypes)(table[index])

    def _call(self, pointer, index, argtypes, *args) -> int:
        code = self._method(pointer, index, ctypes.c_int32, argtypes)(pointer, *args)
        if code < 0:
            raise SchedulerError(code)
        return code

    def _release(self, pointer) -> None:
        self._method(pointer, RELEASE, ctypes.c_ulong, [])(pointer)

    def _object(self, pointer, index, name: str) -> int:
        """The interface returned by a method that takes one name."""
        text, out = self.com.bstr(name), ctypes.c_void_p()
        try:
            self._call(pointer, index, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)], text, ctypes.byref(out))
        finally:
            self.com.free(text)
        if not out.value:
            raise SchedulerError(0x80004003)                        # E_POINTER: a success without an object is none
        return out.value

    def _string(self, pointer, index, *before) -> str:
        """The BSTR returned by a method (``before``: its LONG arguments), copied then freed."""
        out = ctypes.c_void_p()
        self._call(pointer, index, [*[ctypes.c_int32] * len(before), ctypes.POINTER(ctypes.c_void_p)], *before,
                   ctypes.byref(out))
        try:
            return self.com.text(out.value)
        finally:
            if out.value:
                self.com.free(out.value)

    # ---- the operations ----
    def read(self, name: str):
        """None when no task has this name; else its XML, state, activation, last result, owner and ACEs."""
        try:
            task = self._object(self._folder, FOLDER_GET_TASK, name)
        except SchedulerError as exc:
            if exc.code == "not_found":
                return None
            raise
        try:
            state, enabled, result = ctypes.c_int(), ctypes.c_short(), ctypes.c_int32()
            self._call(task, TASK_STATE, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(state))
            self._call(task, TASK_ENABLED, [ctypes.POINTER(ctypes.c_short)], ctypes.byref(enabled))
            self._call(task, TASK_LAST_RESULT, [ctypes.POINTER(ctypes.c_int32)], ctypes.byref(result))
            return {"xml": self._string(task, TASK_XML), "state": STATES.get(state.value, "unknown"),
                    "enabled": bool(enabled.value), "last_result": result.value & 0xFFFF_FFFF,
                    **self.descriptor(self._string(task, TASK_SECURITY, OWNER_AND_DACL))}
        finally:
            self._release(task)

    def register(self, name: str, xml: str, sddl: str) -> int:
        """Create the task (``TASK_CREATE``: an existing name is ``already_exists``, nothing replaced), for the
        interactive token of the user its XML names, with no password. Returns the HRESULT: 0, or a warning (positive)
        such as ``SCHED_S_SOME_TRIGGERS_FAILED``."""
        held, out = [], ctypes.c_void_p()
        try:
            for value in (name, xml, sddl):              # each one freed below, even when a later allocation fails
                held.append(self.com.bstr(value))
            path, text, descriptor = held
            code = self._call(self._folder, FOLDER_REGISTER_TASK,
                              [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, VARIANT, VARIANT, ctypes.c_int, VARIANT,
                               ctypes.POINTER(ctypes.c_void_p)],
                              path, text, TASK_CREATE, VARIANT(), VARIANT(), TASK_LOGON_INTERACTIVE_TOKEN,
                              VARIANT(vt=VT_BSTR, value=descriptor), ctypes.byref(out))
        finally:
            for pointer in held:
                self.com.free(pointer)
        if out.value:
            self._release(out.value)
        return code

    def run(self, name: str) -> int:
        """Ask for a start on demand. The HRESULT, never a proof: S_OK is also the answer when an instance still runs and
        the new one is ignored ([MS-TSCH], SchRpcRun), S_FALSE means a failure."""
        task, out = self._object(self._folder, FOLDER_GET_TASK, name), ctypes.c_void_p()
        try:
            code = self._call(task, TASK_RUN, [VARIANT, ctypes.POINTER(ctypes.c_void_p)], VARIANT(vt=VT_NULL),
                              ctypes.byref(out))
            if out.value:
                self._release(out.value)
            return code
        finally:
            self._release(task)

    def delete(self, name: str) -> None:
        text = self.com.bstr(name)
        try:
            self._call(self._folder, FOLDER_DELETE_TASK, [ctypes.c_void_p, ctypes.c_int32], text, 0)
        finally:
            self.com.free(text)


# ---------------------------------------------------------------------------------------------- the stop event
EVENT_PREFIX = "Global\\memory-os-ai.stop."
EVENT_ALL_ACCESS = 0x001F_0003
ERROR_FILE_NOT_FOUND, ERROR_ALREADY_EXISTS = 2, 183


def new_event_name() -> str:
    """``Global\\``: the same user can stop the server from another of his sessions (ssh, remote desktop); creating an event
    there needs no privilege (only file mappings and symbolic links do). 128 random bits: nobody can take it first."""
    return EVENT_PREFIX + secrets.token_hex(16)


def event_sddl(sid: str) -> str:
    """Owner this user; protected DACL; one ACE, this user's SID. No SYSTEM, no Administrators, no Everyone."""
    return f"O:{sid}D:P(A;;{EVENT_ALL_ACCESS:#x};;;{sid})"


# BOOL is a 32-bit int, a HANDLE a pointer.
KERNEL32_SIGNATURES = {
    "CreateEventW": (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int32, ctypes.c_int32, ctypes.c_wchar_p]),
    "OpenEventW": (ctypes.c_void_p, [ctypes.c_uint32, ctypes.c_int32, ctypes.c_wchar_p]),
    "SetEvent": (ctypes.c_int32, [ctypes.c_void_p]),
    "CloseHandle": (ctypes.c_int32, [ctypes.c_void_p]),
    "WaitForSingleObject": (ctypes.c_uint32, [ctypes.c_void_p, ctypes.c_uint32]),
    "AttachConsole": (ctypes.c_int32, [ctypes.c_uint32]),
    "FreeConsole": (ctypes.c_int32, []),
    "GenerateConsoleCtrlEvent": (ctypes.c_int32, [ctypes.c_uint32, ctypes.c_uint32]),
}
CTRL_BREAK_EVENT = 1                      # 0, CTRL_C_EVENT, cannot be limited to a process group (Windows Console documentation)


def _kernel32():
    if not _winfs.WINDOWS:
        raise OSError(errno.ENOSYS, "named events exist only on Windows")
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, (restype, argtypes) in KERNEL32_SIGNATURES.items():
        declared(dll, name, restype, argtypes)
    return dll


class StopEvent:
    """The event the supervisor creates and waits for. An event of that name that already exists is refused, never
    shared. The object disappears with the last handle: a supervisor that is gone leaves no channel behind."""

    def __init__(self, name: str):
        self._k32, self.name, self._handle = _kernel32(), name, None
        descriptor = _winfs._Descriptor(event_sddl(_winfs.current_sid()))
        try:
            ctypes.set_last_error(0)
            handle = self._k32.CreateEventW(ctypes.byref(descriptor.attributes), True, False, name)
            error = ctypes.get_last_error()
        finally:
            descriptor.close()
        if handle and error == ERROR_ALREADY_EXISTS:
            self._k32.CloseHandle(handle)
            raise FileExistsError(errno.EEXIST, "an event of this name already exists")
        if not handle:
            raise ctypes.WinError(error)
        self._handle = handle

    def wait(self, timeout: float) -> bool:
        result = self._k32.WaitForSingleObject(self._handle, max(0, int(timeout * 1000)))
        if result not in (0, 0x102):                                # WAIT_OBJECT_0, WAIT_TIMEOUT
            raise ctypes.WinError(ctypes.get_last_error())
        return result == 0

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            self._k32.CloseHandle(handle)


def signal_stop(name: str) -> bool:
    """Set the event ``name`` (right EVENT_MODIFY_STATE only); False when it does not exist: nothing waits for it."""
    if not name.startswith(EVENT_PREFIX):
        raise ValueError("not a stop event of this product")
    k32 = _kernel32()
    handle = k32.OpenEventW(0x2, False, name)
    if not handle:
        error = ctypes.get_last_error()
        if error == ERROR_FILE_NOT_FOUND:
            return False
        raise ctypes.WinError(error)
    try:
        if not k32.SetEvent(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        k32.CloseHandle(handle)


def send_ctrl_break(pid: int) -> None:
    """Ctrl+Break to the process group ``pid`` leads, through ITS console: this process joins that console for the time of
    the call (a process has at most one: its own, if any, is left first). ``OSError`` when the child has no console yet
    or is gone: nothing was sent."""
    k32 = _kernel32()
    k32.FreeConsole()
    if not k32.AttachConsole(pid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not k32.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, pid):     # this group only
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k32.FreeConsole()
