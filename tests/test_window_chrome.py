"""Native Windows checks for the first visible Tk wrapper, not a focus retry."""
from __future__ import annotations

import ctypes
import sys
import tempfile
import tkinter as tk
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

from yt_downloader.ui_theme import COLORS, enable_dark_title_bar


@unittest.skipUnless(sys.platform == "win32", "Native DWM title bars require Windows")
class WindowChromeTests(unittest.TestCase):
    def setUp(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetActiveWindow.restype = wintypes.HWND
        self.user32.SetActiveWindow.argtypes = [wintypes.HWND]
        self.user32.SetActiveWindow.restype = wintypes.HWND
        self.dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        self.dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                                 ctypes.c_void_p, wintypes.DWORD]
        self.dwm.DwmGetWindowAttribute.restype = ctypes.c_long

    def read_attribute(self, window, attribute):
        hwnd = self.user32.GetAncestor(window.winfo_id(), 2)
        value = wintypes.DWORD()
        result = self.dwm.DwmGetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        self.assertGreaterEqual(result, 0, f"DwmGetWindowAttribute({attribute}) failed: {result:#x}")
        return value.value

    def check_dark(self, window):
        self.assertEqual(self.read_attribute(window, 20), 1)
        if sys.getwindowsversion().build >= 22000:
            # Compare Win32 BGR bytes directly to palette RGB, independent of
            # the production conversion helper.
            for attribute, color in ((35, COLORS["bg"]), (36, COLORS["text"])):
                value = self.read_attribute(window, attribute)
                actual_rgb = f"#{value & 255:02X}{(value >> 8) & 255:02X}{(value >> 16) & 255:02X}"
                self.assertEqual(actual_rgb, color)

    def test_hidden_wrapper_is_dark_before_and_at_first_map(self):
        window = tk.Tk()
        self.addCleanup(window.destroy)
        window.withdraw()
        window.attributes("-alpha", 0.0)
        window.geometry("320x160")
        window.update_idletasks()
        self.assertFalse(window.winfo_ismapped())
        result = enable_dark_title_bar(window)
        self.assertTrue(result.dark_mode_applied, result)
        self.assertTrue(result.frame_refreshed, result)
        self.assertIsNone(result.error)
        self.assertEqual(result.hwnd, self.user32.GetAncestor(window.winfo_id(), 2))
        self.assertNotEqual(result.hwnd, window.winfo_id())
        self.check_dark(window)
        mapped_values = []
        window.bind("<Map>", lambda event: mapped_values.append(self.read_attribute(window, 20))
                    if event.widget is window else None)
        window.deiconify()
        window.update()
        self.assertEqual(mapped_values, [1])

    def test_app_applies_native_theme_before_showing_its_first_frame(self):
        from yt_downloader.ui import App

        before_show = []
        first_map = []
        original_show = tk.Tk.deiconify

        def inspect_then_show(window):
            before_show.append((window.state(), self.read_attribute(window, 20)))
            window.bind("<Map>", lambda event: first_map.append(self.read_attribute(window, 20))
                        if event.widget is window else None, add="+")
            return original_show(window)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(tk.Tk, "deiconify", inspect_then_show):
                app = App(config_path=Path(tmp) / "settings.json", hidden=True)
            try:
                app.update()
                self.assertEqual(before_show, [("withdrawn", 1)])
                self.assertEqual(first_map, [1])
                self.check_dark(app)
            finally:
                app.destroy()

    def test_frame_refresh_keeps_geometry_focus_and_dark_state(self):
        window = tk.Tk()
        self.addCleanup(window.destroy)
        window.withdraw()
        window.attributes("-alpha", 0.0)
        window.geometry("320x160+40+40")
        window.update_idletasks()
        enable_dark_title_bar(window)
        window.deiconify()
        other = tk.Toplevel(window)
        other.attributes("-alpha", 0.0)
        other.geometry("180x100+400+40")
        window.update()

        self.user32.SetActiveWindow(self.user32.GetAncestor(window.winfo_id(), 2))
        window.update()
        self.check_dark(window)
        other_hwnd = self.user32.GetAncestor(other.winfo_id(), 2)
        self.user32.SetActiveWindow(other_hwnd)
        # Assert this UI thread's activation, not global foreground ownership:
        # an unrelated desktop process or user may change the latter mid-test.
        focused_before = self.user32.GetActiveWindow()
        geometry_before = window.geometry()
        self.assertEqual(focused_before, other_hwnd)
        result = enable_dark_title_bar(window)
        self.assertTrue(result.frame_refreshed, result)
        self.assertEqual(self.user32.GetActiveWindow(), focused_before)
        self.assertEqual(window.geometry(), geometry_before)
        self.check_dark(window)
        self.user32.SetActiveWindow(self.user32.GetAncestor(window.winfo_id(), 2))
        window.update()
        self.check_dark(window)

    def test_unavailable_native_api_returns_diagnostic_without_crashing(self):
        with patch("ctypes.WinDLL", side_effect=OSError("DWM unavailable")):
            result = enable_dark_title_bar(object())
        self.assertFalse(result.dark_mode_applied)
        self.assertIn("DWM unavailable", result.error)


if __name__ == "__main__":
    unittest.main()
