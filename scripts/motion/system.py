"""메모리·우선순위(표준 라이브러리만). Windows와 리눅스에서 같은 이름으로 쓴다."""

import os
import sys

WINDOWS = sys.platform == "win32"
MB = 1024 * 1024

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
            (name, ctypes.c_ulonglong) for name in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                                    "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]

    class _Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                 "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                 "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD)


def free_mb():
    """지금 바로 쓸 수 있는 물리 메모리(MB). 모르면 None."""
    try:
        if WINDOWS:
            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            return int(status.ullAvailPhys // MB) if _k32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        with open("/proc/meminfo", encoding="ascii") as f:
            return next(int(line.split()[1]) // 1024 for line in f if line.startswith("MemAvailable"))
    except (OSError, StopIteration, ValueError):
        return None


def used_mb(pid):
    """그 프로세스가 지금까지 가장 많이 쓴 물리 메모리(MB, 운영체제가 적어 둔 값이라 순간도 놓치지 않는다). 끝났거나 모르면 0."""
    try:
        if WINDOWS:
            handle = _k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return 0
            try:
                info = _Counters()
                info.cb = ctypes.sizeof(info)
                ok = _k32.K32GetProcessMemoryInfo(handle, ctypes.byref(info), info.cb)
                return int(info.PeakWorkingSetSize // MB) if ok else 0
            finally:
                _k32.CloseHandle(handle)
        with open(f"/proc/{int(pid)}/status", encoding="ascii", errors="replace") as f:
            return next((int(line.split()[1]) // 1024 for line in f if line.startswith("VmHWM")), 0)
    except (OSError, ValueError):
        return 0


def popen_flags():
    """그리는 프로세스와 ffmpeg: 창 없이, 보통보다 낮은 우선순위로(다른 앱을 굶기지 않게)."""
    if WINDOWS:
        return {"creationflags": 0x08000000 | 0x00004000}  # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
    return {}


def lower_priority():
    """리눅스에서 우선순위 낮추기(Windows는 띄울 때 popen_flags로)."""
    if not WINDOWS:
        try:
            os.nice(10)
        except OSError:
            pass
