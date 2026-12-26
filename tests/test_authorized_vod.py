"""Offline linked-session transfer of disposable, finished HLS media."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import requests
from urllib3.response import HTTPResponse

from test_session_transport151 import START, fake_response, fixture
from yt_downloader import app_paths, media_pipeline
from yt_downloader.contracts import AppError


BASE = "https://a.googlevideo.com/test/"
TOOLS = Path(__file__).resolve().parents[1] / "buildcore" / "app"


class AuthorizedVod(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.seen = []
        self.events = []
        self.files = {}
        self.redirect = None
        self.fmt = dict(url=BASE + "index.m3u8", protocol="m3u8_native", ext="mp4",
                        format_id="96", width=640, height=360, fps=10, language="en",
                        vcodec="avc1.42c01e", acodec="mp4a.40.2")
        self.info = dict(id="YE7VzlLtp-4", title="Fixture", duration=2, availability="public",
                         age_limit=18, channel_id="UCsynthetic0000000000000",
                         playabilityStatus={"status": "OK"}, formats=[self.fmt])
        for mock in (patch.object(app_paths, "APP_DIR", TOOLS),
                     patch.object(requests.adapters.HTTPAdapter, "send", side_effect=self.exchange),
                     patch("socket.getaddrinfo", side_effect=AssertionError("offline only"))):
            mock.start()
            self.addCleanup(mock.stop)

    def exchange(self, request, **kwargs):
        self.seen.append((request.url, request.headers.get("Cookie")))
        response = fake_response(request, self.redirect)
        response._content = self.files[request.url]
        response.raw = HTTPResponse(body=io.BytesIO(response._content), preload_content=False)
        return response

    def download(self):
        opts = dict(output=str(self.root), _cache_dir=str(self.root / ".cache"), mode="video")
        with patch.object(app_paths.get_yt_dlp().YoutubeDL, "extract_info", return_value=self.info):
            return media_pipeline.download_one(START, 0, opts, fixture(), "offline-linked",
                                               lambda: None, self.events.append)

    def test_denial_precedes_transfer(self):
        self.info["availability"] = "needs_auth"
        for state in ("LOGIN_REQUIRED", "AGE_CHECK_REQUIRED"):
            self.info["playabilityStatus"]["status"] = state
            with self.subTest(state=state), self.assertRaises(AppError) as caught:
                self.download()
            self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
            self.assertEqual(self.seen, [])

    def test_redirect_stops_before_external_host(self):
        self.files[self.fmt["url"]] = b""
        for self.redirect in ("https://external.invalid/index.m3u8", START):
            self.seen.clear()
            with self.subTest(target=self.redirect), self.assertRaises(AppError):
                self.download()
            self.assertEqual(self.seen, [(self.fmt["url"], None)])

    @unittest.skipUnless((TOOLS / "ffmpeg.exe").is_file(), "Bundled Windows FFmpeg required")
    def test_fragmented_mp4_keeps_encoded_picture_and_sound(self):
        ffmpeg = str(TOOLS / "ffmpeg.exe")
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=640x360:rate=10:duration=2", "-f", "lavfi", "-i",
                        "sine=frequency=660:sample_rate=48000:duration=2", "-c:v", "libx264",
                        "-preset", "ultrafast", "-g", "10", "-c:a", "aac", "-f", "hls",
                        "-hls_time", "1", "-hls_segment_type", "fmp4", "-hls_playlist_type",
                        "vod", "index.m3u8"], cwd=self.root, check=True, timeout=30)
        for name in ("index.m3u8", "init.mp4", "index0.m4s", "index1.m4s"):
            self.files[BASE + name] = (self.root / name).read_bytes()
        original = self.root / "source.mp4"
        original.write_bytes(b"".join(self.files[BASE + name] for name in ("init.mp4", "index0.m4s", "index1.m4s")))
        item = self.download()
        self.assertEqual(item["status"], "completed")
        self.assertEqual(self.seen, [(url, None) for url in self.files])

        def hashes(path):
            rows = subprocess.check_output([ffmpeg, "-v", "error", "-nostdin", "-i", str(path),
                                            "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
                                            "-f", "streamhash", "-hash", "sha256", "-"], timeout=30).splitlines()
            # Container metadata and timestamps may change. Compare the actual stream bytes.
            return [line.split(b",")[:3] for line in rows if line.startswith((b"0,", b"1,"))]

        expected = hashes(original)
        self.assertEqual(len(expected), 2)
        self.assertEqual(hashes(item["file_path"]), expected)

    def test_finished_vod_mux_and_probe(self):
        if not (TOOLS / "ffmpeg.exe").exists():
            self.skipTest("Bundled Windows FFmpeg required")
        subprocess.run([str(TOOLS / "ffmpeg.exe"), "-nostdin", "-v", "error",
                        "-f", "lavfi", "-i", "color=size=640x360:rate=10:duration=2",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
                        "-c:v", "libx264", "-preset", "ultrafast", "-g", "10",
                        "-c:a", "aac", "-f", "hls", "-hls_time", "1",
                        "-hls_playlist_type", "vod", "index.m3u8"], cwd=self.root, check=True)
        for name in ("index.m3u8", "index0.ts", "index1.ts"):
            self.files[BASE + name] = (self.root / name).read_bytes()
        tail = self.files[BASE + "index1.ts"]
        self.files[BASE + "index1.ts"] = tail[:-1]
        with self.assertRaises(AppError) as failure:
            self.download()
        self.assertEqual(self.seen, [(url, None) for url in self.files], str(failure.exception))
        self.assertEqual(list(self.root.glob("*.mp4")), [])
        self.seen.clear()
        self.events.clear()
        self.files[BASE + "index1.ts"] = tail
        item = self.download()
        self.assertEqual(item["status"], "completed")
        self.assertEqual(self.seen, [(url, None) for url in self.files])
        output = Path(item["file_path"])
        self.assertEqual(output.suffix, ".mp4")
        result = subprocess.check_output([str(TOOLS / "ffprobe.exe"), "-v", "error",
                                          "-count_frames", "-show_entries",
                                          "stream=codec_name,nb_read_frames:format=duration",
                                          "-of", "json", str(output)])
        data = json.loads(result)
        self.assertCountEqual([s["codec_name"] for s in data["streams"]], ["h264", "aac"])
        video = next(s for s in data["streams"] if s["codec_name"] == "h264")
        self.assertEqual(int(video["nb_read_frames"]), 20)
        self.assertAlmostEqual(float(data["format"]["duration"]), 2, delta=0.15)
        transfers = [event for event in self.events if event.get("phase") == "fetching"]
        expected = len(self.files[BASE + "index0.ts"]) + len(self.files[BASE + "index1.ts"])
        self.assertIn(expected, [event.get("downloaded_bytes") for event in transfers])
