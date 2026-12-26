import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import studio_output as studio
from yt_downloader.contracts import AppError


class StudioFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.output = self.root / "out"
        self.job = studio.StudioOutput(str(self.output), "abcDEF123_-")
        for mock in (patch.object(studio, "_downloads", return_value=self.root),
                     patch.object(studio, "STABLE_SECONDS", 0),
                     patch.object(studio, "IDLE_SECONDS", 0)):
            mock.start()
            self.addCleanup(mock.stop)
        self.path = self.root / "Árvíz_12-34 (1).MP4"

    def wait(self, check=lambda: None):
        return self.job.wait("A\u0301RVÍZ 12:34", check, lambda stage: None)

    @patch.object(studio.media_export, "inspect", return_value=[
        dict(codec_type="video", width=1280, height=720, nb_read_packets="15"),
        dict(codec_type="audio", nb_read_packets="10")])
    def test_save(self, inspect):
        existing = self.output / f"{self.path.stem} [abcDEF123_-].mp4"
        existing.write_bytes(b"original")
        self.job.begin()
        self.path.write_bytes(b"0000ftypisom")
        result = self.wait()
        self.assertEqual(result, dict(file_path=str(self.output / f"{existing.stem} (1).mp4"),
                                      width=1280, height=720, has_audio=True))
        self.assertEqual(Path(result["file_path"]).read_bytes(), self.path.read_bytes())
        self.assertEqual(existing.read_bytes(), b"original")

    def test_old(self):
        self.path.write_bytes(b"old")
        self.job.begin()
        self.path.write_bytes(b"replaced")
        with self.assertRaises(AppError) as error:
            self.wait()
        self.assertEqual(error.exception.code, "TIMEOUT")

    @patch.object(studio.media_export, "inspect", return_value=[
        dict(codec_type="video", width=1280, height=720, nb_read_packets="15")])
    def test_browser_already_saved_in_target_does_not_duplicate(self, inspect):
        self.job = studio.StudioOutput(str(self.root), "abcDEF123_-")
        self.job.begin()
        self.path.write_bytes(b"0000ftypisom")
        self.assertEqual(self.wait()["file_path"], str(self.path))
        self.assertEqual([self.path], list(self.root.glob("*.MP4")))

    def test_ambiguous(self):
        self.job.begin()
        self.path.write_bytes(b"new")
        (self.output / self.path.name).write_bytes(b"other")
        with self.assertRaises(AppError) as error:
            self.wait()
        self.assertEqual(error.exception.code, "CONFLICT")

    @patch.object(studio.media_export, "inspect", return_value=[])
    def test_invalid(self, inspect):
        self.job.begin()
        self.path.write_bytes(b"0000ftypinvalid")
        with self.assertRaises(AppError) as error:
            self.wait()
        self.assertEqual(error.exception.code, "VERIFICATION_FAILED")
        self.assertFalse(list(self.output.iterdir()))

    def test_cancel(self):
        self.job.begin()
        self.path.write_bytes(b"new")

        def cancel():
            raise AppError("CANCELLED")

        with self.assertRaises(AppError) as error:
            self.wait(cancel)
        self.assertEqual(error.exception.code, "CANCELLED")

    def test_partial(self):
        partial = self.path.with_suffix(".crdownload")
        partial.write_bytes(b"old")
        self.job.begin()
        partial.rename(self.path)
        with self.assertRaises(AppError) as error:
            self.wait()
        self.assertEqual(error.exception.code, "TIMEOUT")

    def test_unrelated(self):
        self.job.begin()
        (self.root / "other.mp4").write_bytes(b"other")
        with self.assertRaises(AppError) as error:
            self.wait()
        self.assertEqual(error.exception.code, "CONFLICT")

    def test_writer(self):
        self.job.begin()
        with self.path.open("wb") as stream:
            stream.write(b"unfinished")
            stream.flush()
            with self.assertRaises(AppError) as error:
                self.wait()
        self.assertEqual(error.exception.code, "TIMEOUT")
