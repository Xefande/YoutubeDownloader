import unittest
from unittest.mock import Mock, patch

from yt_downloader import browser_windows as windows


class BrowserWindowsTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.SetWinEventHook.return_value = 10
        self.api.UnhookWinEvent.return_value = True
        self.api.IsIconic.return_value = False
        self.enterContext(patch.object(windows.ctypes, "WinDLL", return_value=self.api, create=True))
        self.tracker = windows.BrowserWindows()
        self.addCleanup(self.tracker.close)
        self.names = {1: "Chrome", 2: "Edge"}
        self.enterContext(patch.object(windows, "browser_for_window", side_effect=self.names.get))
        self.api.EnumWindows.side_effect = lambda visit, data: all(visit(h, data) for h in (3, 1, 2))

    def test_foreground_priority_and_closed_windows(self):
        self.tracker.start()
        callback = self.api.SetWinEventHook.call_args.args[3]
        for hwnd in (1, 2, 3):
            callback(10, 3, hwnd, 0, 0, 0, 0)
        self.assertEqual(self.tracker.recent(), "Edge")
        self.names[3] = "Chrome"
        self.assertEqual(self.tracker.candidates(), [(2, "Edge"), (1, "Chrome"), (3, "Chrome")])
        del self.names[2]
        self.assertEqual(self.tracker.recent(), "Chrome")
        self.names.clear()
        self.assertIsNone(self.tracker.recent())
        self.tracker.close()
        self.api.UnhookWinEvent.assert_called_once_with(10)
        callback(10, 3, 1, 0, 0, 0, 0)
        self.assertIsNone(self.tracker.recent())

    def test_ten_chrome_windows_and_edge_switch(self):
        self.names.clear()
        self.names.update(dict.fromkeys(range(1, 11), "Chrome"))
        self.names[11] = "Edge"
        self.api.EnumWindows.side_effect = lambda visit, data: all(visit(h, data) for h in range(1, 12))
        self.tracker.start()
        callback = self.api.SetWinEventHook.call_args.args[3]
        self.assertEqual(self.tracker.candidates(), list(self.names.items()))
        for hwnd in (4, 8, 2, 10, 6, 1, 7, 3, 5, 9, 8):
            callback(10, 3, hwnd, 0, 0, 0, 0)
        expected = [(h, "Chrome") for h in (8, 9, 5, 3, 7, 1, 6, 10, 2, 4)]
        edge = (11, "Edge")
        self.assertEqual(self.tracker.candidates(), expected + [edge])
        del self.names[8]
        self.assertEqual(self.tracker.candidates(), expected[1:] + [edge])
        callback(10, 3, 11, 0, 0, 0, 0)
        self.assertEqual(self.tracker.recent(), "Edge")
        self.assertEqual(self.tracker.candidates(), [edge] + expected[1:])
        callback(10, 3, 5, 0, 0, 0, 0)
        self.assertEqual(self.tracker.recent(), "Chrome")
        self.assertEqual(self.tracker.candidates(), [expected[2], edge, expected[1]] + expected[3:])
        self.tracker.close()
        self.api.UnhookWinEvent.assert_called_once_with(10)
        callback(10, 3, 11, 0, 0, 0, 0)
        self.assertEqual(self.tracker.candidates(), [])

    def test_z_order_without_hook(self):
        self.api.SetWinEventHook.return_value = 0
        self.tracker.start()
        self.assertEqual(self.tracker.recent(), "Chrome")
        self.api.IsIconic.side_effect = lambda hwnd: hwnd == 1
        self.assertEqual(self.tracker.recent(), "Edge")
        self.api.IsIconic.side_effect = lambda hwnd: True
        self.assertEqual(self.tracker.recent(), "Chrome")
        self.api.EnumWindows.side_effect = OSError()
        self.assertIsNone(self.tracker.recent())
        self.tracker.close()
        self.api.UnhookWinEvent.assert_not_called()

    def test_failed_setup(self):
        self.api.SetWinEventHook.side_effect = OSError()
        self.tracker.start()
        self.tracker.close()
        self.assertIsNone(self.tracker.recent())
