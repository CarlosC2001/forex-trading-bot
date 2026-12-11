"""Windows process guard for the read-only MT5 helper."""

import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes


class _BasicJobLimits(ctypes.Structure):
    _fields_ = [
        ("per_process_time", ctypes.c_int64), ("per_job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class TerminalChanged(RuntimeError):
    pass


def _windows_calls():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    filetime = ctypes.POINTER(wintypes.FILETIME)
    pdword = ctypes.POINTER(dword)
    signatures = {
        "CreateJobObjectW": (handle, (ctypes.c_void_p, wintypes.LPCWSTR)),
        "SetInformationJobObject": (boolean, (handle, ctypes.c_int, ctypes.c_void_p, dword)),
        "AssignProcessToJobObject": (boolean, (handle, handle)),
        "GetCurrentProcess": (handle, ()),
        "CloseHandle": (boolean, (handle,)),
        "OpenProcess": (handle, (dword, boolean, dword)),
        "WaitForSingleObject": (dword, (handle, dword)),
        "GetProcessTimes": (boolean, (handle, filetime, filetime, filetime, filetime)),
        "QueryFullProcessImageNameW": (boolean, (handle, dword, wintypes.LPWSTR, pdword)),
        "ProcessIdToSessionId": (boolean, (dword, pdword)),
    }
    for name, (result, args) in signatures.items():
        call = getattr(kernel, name)
        call.restype, call.argtypes = result, args
    return kernel


def _require(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def guarded_terminal(pid, expected_path, started_filetime):
    """Verify the original process and disallow child launches by this helper."""
    kernel = _windows_calls()
    process = kernel.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    _require(process)
    try:
        creation, exit_time, cpu_kernel, cpu_user = (wintypes.FILETIME() for _ in range(4))
        _require(kernel.GetProcessTimes(process, *(ctypes.byref(t) for t in
                                                   (creation, exit_time, cpu_kernel, cpu_user))))
        filetime = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
        actual = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(actual))
        _require(kernel.QueryFullProcessImageNameW(process, 0, actual, ctypes.byref(length)))
        own_session, terminal_session = wintypes.DWORD(), wintypes.DWORD()
        _require(kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(own_session)))
        _require(kernel.ProcessIdToSessionId(pid, ctypes.byref(terminal_session)))
        if (filetime != started_filetime or own_session.value != terminal_session.value
                or os.path.normcase(os.path.normpath(actual.value)) != os.path.normcase(os.path.normpath(expected_path))):
            raise TerminalChanged("original_terminal_identity_changed")

        def require_running():
            if kernel.WaitForSingleObject(process, 0) != 258:  # WAIT_TIMEOUT: still running
                raise TerminalChanged("original_terminal_no_longer_running")

        require_running()
        job = kernel.CreateJobObjectW(None, None)
        _require(job)
        try:
            limits = _BasicJobLimits(flags=0x8, active_process_limit=1)
            # JobObjectBasicLimitInformation=2. Only Python joins the job.
            # No breakaway flags, so the API cannot create a terminal child.
            _require(kernel.SetInformationJobObject(job, 2, ctypes.byref(limits), ctypes.sizeof(limits)))
            _require(kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()))
            require_running()
            yield require_running
        finally:
            kernel.CloseHandle(job)
    finally:
        kernel.CloseHandle(process)
