"""Simulate Windows results without starting a real verification request."""
import ctypes as ct
import unittest
from unittest.mock import patch

from yt_downloader import windows_hello as hello
from yt_downloader.contracts import AppError


class WindowsHelloTests(unittest.TestCase):
    def test_only_verified_succeeds(self):
        for result in (0, 1, 2, 3, 4, 5, 6, 99, -1, None, False):
            with self.subTest(result=result), patch.object(hello, "_request", return_value=result) as request:
                if type(result) is int and result == 0:
                    self.assertIsNone(hello.verify(123))
                else:
                    with self.assertRaises(AppError) as error:
                        hello.verify(123)
                    self.assertEqual(error.exception.code, "POLICY_DENIED" if result in (5, 6) else "UNAVAILABLE")
                request.assert_called_once_with(123)

    def test_invalid_window_and_native_errors(self):
        with patch.object(hello, "_request", side_effect=OSError("private detail")) as request:
            for hwnd in (None, False, 0, -1, 2 ** 80):
                with self.assertRaises(AppError):
                    hello.verify(hwnd)
            request.assert_not_called()
            with self.assertRaises(AppError) as error:
                hello.verify(123)
            self.assertEqual(error.exception.code, "UNAVAILABLE")
            self.assertNotIn("private detail", str(error.exception))

    def test_hresult_failures(self):
        for hr, code in ((0x800704C7, "POLICY_DENIED"), (-2147467260, "POLICY_DENIED"),
                         (0x80004005, "UNAVAILABLE")):
            with self.assertRaises(AppError) as error:
                hello._check(hr)
            self.assertEqual(error.exception.code, code)

    def test_async_status_and_result(self):
        def simulate(obj, slot, out):
            ct.cast(out, ct.POINTER(ct.c_int32))[0] = next(values)
            return 0

        with patch.object(hello, "_call", side_effect=simulate), patch.object(hello.time, "sleep"):
            values = iter((0, 1, 4))
            self.assertEqual(hello._wait("operation", "info"), 4)
            values = iter((2,))
            self.assertEqual(hello._wait("operation", "info"), 6)
            values = iter((3, -2147467260))
            with self.assertRaises(AppError) as error:
                hello._wait("operation", "info")
            self.assertEqual(error.exception.code, "POLICY_DENIED")

    def test_timeout_cancels(self):
        def started(obj, slot, out=None):
            if out is not None:
                ct.cast(out, ct.POINTER(ct.c_int32))[0] = 0
            return 0

        with patch.object(hello, "_call", side_effect=started) as call, \
                patch.object(hello.time, "monotonic", side_effect=(0, 121)):
            with self.assertRaises(AppError) as error:
                hello._wait("operation", "info")
            self.assertEqual(error.exception.code, "POLICY_DENIED")
            call.assert_called_with("info", 9)

    def test_non_windows_never_activates(self):
        with patch.object(hello.sys, "platform", "linux"), patch.object(hello, "_factory") as factory:
            with self.assertRaises(AppError) as error:
                hello.verify(123)
            self.assertEqual(error.exception.code, "UNAVAILABLE")
            factory.assert_not_called()
