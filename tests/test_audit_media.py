"""Local media regression cases. No YouTube, browser or persistent state."""
from contextlib import nullcontext
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from yt_downloader import app_paths, media_export, media_pipeline, media_probe, media_select
from yt_downloader.contracts import AppError


def check():
    pass


class MediaChoices(unittest.TestCase):
    def test_incomplete_youtube_format_cannot_win_a_quality_request(self):
        data = dict(id="item", extractor_key="Youtube", formats=[
            dict(format_id="hd", width=1920, height=1080, vcodec="avc1", acodec="none"),
            dict(format_id="uhd", width=3840, height=2160, vcodec="avc1", acodec="none",
                 preference=-10, format_note="2160p, DAMAGED")])
        tracks = media_select.catalog(data, "guest")
        opts = dict(mode="video_only", quality="2160p")
        self.assertEqual(media_select.make_plan(tracks, opts).selected, "1080p")
        with self.assertRaises(AppError):
            media_select.make_plan(tracks, dict(opts, fallback="exact"))

    def test_rotated_video_can_report_encoded_or_display_dimensions(self):
        stream = dict(width=1920, height=1080, side_data_list=[dict(rotation=-90)])
        for width, height in ((1920, 1080), (1080, 1920)):
            track = media_select.Track("video", None, None, [dict(width=width, height=height)])
            self.assertTrue(media_export.matches_video_size(stream, track))

    def test_generic_language_does_not_consume_a_later_exact_choice(self):
        langs = ["pt-BR", "pt-PT"]
        data = dict(id="item", formats=[
            dict(format_id=str(n), vcodec="none", acodec="aac", language=lang)
            for n, lang in enumerate(langs)], subtitles={lang: [dict(ext="vtt")] for lang in langs})
        tracks = media_select.catalog(data, "guest")
        for mode, args in [
                ("audio_original", dict(audio_languages=["pt", "pt-BR"], strict_language=True)),
                ("subtitles", dict(subtitles=["pt", "pt-BR"], strict_subtitles=True))]:
            with self.subTest(mode=mode):
                plan = media_select.make_plan(tracks, dict(mode=mode, **args))
                self.assertEqual([o.tracks[0].lang for o in plan.outputs], ["pt-PT", "pt-BR"])

    def test_all_manual_does_not_require_languages_only_in_automatic(self):
        data = dict(id="item", formats=[dict(vcodec="none")], subtitles={"hu": [dict(ext="vtt")]},
                    automatic_captions={"de": [dict(ext="vtt")]})
        plan = media_select.make_plan(media_select.catalog(data, "guest"),
                                      dict(mode="subtitles", all_subtitles=True,
                                           subtitle_source="manual", strict_subtitles=True))
        self.assertEqual([o.tracks[0].lang for o in plan.outputs], ["hu"])

    def test_engine_success_does_not_validate_a_short_direct_download(self):
        class Short:
            def dl(self, path, *args, **kwargs):
                Path(path).write_bytes(b"short")
                return True, True

        with tempfile.TemporaryDirectory() as tmp:
            data = dict(format_id="1", ext="mp4", url="https://example.invalid/", filesize=20)
            track = media_select.Track("video", None, None, [data], "fixture")
            sources = {}
            with self.assertRaises(AppError) as err:
                media_probe.fetch(Short(), {}, track, Path(tmp).resolve(), sources, check)
            self.assertEqual(err.exception.code, "VERIFICATION_FAILED")
            self.assertFalse(sources)
            for n, fmt in enumerate((dict(filesize_approx=20), dict(filesize=20, protocol="m3u8_native"))):
                fmt.update(format_id=str(n), ext="mp4", url="https://example.invalid/")
                track = media_select.Track("video", None, None, [fmt], f"variant-{n}")
                path = media_probe.fetch(Short(), {}, track, Path(tmp).resolve(), sources, check)
                self.assertEqual(path.read_bytes(), b"short")


class MediaFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = Path(__file__).resolve().parents[1] / "buildcore" / "app"
        if not (tools / "ffmpeg.exe").is_file() or not (tools / "ffprobe.exe").is_file():
            raise unittest.SkipTest("Requires bundled Windows FFmpeg and FFprobe")
        patcher = patch.object(app_paths, "APP_DIR", tools)
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = self.root / "cache"
        self.src = self.root / "source.mp4"
        subprocess.run([str(app_paths.get_tool_path("ffmpeg")), "-nostdin", "-v", "error", "-n",
                        "-f", "lavfi", "-i", "color=size=160x90:rate=5:duration=1",
                        "-c:v", "libx264", str(self.src)], check=True, timeout=30)
        self.data = dict(id="YE7VzlLtp-4", formats=[
            dict(format_id="v1", width=160, height=90, vcodec="avc1", acodec="none", ext="mp4")],
            subtitles={"hu": [dict(ext="vtt")]})
        self.calls = []

    def download(self, **args):
        def fetch(ydl, info, track, *unused):
            self.calls.append(track.kind)
            if track.kind == "subtitle":
                raise AppError("NETWORK", retryable=True)
            return self.src

        opts = dict(mode="video_only", output=str(self.root / "out"), _cache_dir=str(self.cache), **args)
        with patch.object(media_pipeline, "engine", return_value=nullcontext(None)), \
                patch.object(media_pipeline, "metadata", return_value=self.data), \
                patch.object(media_pipeline, "fetch", fetch):
            return media_pipeline.download_one("https://youtu.be/YE7VzlLtp-4", 0, opts, None,
                                               "guest", check, lambda d: None)

    def test_automatic_quality_names_folder_and_file_after_selected_tier(self):
        self.data["formats"][0].update(format_note="720p")
        saved = self.download(quality="2160p", fallback="auto", folder_template="{quality}")
        path = Path(saved["file_path"])
        self.assertEqual(path.parent.name, "720p")
        self.assertTrue(path.name.endswith(".720p.mp4"))
        self.assertTrue(path.is_file())

    def test_wrong_resolution_never_published(self):
        self.data["formats"][0].update(width=1920, height=1080)
        with self.assertRaises(AppError) as error:
            self.download(quality="1080p", fallback="exact")
        self.assertEqual(error.exception.code, "VERIFICATION_FAILED")
        self.assertFalse(list((self.root / "out").rglob("*.mp4")))

    def test_verification_binds_to_original_track_even_after_path_reuse(self):
        first = self.download()
        with patch.object(media_select.time, "time", return_value=2000000000):
            later = self.download()
        self.assertEqual(later["status"], "reused")
        self.assertTrue(media_export.verify_artifacts(later, self.cache))
        Path(first["file_path"]).rename(self.root / "previous.mp4")
        self.data["formats"][0]["format_id"] = "v2"
        other = self.download()
        self.assertEqual(other["file_path"], first["file_path"])
        self.assertEqual(other["size_bytes"], first["size_bytes"])
        self.assertTrue(media_export.verify_artifacts(other, self.cache))
        self.assertFalse(media_export.verify_artifacts(first, self.cache))

    def test_unavailable_embedded_retry_does_not_copy_the_same_partial(self):
        opts = dict(subtitles=["hu"], subtitle_layout="embed")
        first = self.download(**opts)
        second = self.download(**opts)
        self.assertEqual(second["status"], "partial")
        self.assertEqual(second["missing_outputs"][0]["reason"], "NETWORK")
        self.assertEqual(self.calls, ["video", "subtitle", "subtitle"])
        self.assertEqual(first["file_path"], second["file_path"])
        self.assertEqual(len(list((self.root / "out").rglob("*.mkv"))), 1)
