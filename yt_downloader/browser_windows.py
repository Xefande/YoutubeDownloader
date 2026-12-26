"""Track foreground browser windows without reading titles or browser data."""
import ctypes
import os
import threading
from ctypes import wintypes as wt

_FOREGROUND = 3
_prototype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_CALLBACK = _prototype(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG,
                              wt.LONG, wt.DWORD, wt.DWORD)
_ENUM = _prototype(wt.BOOL, wt.HWND, wt.LPARAM)
_live = set()  # Windows may still call a hook if unhooking fails.


def _api(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


class BrowserWindows:
    def __init__(self):
        self._lock = threading.Lock()
        self._windows = {}
        self._active = False
        self._hook = None
        self._callback = _CALLBACK(self._event)

    def start(self):
        if self._active or self._hook:
            return
        try:
            self._user = ctypes.WinDLL("user32")
            self._active = True
            install = _api(self._user, "SetWinEventHook", wt.HANDLE, wt.DWORD, wt.DWORD,
                           wt.HMODULE, _CALLBACK, wt.DWORD, wt.DWORD, wt.DWORD)
            self._hook = install(_FOREGROUND, _FOREGROUND, None, self._callback, 0, 0, 0)
            if self._hook:
                _live.add(self)
        except (AttributeError, OSError, ctypes.ArgumentError):
            self._active = False

    def close(self):
        with self._lock:
            self._active = False
            self._windows.clear()
        if self._hook:
            try:
                if _api(self._user, "UnhookWinEvent", wt.BOOL, wt.HANDLE)(self._hook):
                    self._hook = None
                    _live.discard(self)
            except (AttributeError, OSError, ctypes.ArgumentError):
                pass

    def _event(self, hook, event, hwnd, obj, child, thread, timestamp):
        if not self._active or not hwnd or event != _FOREGROUND:
            return
        try:
            browser = browser_for_window(hwnd)
            with self._lock:
                self._windows.pop(hwnd, None)
                if self._active and browser:
                    self._windows[hwnd] = browser
                    if len(self._windows) > 32:
                        self._windows.pop(next(iter(self._windows)))
        except Exception:
            return

    def recent(self):
        candidates = self.candidates()
        return candidates[0][1] if candidates else None

    def candidates(self) -> list[tuple[int, str]]:
        try:
            with self._lock:
                if not self._active:
                    return []
                windows = list(reversed(self._windows.items()))
            observed = {hwnd: name for hwnd, name in windows if browser_for_window(hwnd) == name}
            visible = {}
            minimized = {}
            iconic = _api(self._user, "IsIconic", wt.BOOL, wt.HWND)

            @_ENUM
            def visit(hwnd, data):
                try:
                    if hwnd not in observed:
                        browser = browser_for_window(hwnd)
                        if browser:
                            group = minimized if iconic(hwnd) else visible
                            group[hwnd] = browser
                    return True
                except Exception:
                    return False

            _api(self._user, "EnumWindows", wt.BOOL, _ENUM, wt.LPARAM)(visit, 0)
            return list((observed | visible | minimized).items()) if self._active else []
        except Exception:
            return []


def browser_for_window(hwnd: int, expected_path=None) -> str | None:
    try:
        return _identify(hwnd, expected_path)
    except Exception:
        return None


def _identify(hwnd, expected_path):
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    name = ctypes.create_unicode_buffer(64)
    _api(user, "GetClassNameW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)(hwnd, name, len(name))
    if name.value != "Chrome_WidgetWin_1":
        return None
    if not _api(user, "IsWindowVisible", wt.BOOL, wt.HWND)(hwnd):
        return None
    # Menus, permission bubbles and floating Chrome widgets share the browser
    # class name, but they are not independent, selectable profile windows.
    if _api(user, "GetWindowLongW", wt.LONG, wt.HWND, ctypes.c_int)(hwnd, -20) & (8 | 0x80):
        return None
    if _api(user, "GetWindow", wt.HWND, wt.HWND, wt.UINT)(hwnd, 4):  # GW_OWNER
        return None
    cloaked = wt.DWORD()
    attribute = _api(ctypes.WinDLL("dwmapi"), "DwmGetWindowAttribute", wt.LONG,
                     wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
    if attribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) or cloaked.value:
        return None
    pid = wt.DWORD()
    if not _api(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))(
            hwnd, ctypes.byref(pid)):
        return None
    handle = _api(kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)(0x1000, False, pid.value)
    if not handle:
        return None
    try:
        size = wt.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        query = _api(kernel, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                     wt.LPWSTR, ctypes.POINTER(wt.DWORD))
        if query(handle, 0, path, ctypes.byref(size)):
            if expected_path and os.path.normcase(path.value) != os.path.normcase(str(expected_path)):
                return None
            return {"chrome.exe": "Chrome", "msedge.exe": "Edge"}.get(os.path.basename(path.value).lower())
    finally:
        _api(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)(handle)
    return None
