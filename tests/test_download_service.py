from __future__ import annotations

import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_downloader.config import AppConfig
from yt_downloader.download_service import DownloadService
from yt_downloader.tool_access import tool_access


class DownloadServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.logs = queue.Queue()

    def run_fake(self, behavior, *, cancel=None, dry_run=False):
        class Engine:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def download(self, urls):
                return behavior(self.options)

        return DownloadService(self.root, self.logs, engine_factory=Engine).run(
            AppConfig(), ["https://example.test/video"], cancel_event=cancel, dry_run=dry_run)

    def test_nonzero_return_is_failure_even_without_exception(self):
        result = self.run_fake(lambda options: 1)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.return_code, 1)

    def test_readers_coexist_and_update_cannot_run_during_download(self):
        def inspect(options):
            with tool_access(self.root, exclusive=False):
                with self.assertRaisesRegex(RuntimeError, "using these tools"):
                    with tool_access(self.root, exclusive=True):
                        self.fail("tools could change during a download")
            return 0
        self.assertEqual(self.run_fake(inspect).status, "success")
        with tool_access(self.root, exclusive=True):
            self.assertEqual(self.run_fake(inspect).status, "error")
        self.assertEqual(self.run_fake(inspect).status, "success")

    def test_macos_download_uses_bundled_native_tools(self):
        resources = self.root / "bundle"
        tools = resources / "tools"
        tools.mkdir(parents=True)
        for name in ("deno", "ffmpeg", "ffprobe"):
            (tools / name).write_bytes(b"native binary")

        def inspect_options(options):
            self.assertEqual(options["js_runtimes"]["deno"]["path"], str(tools / "deno"))
            self.assertEqual(options["ffmpeg_location"], str(tools))
            return 0

        with patch("yt_downloader.app_paths.sys.platform", "darwin"), \
                patch("yt_downloader.app_paths.sys._MEIPASS", str(resources), create=True):
            self.assertEqual(self.run_fake(inspect_options, dry_run=True).status, "success")

    def test_engine_logged_error_is_not_hidden_by_zero_return(self):
        def fail(options):
            options["logger"].error("Extraction failed")
            return 0
        result = self.run_fake(fail)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.errors, 1)

    def test_warning_is_distinct_from_clean_success(self):
        def warn(options):
            options["logger"].warning("Audio language unavailable")
            options["logger"].warning("Audio language unavailable")
            return 0
        result = self.run_fake(warn)
        self.assertEqual(result.status, "warning")
        self.assertEqual(result.warnings, 1)

    def test_cancel_before_start_does_not_create_engine_or_output(self):
        cancelled = threading.Event()
        cancelled.set()
        factory = Mock()
        result = DownloadService(self.root, self.logs, engine_factory=factory).run(
            AppConfig(), ["url"], cancel_event=cancelled)
        self.assertEqual(result.status, "cancelled")
        factory.assert_not_called()
        self.assertFalse((self.root / "downloads").exists())

    def test_cancel_from_progress_stops_worker(self):
        cancelled = threading.Event()
        def downloading(options):
            cancelled.set()
            options["progress_hooks"][0]({"status": "downloading"})
            self.fail("Cancellation did not interrupt the engine")
        result = self.run_fake(downloading, cancel=cancelled)
        self.assertEqual(result.status, "cancelled")

    def test_cancel_from_match_filter_catches_entries_without_download_progress(self):
        cancelled = threading.Event()
        def extracting(options):
            cancelled.set()
            options["match_filter"]({}, incomplete=True)
            self.fail("Cancellation did not interrupt extraction")
        self.assertEqual(self.run_fake(extracting, cancel=cancelled).status, "cancelled")

    def test_incomplete_stream_hooks_do_not_count_completed_media(self):
        def incomplete(options):
            options["progress_hooks"][0]({"status": "finished", "filename": "audio.m4a"})
            options["postprocessor_hooks"][0]({"status": "finished", "postprocessor": "FFmpegMerger",
                                               "info_dict": {"filepath": "video.mp4"}})
            return 0
        result = self.run_fake(incomplete)
        self.assertEqual(result.completed_media, 0)
        self.assertIn("No new media", result.detail)


if __name__ == "__main__":
    unittest.main()
