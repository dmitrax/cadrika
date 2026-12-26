"""What Windows tells about another program only through its own library."""

import ctypes
from ctypes import wintypes

QUERY, TERMINATE = 0x1000, 0x0001
STILL_ACTIVE = 259


def _library():
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    library.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    library.OpenProcess.restype = wintypes.HANDLE
    library.CloseHandle.argtypes = [wintypes.HANDLE]
    library.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    library.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    library.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
        ctypes.POINTER(wintypes.FILETIME) for _ in range(4)
    ]
    return library


def born(pid: int) -> str | None:
    library = _library()
    handle = library.OpenProcess(QUERY, False, pid)
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not library.GetExitCodeProcess(handle, ctypes.byref(code)) or (
            code.value != STILL_ACTIVE
        ):
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not library.GetProcessTimes(handle, *(ctypes.byref(time) for time in times)):
            return None
        return str(times[0].dwHighDateTime << 32 | times[0].dwLowDateTime)
    finally:
        library.CloseHandle(handle)


def kill(pid: int) -> None:
    library = _library()
    handle = library.OpenProcess(TERMINATE, False, pid)
    if handle:
        library.TerminateProcess(handle, 1)
        library.CloseHandle(handle)
