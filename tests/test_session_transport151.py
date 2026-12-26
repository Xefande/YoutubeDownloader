"""Network-free regressions for session redirects and exception reporting."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests

from yt_downloader import media_probe, main, ui
from yt_downloader.config import AppConfig
from yt_downloader.contracts import AppError
from yt_downloader.download_service import DownloadService
from yt_downloader.logging_adapter import QueueLogger

MARKER = 'synthetic-only-151-value'
START = 'https://www.youtube.com/watch?v=YE7VzlLtp-4'


def fixture():
    return io.StringIO("# Netscape HTTP Cookie File\n"
                       ".youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n"
                       ".youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n"
                       ".youtube.com\tTRUE\t/\tTRUE\t0\tTEST_ONLY\t" + MARKER + "\n")


def fake_response(request, redirect):
    response = requests.Response()
    response.url, response.request = request.url, request
    response.status_code = 302 if redirect else 200
    if redirect:
        response.headers["Location"] = redirect
    response._content = b'ok'
    response._content_consumed = True
    response.raw = io.BytesIO(b'ok')
    return response


class SessionTransport(unittest.TestCase):
    def redirects(self, target):
        seen = []

        def exchange(request, **_):
            seen.append((request.url, MARKER in request.headers.get("Cookie", "")))
            return fake_response(request, target if len(seen) == 1 else None)

        source = fixture()
        captured = io.StringIO()
        with (redirect_stderr(captured), redirect_stdout(captured),
              patch.object(requests.adapters.HTTPAdapter, "send", side_effect=exchange),
              patch("socket.getaddrinfo", side_effect=AssertionError("network not allowed"))):
            with media_probe.engine({}, source, lambda: None, lambda _: None) as ydl:
                self.assertEqual(list(ydl._request_director.handlers), ["Linked"])
                self.assertIsNot(ydl.params['cookiefile'], source)
                try:
                    with ydl.urlopen(START):
                        pass
                except Exception:
                    if not seen or len(seen) > 1:
                        raise
                ydl.params['cookiefile'].truncate(0)
        self.assertNotIn(MARKER, captured.getvalue())
        self.assertEqual(source.getvalue(), fixture().getvalue())
        return seen

    def test_denies_offsite_downgrade_and_changed_port_before_send(self):
        for target in ('https://external.invalid/', 'http://www.youtube.com/',
                       'https://www.youtube.com:8443/', 'https://www.youtube.com.invalid/'):
            with self.subTest(target=target):
                self.assertEqual(self.redirects(target), [(START, True)])

    def test_allowed_redirect_and_media_host_without_cookie(self):
        for url, cookie in [('https://www.youtube.com/next', True), ('https://a.googlevideo.com/v', False)]:
            self.assertEqual(self.redirects(url), [(START, True), (url, cookie)])

    def test_no_external_hls_or_unguarded_transport_for_linked_download(self):
        with media_probe.engine({}, fixture(), lambda: None, lambda _: None) as ydl:
            with self.assertRaises(AppError):
                ydl.dl("unused", dict(url=START, protocol="m3u8_native"))
            with self.assertRaises(AppError):
                ydl.build_request_director([])

    def test_interrupted_engine_has_no_plaintext_session_artifacts(self):
        script = """
import io, os, sys
from yt_downloader.media_probe import engine
with engine({}, io.StringIO(sys.stdin.read()), lambda: None, lambda event: None) as ydl:
    assert len(ydl.cookiejar) == 3
    ydl.save_cookies()
    os._exit(47)
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                       HOME=tmp, USERPROFILE=tmp, LOCALAPPDATA=tmp, APPDATA=tmp, TEMP=tmp, TMP=tmp)
            command = [sys.executable, "-B", "-c", script]
            self.assertNotIn(MARKER, repr(command))
            result = subprocess.run(command, input=fixture().getvalue().encode(), capture_output=True,
                                    env=env, cwd=tmp, timeout=45)
            self.assertEqual(result.returncode, 47)
            self.assertNotIn(MARKER.encode(), result.stdout + result.stderr)
            for path in Path(tmp).rglob("*"):
                if path.is_file():
                    self.assertNotIn(MARKER.encode(), path.read_bytes())


class ErrorChannels(unittest.TestCase):
    def test_private_details_do_not_reach_startup_report_or_popup(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(main, 'APP_DIR', Path(tmp)),
              patch.object(ui, 'App', side_effect=RuntimeError(MARKER)),
              patch('tkinter.Tk'), patch.object(main, 'apply_window_branding'),
              patch('tkinter.messagebox.showerror') as popup, self.assertRaises(SystemExit) as stopped):
            try:
                main.main()
            except SystemExit:
                details = (Path(tmp) / 'vod_gui_error.log').read_text(encoding="utf-8")
                self.assertIn("Application startup failed", details)
                self.assertNotIn(MARKER, details)
                self.assertNotIn(MARKER, str(popup.call_args))
                raise
        self.assertEqual(stopped.exception.code, 1)

    def test_engine_info_warnings_errors_and_service_exceptions(self):
        sink = queue.Queue()
        logger = QueueLogger(sink)
        for method in (logger.info, logger.debug, logger.warning, logger.warning, logger.error):
            method(MARKER)
        self.assertEqual((logger.warning_count, logger.error_count), (1, 1))
        self.assertNotIn(MARKER, repr(logger._seen))
        with tempfile.TemporaryDirectory() as tmp:
            def failed(_):
                raise OSError(MARKER)
            service = DownloadService(Path(tmp), sink, engine_factory=failed)
            result = service.run(AppConfig(), [START])
            self.assertEqual(result.status, "error")
            self.assertNotIn(MARKER, str(result))
        while not sink.empty():
            self.assertNotIn(MARKER, sink.get_nowait())
