from __future__ import annotations

import tempfile
import io
import queue
import os
import hashlib
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yt_downloader.updater import (_download_with_progress, _extract_exe_from_zip, _install_pydeps_from_wheel,
                                   _replace_tool_files, _safe_extract_all, update_tools)
from yt_downloader.update_sources import WheelInfo, native_archive_digest, DENO_WIN64_ZIP_URL, FFMPEG_ESSENTIALS_ZIP_URL


class UpdaterTests(unittest.TestCase):
    def test_native_tool_collision_preserves_directory_and_staged_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "deno.exe"
            existing.mkdir()
            (existing / "record.txt").write_text("keep")
            source = root / "stage" / existing.name
            source.parent.mkdir()
            source.write_bytes(b"new")
            with self.assertRaisesRegex(ValueError, "Preserved"):
                _replace_tool_files([source], root)
            self.assertEqual((existing / "record.txt").read_text(), "keep")
            self.assertEqual(source.read_bytes(), b"new")

    def test_reads_published_native_checksum_formats_and_rejects_invalid_metadata(self):
        digest = "ab" * 32
        filename = DENO_WIN64_ZIP_URL.rsplit("/", 1)[1]
        for url, metadata in [(FFMPEG_ESSENTIALS_ZIP_URL, digest),
                              (DENO_WIN64_ZIP_URL, f"{digest} *{filename}\n"),
                              (DENO_WIN64_ZIP_URL, f"Algorithm : SHA256\r\nHash : {digest.upper()}\r\nPath : C:\\bin\\{filename}\r\n")]:
            with self.subTest(url=url), patch("urllib.request.urlopen", return_value=io.BytesIO(metadata.encode())):
                self.assertEqual(native_archive_digest(url), digest)
        for invalid in ["", "a" * 65, f"{digest}  another-file.zip", "x" * 4097]:
            with self.subTest(invalid=invalid), patch("urllib.request.urlopen", return_value=io.BytesIO(invalid.encode())):
                with self.assertRaises(ValueError):
                    native_archive_digest(DENO_WIN64_ZIP_URL)

    def test_native_downloads_require_matching_publisher_hash_before_extracting(self):
        def short_archive(request, **kwargs):
            resp = io.BytesIO(b"changed vendor archive")
            resp.headers = {}
            return resp
        with tempfile.TemporaryDirectory() as tmp, patch("yt_downloader.updater.sys.platform", "win32"), \
                patch("yt_downloader.updater.get_latest_ytdlp_wheel_info", side_effect=OSError("offline")), \
                patch("yt_downloader.updater.native_archive_digest", return_value="a" * 64), \
                patch("urllib.request.urlopen", side_effect=short_archive), \
                patch("yt_downloader.updater._extract_exe_from_zip") as extract:
            old_tool = Path(tmp) / "deno.exe"
            old_tool.write_bytes(b"working")
            outcome = update_tools(Path(tmp), queue.Queue())
            self.assertEqual(outcome.status, "error")
            self.assertIn("SHA-256", outcome.detail)
            extract.assert_not_called()
            self.assertEqual(old_tool.read_bytes(), b"working")

    def test_incomplete_download_keeps_previous_file_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "tool.zip"
            dest.write_bytes(b"old")
            response = io.BytesIO(b"short")
            response.headers = {"Content-Length": "100"}
            with patch("urllib.request.urlopen", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "Incomplete"):
                    _download_with_progress("https://example.test/tool", dest, queue.Queue(), "tool")
            self.assertEqual(dest.read_bytes(), b"old")
            self.assertEqual(list(Path(tmp).iterdir()), [dest])

    def test_digest_mismatch_rejects_download_before_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "wheel.whl"
            response = io.BytesIO(b"changed")
            response.headers = {}
            with patch("urllib.request.urlopen", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    _download_with_progress("https://example.test/wheel", dest, queue.Queue(), "wheel",
                                            sha256=hashlib.sha256(b"expected").hexdigest())
            self.assertFalse(dest.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_executable_match_requires_exact_basename(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with zipfile.ZipFile(root / "tools.zip", "w") as archive:
                archive.writestr("not-ffmpeg.exe", b"wrong")
            self.assertFalse(_extract_exe_from_zip(root / "tools.zip", "ffmpeg.exe", root / "ffmpeg.exe"))

    def test_tool_family_failed_install_restores_every_previous_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            stage.mkdir()
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                (root / name).write_bytes(b"old")
                (stage / name).write_bytes(b"new")
            replace = os.replace
            def fail_second(source, target):
                if Path(source) == stage / "ffprobe.exe":
                    raise PermissionError("tool locked")
                replace(source, target)
            with patch("yt_downloader.updater.os.replace", side_effect=fail_second):
                with self.assertRaises(PermissionError):
                    _replace_tool_files([stage / "ffmpeg.exe", stage / "ffprobe.exe"], root)
            self.assertEqual((root / "ffmpeg.exe").read_bytes(), b"old")
            self.assertEqual((root / "ffprobe.exe").read_bytes(), b"old")
            self.assertFalse(list(root.glob(".tools-backup-*")))

    def test_tool_family_preserves_backup_when_restore_also_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            stage.mkdir()
            (root / "deno.exe").write_bytes(b"old")
            (stage / "deno.exe").write_bytes(b"new")
            replace = os.replace
            def fail_install_and_restore(source, target):
                if Path(target) == root / "deno.exe":
                    raise PermissionError("target locked")
                replace(source, target)
            with patch("yt_downloader.updater.os.replace", side_effect=fail_install_and_restore):
                with self.assertRaisesRegex(RuntimeError, "Backups preserved"):
                    _replace_tool_files([stage / "deno.exe"], root)
            backups = list(root.glob(".tools-backup-*/deno.exe"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), b"old")

    def test_failed_import_validation_rolls_back_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pydeps = root / "_pydeps"
            pydeps.mkdir()
            (pydeps / "old.txt").write_text("working", encoding="utf-8")
            wheel = root / "update.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("yt_dlp/__init__.py", "import missing_dependency")
            def failed_validation():
                self.assertTrue((pydeps / "yt_dlp" / "__init__.py").exists())
                raise ImportError("missing_dependency")
            with self.assertRaises(ImportError):
                _install_pydeps_from_wheel(wheel, pydeps, validate=failed_validation)
            self.assertEqual((pydeps / "old.txt").read_text(encoding="utf-8"), "working")
            self.assertFalse((pydeps / "yt_dlp").exists())
            self.assertFalse(list(root.glob(".pydeps-update-*")))

    def test_failed_package_rollback_preserves_working_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pydeps = root / "_pydeps"
            pydeps.mkdir()
            (pydeps / "old.txt").write_text("working", encoding="utf-8")
            wheel = root / "update.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("yt_dlp/__init__.py", "pass")
            rename = Path.rename
            def fail_commit_and_restore(source, target):
                if Path(target) == pydeps:
                    raise PermissionError("locked")
                return rename(source, target)
            with patch.object(Path, "rename", fail_commit_and_restore):
                with self.assertRaisesRegex(RuntimeError, "Previous installation preserved"):
                    _install_pydeps_from_wheel(wheel, pydeps)
            backups = list(root.glob(".pydeps-update-*/backup/old.txt"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "working")

    def test_partial_updates_are_reported_and_incomplete_tool_family_is_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("yt_downloader.updater.sys.platform", "win32"), \
                patch("yt_downloader.updater.get_latest_ytdlp_wheel_info", side_effect=OSError("offline")), \
                patch("yt_downloader.updater.native_archive_digest", return_value="a" * 64), \
                patch("yt_downloader.updater._download_with_progress"), \
                patch("yt_downloader.updater._extract_exe_from_zip", side_effect=lambda z, exe, out: exe != "ffplay.exe"), \
                patch("yt_downloader.updater._replace_tool_files") as install:
            result = update_tools(Path(tmp), queue.Queue())
            self.assertEqual(result.status, "warning")
            self.assertFalse(result.success)
            self.assertEqual([item.updated for item in result.components], [False, True, False])
            self.assertEqual(install.call_count, 1)
            self.assertIn("ffplay.exe", result.detail)

    def test_macos_updates_only_downloader_and_never_fetches_native_tool_archives(self):
        wheel = WheelInfo("test-version", "https://example.test/yt_dlp.whl", "yt_dlp.whl", "a" * 64)
        active = SimpleNamespace(version=SimpleNamespace(__version__=wheel.version))
        logs = queue.Queue()
        with tempfile.TemporaryDirectory() as tmp, \
                patch("yt_downloader.updater.sys.platform", "darwin"), \
                patch("yt_downloader.updater.get_latest_ytdlp_wheel_info", return_value=wheel), \
                patch("yt_downloader.updater._download_with_progress") as download, \
                patch("yt_downloader.updater._install_pydeps_from_wheel", return_value=active) as install, \
                patch("yt_downloader.updater._extract_exe_from_zip") as extract, \
                patch("yt_downloader.updater._replace_tool_files") as replace:
            root = Path(tmp)
            result = update_tools(root, logs)
            self.assertTrue(result.success)
            self.assertEqual([component.name for component in result.components], ["yt-dlp"])
            self.assertEqual(result.label, "Downloader updated")
            self.assertEqual(result.detail, "yt-dlp updated successfully.")
            download.assert_called_once()
            self.assertEqual(download.call_args.args[0], wheel.url)
            self.assertEqual(download.call_args.kwargs["sha256"], wheel.sha256)
            self.assertEqual(install.call_args.args[1], root / "_pydeps")
            extract.assert_not_called()
            replace.assert_not_called()

    def test_macos_failed_downloader_update_does_not_try_windows_tools(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("yt_downloader.updater.sys.platform", "darwin"), \
                patch("yt_downloader.updater.get_latest_ytdlp_wheel_info", side_effect=OSError("offline")), \
                patch("yt_downloader.updater._download_with_progress") as download:
            result = update_tools(Path(tmp), queue.Queue())
            self.assertEqual(result.status, "error")
            self.assertEqual(result.detail, "yt-dlp: offline")
            self.assertEqual(len(result.components), 1)
            download.assert_not_called()

    def test_extract_exe_prefers_bin_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            zip_path = tmp_path / "tool.zip"
            out_path = tmp_path / "ffmpeg.exe"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("ffmpeg.exe", b"root")
                archive.writestr("package/bin/ffmpeg.exe", b"bin")

            self.assertTrue(_extract_exe_from_zip(zip_path, "ffmpeg.exe", out_path))
            self.assertEqual(out_path.read_bytes(), b"bin")

    def test_extract_exe_returns_false_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            zip_path = tmp_path / "tool.zip"
            out_path = tmp_path / "missing.exe"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("readme.txt", "nothing")

            self.assertFalse(_extract_exe_from_zip(zip_path, "missing.exe", out_path))
            self.assertFalse(out_path.exists())

    def test_safe_extract_all_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            zip_path = tmp_path / "wheel.zip"
            destination = tmp_path / "dest"
            destination.mkdir()
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("../evil.py", "bad")

            with zipfile.ZipFile(zip_path, "r") as archive:
                with self.assertRaises(RuntimeError):
                    _safe_extract_all(archive, destination)

            self.assertFalse((tmp_path / "evil.py").exists())

    def test_install_pydeps_from_wheel_replaces_existing_install_after_safe_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wheel_path = tmp_path / "yt_dlp.whl"
            pydeps = tmp_path / "_pydeps"
            pydeps.mkdir()
            (pydeps / "old.txt").write_text("old", encoding="utf-8")
            with zipfile.ZipFile(wheel_path, "w") as archive:
                archive.writestr("yt_dlp/__init__.py", "__version__ = 'new'")

            _install_pydeps_from_wheel(wheel_path, pydeps)

            self.assertFalse((pydeps / "old.txt").exists())
            self.assertTrue((pydeps / "yt_dlp" / "__init__.py").exists())

    def test_install_pydeps_from_wheel_keeps_existing_install_when_wheel_is_unsafe(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wheel_path = tmp_path / "yt_dlp.whl"
            pydeps = tmp_path / "_pydeps"
            pydeps.mkdir()
            (pydeps / "old.txt").write_text("old", encoding="utf-8")
            with zipfile.ZipFile(wheel_path, "w") as archive:
                archive.writestr("../evil.py", "bad")

            with self.assertRaises(RuntimeError):
                _install_pydeps_from_wheel(wheel_path, pydeps)

            self.assertEqual((pydeps / "old.txt").read_text(encoding="utf-8"), "old")
            self.assertFalse((tmp_path / "evil.py").exists())


if __name__ == "__main__":
    unittest.main()
