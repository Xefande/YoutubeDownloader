"""Activity shown by the desktop while the job service is pending."""
import gc
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.contracts import snapshot
from yt_downloader.ui import App


class ActivityProgress(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "app", None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "legacy.json"
        isolated = patch.object(app_paths, "DEFAULT_CONFIG_PATH", path)
        isolated.start()
        self.addCleanup(isolated.stop)
        try:
            self.app = App(hidden=True, config_path=path)
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        self.addCleanup(self.app.destroy)
        self.app.withdraw()
        self.app.update_idletasks()
        self.app.txt_urls.insert("1.0", "https://youtu.be/YE7VzlLtp-4")
        service = patch.object(self.app, "call")
        self.call = service.start()
        self.addCleanup(service.stop)

    def log(self):
        return self.app.txt_log.get("1.0", "end-1c").strip()

    def sample(self, phase, downloaded=None, total=None):
        event = dict(phase=phase, index=0, downloaded_bytes=downloaded,
                     total_bytes=total, updated_at="2026-01-01T10:00:00Z")
        self.app.observe(snapshot("download", "job_example1", "running", total=1, progress=event))

    def test_submit_and_probe_before_transfer(self):
        before = self.log()
        self.app.submit(*self.app.request())
        self.call.assert_called_once()
        self.assertIsNone(self.app.job)
        self.assertNotEqual(self.log(), before)
        self.sample("probing")
        self.assertEqual(str(self.app.progress["mode"]), "indeterminate")
        self.assertNotIn("%", self.app.var_status_detail.get())

    def test_latest_transfer_replaces_repeated_poll_lines(self):
        self.app.submit(*self.app.request())
        before = len(self.log().splitlines())
        mib = 1024 ** 2
        for amount in range(1, 51):
            self.sample("fetching", amount * mib, 200 * mib)
        self.assertEqual(str(self.app.progress["mode"]), "determinate")
        self.assertEqual(float(self.app.progress["value"]), 25)
        self.assertTrue(self.log())
        for display in (self.app.var_status_detail.get(), self.log().splitlines()[-1]):
            self.assertRegex(display, r"25(?:\.0+)?%")
            self.assertRegex(display, r"50(?:\.0+)? MiB")
        latest = self.log()
        self.assertLessEqual(len(latest.splitlines()) - before, 10)
        self.sample("fetching", 50 * mib, 200 * mib)
        self.assertEqual(self.log(), latest)
        for phase in ("converting", "fetching"):
            self.sample("fetching", 50 * mib, 200 * mib)
            self.sample(phase, 50 * mib if phase == "fetching" else None)
            self.assertEqual(str(self.app.progress["mode"]), "indeterminate")
            self.assertNotIn("%", self.app.var_status_detail.get())

    def test_motion_stops_and_does_not_overwrite_a_warning(self):
        ui = self.app
        ui.submit(*ui.request())
        self.sample("fetching", 36, 100)
        timer = ui.progress._pulse_timer
        self.assertIn(timer, ui.tk.call("after", "info"))
        ui._log("Keep this warning")
        self.sample("fetching", 39, 100)
        self.assertIn("Keep this warning", self.log())
        ui._clear_log()
        self.sample("fetching", 40, 100)
        self.assertEqual(len(self.log().splitlines()), 1)
        self.assertIn("40%", self.log())
        self.sample("converting")
        self.assertIsNone(ui.progress._pulse_timer)
        self.assertNotIn(timer, ui.tk.call("after", "info"))
        self.sample("fetching", 50, 100)
        timer = ui.progress._pulse_timer
        ui.destroy()
        self.assertNotIn(timer, ui.tk.call("after", "info"))

    def test_cancel_restart_complete_and_destroy(self):
        ui = self.app
        ui.submit(*ui.request())
        self.sample("fetching", 37, 100)
        ui._cancel_download()
        self.assertEqual(self.call.call_args.args[0], "cancel")
        ui.observe(snapshot("download", "job_example1", "cancelled", total=1))
        self.assertIsNone(ui.job_timer)
        self.assertFalse(ui.downloading)
        ui.submit(*ui.request())
        self.assertFalse(ui.cancel_event.is_set())
        self.assertEqual(str(ui.progress["mode"]), "indeterminate")
        self.assertNotIn("37%", ui.var_status_detail.get())
        self.sample("fetching", 37, 100)
        self.assertIn("37%", self.log().splitlines()[-1])
        ui.observe(snapshot("download", "job_example1", "completed", total=1))
        self.assertIsNone(ui.job_timer)
        self.assertEqual(float(ui.progress["value"]), 100)
        ui.submit(*ui.request())
        self.sample("probing")
        pending = ui.job_timer
        self.assertIn(pending, ui.tk.call("after", "info"))
        ui.destroy()
        self.assertNotIn(pending, ui.tk.call("after", "info"))
