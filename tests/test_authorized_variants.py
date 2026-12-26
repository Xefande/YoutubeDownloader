"""Offline selection and decoding of provider-approved combined formats."""
import json
import subprocess
import unittest
from unittest.mock import patch

import test_authorized_vod as vod
from test_session_transport151 import START, fixture
from yt_downloader import app_paths, media_pipeline, media_probe, media_select
from yt_downloader.contracts import AppError


class AuthorizedVariants(unittest.TestCase):
    def setUp(self):
        source = vod.AuthorizedVod()
        self.addCleanup(source.doCleanups)
        source.setUp()
        self.source = source
        self.direct = dict(source.fmt, url=vod.BASE + "low.mp4", protocol="https", format_id="18")
        source.fmt.update(width=1280, height=720)
        source.info["formats"] = [self.direct, source.fmt]

    def download(self, quality="2160p", fallback="auto"):
        source = self.source
        opts = dict(output=str(source.root), _cache_dir=str(source.root / ".cache"),
                    mode="video", quality=quality, fallback=fallback)
        with patch.object(app_paths.get_yt_dlp().YoutubeDL, "extract_info", return_value=source.info):
            return media_pipeline.download_one(START, 0, opts, fixture(), "offline-linked",
                                               lambda: None, source.events.append)

    def test_age_check_blocks_even_listed_formats(self):
        self.source.info["playabilityStatus"]["status"] = "AGE_CHECK_REQUIRED"
        with self.assertRaises(AppError) as caught:
            self.download()
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.assertEqual(self.source.seen, [])

    def generate(self, size, *output):
        if not (vod.TOOLS / "ffmpeg.exe").is_file():
            self.skipTest("Bundled Windows FFmpeg required")
        subprocess.run([str(vod.TOOLS / "ffmpeg.exe"), "-nostdin", "-v", "error",
                        "-f", "lavfi", "-i", f"color=size={size}:rate=10:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=660:duration=2",
                        "-c:v", "libx264", "-preset", "ultrafast", "-g", "10",
                        "-c:a", "aac", *output], cwd=self.source.root, check=True, timeout=30)
        for path in self.source.root.iterdir():
            if path.is_file():
                self.source.files[vod.BASE + path.name] = path.read_bytes()
                path.unlink()

    def check_output(self, height):
        item = self.download()
        self.assertEqual(item["status"], "completed")
        self.assertEqual(item["selected_quality"], f"{height}p")
        result = subprocess.check_output([str(vod.TOOLS / "ffprobe.exe"), "-v", "error",
                                          "-count_frames", "-show_entries",
                                          "stream=codec_type,height,nb_read_frames",
                                          "-of", "json", item["file_path"]], timeout=30)
        streams = {s["codec_type"]: s for s in json.loads(result)["streams"]}
        self.assertEqual(streams["video"]["height"], height)
        self.assertEqual(int(streams["video"]["nb_read_frames"]), 20)
        self.assertGreater(int(streams["audio"]["nb_read_frames"]), 0)

    def test_auto_prefers_higher_combined_hls(self):
        self.generate("640x360", "low.mp4")
        self.generate("1280x720", "-f", "hls", "-hls_time", "1",
                      "-hls_playlist_type", "vod", "index.m3u8")
        self.check_output(720)
        self.assertNotIn(self.direct["url"], [url for url, _ in self.source.seen])

    def test_exact_audio_and_different_languages_are_preserved(self):
        direct, hls = self.source.info["formats"]
        direct.update(language="en", audio_is_default=True)
        hls.update(language="hu")
        tracks = media_select.catalog(self.source.info, "linked")
        en, = [t for t in tracks if t.kind == "audio" and t.lang == "en"]
        for request in (dict(audio_track_ids=[en.ref]), dict(audio_lang="en"), {}):
            output, = media_select.make_plan(tracks, request).outputs
            self.assertIs(output.tracks[0].fmt, hls)
            self.assertIs(output.tracks[1].fmt, direct)
        self.assertEqual(media_probe._linked_formats([direct, dict(hls, hls_aes=True)]), [direct])
        self.assertEqual(media_probe._linked_formats([direct, dict(hls, has_drm=True)]), [direct])

    def test_direct_only_exact_rejects_then_auto_succeeds(self):
        self.source.info["formats"] = [self.direct]
        self.generate("640x360", "low.mp4")
        with self.assertRaises(AppError) as caught:
            self.download("720p", "exact")
        self.assertEqual(caught.exception.code, "FORMAT_UNAVAILABLE")
        self.assertEqual(self.source.seen, [])
        self.assertFalse(list(self.source.root.glob("*.mp4")))
        self.check_output(360)
