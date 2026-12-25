"""Offline contract tests against the installed yt-dlp engine.

The local extractor supplies real WAV/VTT data. Downloads, subtitle handling,
postprocessing, archive handling and error reporting still run inside yt-dlp.
No network service, FFmpeg binary or GUI is needed.
"""
from __future__ import annotations

import base64
import queue
import tempfile
import threading
import unittest
import wave
from pathlib import Path

import yt_dlp
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError

from yt_downloader.config import AppConfig
from yt_downloader.download_service import DownloadService


SUBTITLE_TEXT = "WEBVTT\n\n00:00.000 --> 00:00.010\nHello\n"


class EngineIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        media = self.root / "source.wav"
        with wave.open(str(media), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\x00\x00" * 80)
        subtitle = self.root / "source.vtt"
        subtitle.write_text(SUBTITLE_TEXT, encoding="utf-8")
        self.source_bytes = media.read_bytes()
        # Data URLs exercise yt-dlp's downloader without remote access or
        # enabling the normally forbidden file:// scheme.
        media_url = "data:audio/wav;base64," + base64.b64encode(self.source_bytes).decode("ascii")
        subtitle_url = "data:text/vtt;base64," + base64.b64encode(subtitle.read_bytes()).decode("ascii")
        self.finished_info: list[dict] = []
        self.logs: queue.Queue[str] = queue.Queue()
        self.closed_engines = 0

        class OfflineIE(InfoExtractor):
            _VALID_URL = r"offline:(?P<id>[\w-]+)$"

            def _real_extract(extractor, url):
                media_id = extractor._match_id(url)
                if media_id == "unavailable":
                    raise ExtractorError("This fixture is unavailable", expected=True)
                return {
                    "id": media_id,
                    "title": "Offline fixture",
                    "upload_date": "20260101",
                    "url": media_url,
                    "ext": "wav",
                    "vcodec": "none",
                    "acodec": "pcm_s16le",
                    "subtitles": {
                        "en": [{"url": subtitle_url, "ext": "vtt"}],
                        # Embedded subtitles do not emit download hooks.
                        "hu": [{"data": SUBTITLE_TEXT, "ext": "vtt"}],
                    },
                }

        def observe_postprocessing(event):
            if event["status"] == "finished" and event["postprocessor"] == "MoveFiles":
                self.finished_info.append(event["info_dict"])

        class OfflineYoutubeDL(yt_dlp.YoutubeDL):
            def close(engine):
                super().close()
                self.closed_engines += 1

        def factory(options):
            engine_options = {
                **options,
                "postprocessor_hooks": [
                    *options.get("postprocessor_hooks", []), observe_postprocessing,
                ],
            }
            engine = OfflineYoutubeDL(engine_options, auto_init=False)
            engine.add_info_extractor(OfflineIE())
            return engine

        self.service = DownloadService(self.root, self.logs, engine_factory=factory)
        self.cfg = AppConfig(audio_only=True, subs=True, subs_langs=["en", "hu"])
        self.urls = ["offline:abc-defghij"]
        self.output = self.root / "downloads" / "2026-01-01+Offline fixture"

    def test_real_engine_completes_media_and_normalizes_both_subtitle_sources(self) -> None:
        result = self.service.run(self.cfg, self.urls)

        self.assertEqual(result.status, "success", list(self.logs.queue))
        self.assertEqual(result.completed_media, 1)
        self.assertEqual(result.errors, 0)
        self.assertEqual((self.output / "abc-defghij.wav").read_bytes(), self.source_bytes)
        self.assertEqual(
            {path.name for path in self.output.iterdir()},
            {"abc-defghij.wav", "abc-defghij-EN.vtt", "abc-defghij-HU.vtt"},
        )
        self.assertEqual(len(self.finished_info), 1)
        for language in ("en", "hu"):
            final_path = Path(self.finished_info[0]["requested_subtitles"][language]["filepath"])
            self.assertEqual(final_path.name, f"abc-defghij-{language.upper()}.vtt")
            self.assertEqual(final_path.read_text(encoding="utf-8"), SUBTITLE_TEXT)

    def test_archive_repeat_does_not_claim_a_second_completed_media(self) -> None:
        first = self.service.run(self.cfg, self.urls)
        archive = self.root / "downloads" / ".ytdlp_archive.txt"
        archive_before = archive.read_bytes()

        second = self.service.run(self.cfg, self.urls)

        self.assertEqual(first.completed_media, 1)
        self.assertEqual(second.status, "success", list(self.logs.queue))
        self.assertEqual(second.completed_media, 0)
        self.assertIn("No new media", second.detail)
        self.assertEqual(archive.read_bytes(), archive_before)
        self.assertEqual(len(self.finished_info), 1)

    def test_existing_edited_subtitle_survives_and_new_subtitle_is_reported(self):
        self.output.mkdir(parents=True)
        edited = self.output / "abc-defghij-EN.vtt"
        edited.write_text("editor translation", encoding="utf-8")
        result = self.service.run(self.cfg, self.urls)
        self.assertEqual(result.status, "warning")
        self.assertEqual(edited.read_text(encoding="utf-8"), "editor translation")
        received = Path(self.finished_info[0]["requested_subtitles"]["en"]["filepath"])
        self.assertNotEqual(received, edited)
        self.assertEqual(received.read_text(encoding="utf-8"), SUBTITLE_TEXT)

    def test_dry_run_does_not_write_downloads_or_archive(self) -> None:
        result = self.service.run(self.cfg, self.urls, dry_run=True)

        self.assertEqual(result.status, "success", list(self.logs.queue))
        self.assertEqual(result.completed_media, 0)
        self.assertEqual(result.label, "Dry run complete")
        self.assertFalse((self.root / "downloads").exists())
        self.assertEqual(self.finished_info, [])

    def test_batch_continues_after_extractor_error_and_reports_partial_failure(self) -> None:
        result = self.service.run(self.cfg, ["offline:unavailable", *self.urls])

        self.assertEqual(result.status, "warning", list(self.logs.queue))
        self.assertEqual(result.label, "Completed with errors")
        self.assertEqual(result.completed_media, 1)
        self.assertGreater(result.errors, 0)
        self.assertNotEqual(result.return_code, 0)
        self.assertTrue((self.output / "abc-defghij.wav").exists())

    def test_cancel_during_real_transfer_closes_engine_without_archiving_completion(self) -> None:
        cancelled = threading.Event()

        def cancel_on_transfer(event):
            if event.get("status") == "downloading":
                cancelled.set()

        result = self.service.run(
            self.cfg, self.urls, cancel_event=cancelled, progress_hook=cancel_on_transfer,
        )

        self.assertTrue(cancelled.is_set())
        self.assertEqual(result.status, "cancelled", list(self.logs.queue))
        self.assertEqual(result.completed_media, 0)
        self.assertEqual(self.closed_engines, 1)
        self.assertEqual(self.finished_info, [])
        self.assertFalse((self.root / "downloads" / ".ytdlp_archive.txt").exists())


if __name__ == "__main__":
    unittest.main()
