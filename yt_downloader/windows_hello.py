"""Desktop Windows Hello verification on a dedicated worker thread."""
from __future__ import annotations

import ctypes as ct
import sys
import time
from contextlib import ExitStack, contextmanager
from uuid import UUID

from .contracts import AppError

_PTR = ct.c_void_p
# SDK UserConsentVerifierInterop.idl, windows.security.credentials.ui.h and asyncinfo.h.
_INTEROP = UUID("39e050c3-4e74-441a-8dc0-b81104df949c").bytes_le
_OPERATION = UUID("fd596ffd-2318-558f-9dbe-d21df43764a5").bytes_le
_ASYNC_INFO = UUID("00000036-0000-0000-c000-000000000046").bytes_le
_CLASS = "Windows.Security.Credentials.UI.UserConsentVerifier"
_MESSAGE = "Unlock your local YTDownloader profile."
_UNAVAILABLE = "Windows Hello is unavailable. Check your Windows sign-in options and try again."


def _check(hr):
    if hr & 0x80000000:
        if hr & 0xffffffff in (0x800704C7, 0x80004004):  # ERROR_CANCELLED, E_ABORT
            raise AppError("POLICY_DENIED", "Windows Hello verification was cancelled.")
        raise AppError("UNAVAILABLE", _UNAVAILABLE)


def _call(interface, slot, *args):
    # All arguments used here are handles, GUID addresses or output pointers.
    table = ct.cast(interface, ct.POINTER(ct.POINTER(_PTR)))[0]
    method = ct.WINFUNCTYPE(ct.c_int32, _PTR, *([_PTR] * len(args)))(table[slot])
    return method(interface, *args)


def _interface(stack, method, *args):
    obj = _PTR()
    _check(method(*args, ct.byref(obj)))
    if not obj.value:
        raise AppError("UNAVAILABLE", _UNAVAILABLE)
    stack.callback(_call, obj, 2)  # IUnknown.Release
    return obj


@contextmanager
def _factory():
    runtime = ct.WinDLL("combase.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    with ExitStack() as stack:
        _check(runtime.RoInitialize(1))  # RO_INIT_MULTITHREADED
        stack.callback(runtime.RoUninitialize)

        def hstring(text):
            handle = _PTR()
            _check(runtime.WindowsCreateString(ct.c_wchar_p(text), len(text), ct.byref(handle)))
            stack.callback(runtime.WindowsDeleteString, handle)
            return handle

        factory = _interface(stack, runtime.RoGetActivationFactory, hstring(_CLASS), ct.c_char_p(_INTEROP))
        yield stack, factory, hstring(_MESSAGE)


def _wait(operation, info):
    deadline = time.monotonic() + 120
    status = ct.c_int32(-1)
    while True:
        _check(_call(info, 7, ct.byref(status)))  # IAsyncInfo.Status
        if status.value == 1:  # Completed
            result = ct.c_int32(-1)
            _check(_call(operation, 8, ct.byref(result)))  # IAsyncOperation.GetResults
            return result.value
        if status.value == 2:  # Canceled
            return 6
        if status.value == 3:  # Error
            error = ct.c_int32()
            _check(_call(info, 8, ct.byref(error)))
            _check(error.value)
        if status.value != 0:
            raise AppError("UNAVAILABLE", _UNAVAILABLE)
        if time.monotonic() >= deadline:
            _call(info, 9)  # IAsyncInfo.Cancel
            raise AppError("POLICY_DENIED", "Windows Hello verification timed out.")
        time.sleep(0.1)


def supported_os():
    return sys.platform == "win32" and sys.getwindowsversion().build >= 22000


def _request(hwnd):
    if not supported_os():
        raise AppError("UNAVAILABLE", "Windows Hello profile unlock requires Windows build 22000 or newer.")
    with _factory() as (stack, factory, message):
        # IUserConsentVerifierInterop.RequestVerificationForWindowAsync
        operation = _interface(stack, _call, factory, 6, _PTR(hwnd), message, ct.c_char_p(_OPERATION))
        info = _interface(stack, _call, operation, 0, ct.c_char_p(_ASYNC_INFO))
        return _wait(operation, info)


def verify(hwnd: int) -> None:
    """Pass the active top-level window handle. Only Verified grants access."""
    if type(hwnd) is not int or hwnd <= 0 or _PTR(hwnd).value != hwnd:
        raise AppError("UNAVAILABLE", "Windows Hello needs an active app window.")
    try:
        result = _request(hwnd)
    except AppError:
        raise
    except Exception:
        raise AppError("UNAVAILABLE", _UNAVAILABLE) from None
    if type(result) is int and result == 0:
        return
    if result in (5, 6):
        raise AppError("POLICY_DENIED", "Windows Hello verification was cancelled or failed.")
    raise AppError("UNAVAILABLE", {
        1: "No Windows Hello verification device is available.",
        2: "Set up Windows Hello in Windows sign-in options first.",
        3: "Windows Hello is disabled by your device policy.",
        4: "Windows Hello is busy. Try again shortly.",
    }.get(result, _UNAVAILABLE))
