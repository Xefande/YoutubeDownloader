import shutil
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yt_downloader import media_export, owner_media
from yt_downloader.contracts import AppError, failed_item


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Local FFmpeg pair required")
class OwnerMediaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "original.bin"
        self.video = dict(id="abcdefghijk", channel_id="channel", title="Original", duration=1,
                          width=1920, height=1080, upload_date="20260101")
        tools = patch.object(media_export, "tool", side_effect=shutil.which)
        tools.start()
        self.addCleanup(tools.stop)

    def generate(self, size="1920x1080", silent=False):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        f"color=blue:size={size}:r=4:d=1", *([] if silent else ["-f", "lavfi", "-i", "sine=d=1"]),
                        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                        "-f", "mp4", str(self.source)], check=True)

    def save(self, **args):
        opts = dict(output=str(self.root / "out"), **args)
        item = failed_item(0, "https://youtu.be/abcdefghijk", opts, AppError("INTERNAL"))
        return owner_media.save(self.video, opts, None if args.get("dry_run") else self.source,
                                lambda: None, lambda event: None, item)

    def test_native_fallback_and_reuse(self):
        self.generate()
        result = self.save(quality="2160p", container="mp4")
        self.assertEqual((result["status"], result["selected_quality"], result["resolution"]),
                         ("completed", "1080p", "1920x1080"))
        self.assertTrue(result["has_audio"])
        self.assertEqual(self.save(quality="2160p", container="mp4")["status"], "reused")
        self.video["channel_id"] = "different"
        self.assertNotEqual(self.save(quality="2160p", container="mp4")["file_path"], result["file_path"])
        with self.assertRaises(AppError):
            self.save(quality="2160p", fallback="exact")

    def test_4k_and_scaling(self):
        self.generate("3840x2160")
        self.video.update(width=3840, height=2160)
        self.assertEqual(self.save(quality="2160p", container="mp4")["resolution"], "3840x2160")
        result = self.save(quality="1080p", container="mkv", subtitles=["en"])
        self.assertEqual(result["resolution"], "1920x1080")
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["warnings"])
        self.assertTrue(result["file_path"].endswith(".mkv"))

    def test_invalid_source_and_guard(self):
        self.generate()
        self.video["duration"] = 20
        with self.assertRaises(AppError):
            self.save()
        self.video["duration"] = 1
        def deny():
            raise AppError("POLICY_DENIED")
        with self.assertRaises(AppError) as error:
            self.save(_guard=deny)
        self.assertEqual(error.exception.code, "POLICY_DENIED")
        self.assertFalse(list(self.root.rglob("*.mp4")))

    def test_silent_original_and_explicit_audio(self):
        self.generate(silent=True)
        result = self.save(quality="2160p", mode="video")
        self.assertEqual((result["status"], result["resolution"]), ("completed", "1920x1080"))
        self.assertFalse(result["has_audio"])
        self.assertTrue(any("no audio track" in w for w in result["warnings"]))
        self.assertEqual(self.save(quality="720p")["resolution"], "1280x720")
        for options in [dict(audio_lang="en"), dict(audio_kind="original"),
                        dict(audio_languages=["hu"]), dict(all_audio=True), dict(audio_track_ids=["a"])]:
            with self.assertRaises(AppError):
                self.save(**options)

    def test_portrait_video_only(self):
        self.generate("1080x1920")
        self.video.update(width=1080, height=1920)
        result = self.save(quality="2160p", mode="video_only")
        self.assertEqual(result["resolution"], "1080x1920")
        self.assertFalse(result["has_audio"])
        self.assertEqual(self.save(quality="720p", mode="video_only")["resolution"], "720x1280")

    def test_preview_constraints(self):
        self.assertEqual(self.save(dry_run=True)["status"], "planned")
        self.assertFalse((self.root / "out").exists())
        for opts in [dict(mode="mp3"), dict(audio_track_ids=["a_fake"]),
                     dict(strict_subtitles=True, subtitles=["fr"])]:
            with self.assertRaises(AppError):
                self.save(dry_run=True, **opts)
        self.video["width"] = None
        with self.assertRaises(AppError):
            self.save(dry_run=True)
