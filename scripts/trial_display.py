"""사용자가 요청한 화면 진단 전용 Win32 조회. 창 이동·활성화·클릭·키 입력은 하지 않는다."""

import ctypes
from ctypes import wintypes
import os


def assess(snapshot, pinned_pid=None, expected=None):
    """현재 HWND/PID·위치·DPI와 클릭 지점의 최상위 창을 검증한다."""
    window = snapshot["window"]
    if not snapshot["monitors"] or not window["dpi"] or any(m["scale_percent"] is None for m in snapshot["monitors"]):
        return False, "모니터 또는 배율 정보를 확인하지 못했어요"
    if window["process_name"].lower() != "chrome.exe" or window["minimized"]:
        return False, "대상 Chrome이 없거나 최소화되어 있어요"
    if pinned_pid is not None and window["pid"] != pinned_pid:
        return False, "대상 창의 프로세스가 바뀌었어요"
    if len(window.get("monitor_indices", [])) != 1:
        return False, "대상 창이 여러 모니터에 걸쳐 있거나 모니터를 확인하지 못했어요"
    if expected is not None and (window["bounds"] != expected["bounds"] or window["dpi"] != expected["dpi"]
            or window.get("monitor_indices") != expected.get("monitor_indices")):
        return False, "화면 확인 뒤 창 위치·크기·배율이 바뀌었어요"
    point = snapshot.get("point")
    if point:
        left, top, right, bottom = window["bounds"]
        if not (left <= point["screen_x"] < right and top <= point["screen_y"] < bottom):
            return False, "클릭 지점이 대상 창 밖이에요"
        if point["root_hwnd"] != window["hwnd"] or point["pid"] != window["pid"]:
            return False, "클릭 지점에 다른 창이 있어요"
    return True, "대상 창과 좌표 확인됨"


def inspect_display(hwnd, x=None, y=None):
    if os.name != "nt":
        raise RuntimeError("화면 위치·모니터 진단은 Windows 호스트에서만 지원해요")
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
    user.IsWindow.argtypes = [wintypes.HWND]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.IsIconic.argtypes = [wintypes.HWND]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetDpiForWindow.argtypes = [wintypes.HWND]
    user.GetDpiForWindow.restype = wintypes.UINT
    user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    shcore.GetScaleFactorForMonitor.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]

    def pid_of(handle):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        return pid.value

    def process_name(pid):
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return "unknown"
        try:
            size = wintypes.DWORD(32768)
            path = ctypes.create_unicode_buffer(size.value)
            if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                return "unknown"
            return os.path.basename(path.value)
        finally:
            kernel.CloseHandle(handle)

    # 이 진단 스레드에서만 물리 좌표를 읽고 즉시 복원. 시스템 배율 설정은 바꾸지 않는다.
    previous = user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    if not previous:
        raise RuntimeError("물리 화면 좌표를 읽을 DPI 문맥을 확인하지 못했어요")
    try:
        monitors = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                           ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        @callback_type
        def monitor_callback(handle, dc, rect_ptr, data):
            rect = rect_ptr.contents
            scale = ctypes.c_int()
            result = shcore.GetScaleFactorForMonitor(handle, ctypes.byref(scale))
            monitors.append({"bounds": [rect.left, rect.top, rect.right, rect.bottom],
                             "resolution": [rect.right - rect.left, rect.bottom - rect.top],
                             "scale_percent": scale.value if result == 0 else None})
            return True

        user.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), callback_type, wintypes.LPARAM]
        if not user.EnumDisplayMonitors(None, None, monitor_callback, 0):
            raise RuntimeError("모니터 목록을 읽지 못했어요")
        if not user.IsWindow(hwnd):
            return {"monitors": monitors, "window": {"hwnd": hwnd, "pid": 0, "process_name": "missing",
                    "bounds": [0, 0, 0, 0], "dpi": 0, "minimized": False}}
        rect = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise RuntimeError("대상 창의 위치를 읽지 못했어요")
        pid = pid_of(hwnd)
        dpi = user.GetDpiForWindow(hwnd)
        outer_bounds = [rect.left, rect.top, rect.right, rect.bottom]
        # Chrome 캡처는 보이지 않는 resize 테두리를 제외하므로 DWM의 보이는 프레임을 사용한다.
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        frame = wintypes.RECT()
        if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(frame), ctypes.sizeof(frame)) == 0:
            rect = frame
        window = {"hwnd": hwnd, "pid": pid, "process_name": process_name(pid),
                  "bounds": [rect.left, rect.top, rect.right, rect.bottom], "dpi": dpi,
                  "outer_bounds": outer_bounds,
                  "minimized": bool(user.IsIconic(hwnd))}
        window["monitor_indices"] = [index for index, monitor in enumerate(monitors)
            if max(rect.left, monitor["bounds"][0]) < min(rect.right, monitor["bounds"][2])
            and max(rect.top, monitor["bounds"][1]) < min(rect.bottom, monitor["bounds"][3])]
        result = {"monitors": monitors, "window": window}
        if x is not None and y is not None:
            screen_x, screen_y = rect.left + x, rect.top + y
            under = user.WindowFromPoint(wintypes.POINT(screen_x, screen_y))
            root = user.GetAncestor(under, 2) if under else None
            result["point"] = {"screen_x": screen_x, "screen_y": screen_y,
                               "root_hwnd": int(root or 0), "pid": pid_of(root) if root else 0}
        return result
    finally:
        user.SetThreadDpiAwarenessContext(previous)
