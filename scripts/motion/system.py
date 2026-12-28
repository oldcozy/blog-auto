"""메모리·우선순위(표준 라이브러리만). Windows와 리눅스에서 같은 이름으로 쓴다."""

import os
import shutil
import subprocess
import sys
import time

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
    _k32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    _k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)

    def _created(handle):
        made, *rest = (wintypes.FILETIME() for _ in range(4))
        ok = _k32.GetProcessTimes(handle, ctypes.byref(made), *(ctypes.byref(r) for r in rest))
        return (made.dwHighDateTime << 32) | made.dwLowDateTime if ok else 0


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


def remote_session():
    """원격 데스크톱(mstsc)으로 접속한 창인가. 이때는 Windows가 그래픽카드 대신 원격용 화면을 써서 OpenGL이 안 잡힐 수 있다."""
    return bool(WINDOWS and ctypes.windll.user32.GetSystemMetrics(0x1000))  # SM_REMOTESESSION


def born(pid):
    """그 프로세스가 시작한 때(비교용 숫자). 번호는 다시 쓰이므로 같은 프로세스인지 이것으로 가린다. 없으면 0."""
    try:
        if WINDOWS:
            handle = _k32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return 0
            try:
                return _created(handle)
            finally:
                _k32.CloseHandle(handle)
        with open(f"/proc/{int(pid)}/stat", encoding="ascii", errors="replace") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return 0


def me():
    """이 프로세스의 (번호, 시작한 때). Windows의 venv python.exe는 진짜 파이썬을 따로 띄우는 실행기라 부모가 아는 번호와 다르다."""
    return os.getpid(), born(os.getpid())


def stop(pid, birth, wait=5):
    """birth에 시작한 그 프로세스가 아직 돌고 있을 때만 끄고, 끝날 때까지 잠깐 기다린다(잡고 있던 파일이 풀리게)."""
    if not birth:
        return
    try:
        if WINDOWS:
            handle = _k32.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, int(pid))  # QUERY_LIMITED | TERMINATE | SYNCHRONIZE
            if not handle:
                return
            try:
                if _created(handle) == birth:
                    _k32.TerminateProcess(handle, 1)
                    _k32.WaitForSingleObject(handle, int(wait * 1000))
            finally:
                _k32.CloseHandle(handle)
            return
        if born(pid) == birth:
            os.kill(pid, 9)
            until = time.monotonic() + wait
            while born(pid) == birth and used_mb(pid) and time.monotonic() < until:
                time.sleep(.05)
    except OSError:
        pass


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


def gpu_heat():
    """NVIDIA 그래픽 온도(도). 모르면 None."""
    tool = shutil.which("nvidia-smi")
    if not tool:
        return None
    try:
        done = subprocess.run([tool, "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                              timeout=10, stdin=subprocess.DEVNULL, **popen_flags())
        return max(int(v) for v in done.stdout.split())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
