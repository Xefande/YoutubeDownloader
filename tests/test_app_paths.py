from __future__ import annotations

import unittest
import sys
import tempfile
import subprocess
from pathlib import Path
from unittest.mock import patch

from yt_downloader.app_paths import (ensure_pydeps_first_on_syspath, get_app_dir,
                                     get_default_output_dir, get_tool_path, reload_yt_dlp)


class AppPathTests(unittest.TestCase):
    def test_engine_follows_replaced_disk_override_and_rejects_wrong_version(self):
        # Isolate real imports from the test runner's bundled engine and plugins.
        with tempfile.TemporaryDirectory() as tmp:
            script = """
import sys
from pathlib import Path
from yt_downloader.app_paths import get_yt_dlp, reload_yt_dlp
d = Path(sys.argv[1]) / '_pydeps'
p = d / 'yt_dlp'
p.mkdir(parents=True)
init = p / '__init__.py'
def install(version):
    staged = p / 'staged'
    staged.write_text(f"from types import SimpleNamespace\\nversion = SimpleNamespace(__version__={version!r})\\nclass YoutubeDL: pass\\n")
    staged.replace(init)
install('2026.01.01')
old = reload_yt_dlp(d, expected_version='2026.1.1')
install('2026.11.20')
try:
    reload_yt_dlp(d, expected_version='2026.11.19')
except ImportError:
    assert sys.modules['yt_dlp'] is old
else:
    raise AssertionError('wrong version accepted')
assert get_yt_dlp(d).version.__version__ == '2026.11.20'
"""
            subprocess.run([sys.executable, "-B", "-c", script, tmp], check=True,
                           cwd=Path(__file__).resolve().parents[1], timeout=30)

    def test_pydeps_is_actually_moved_to_first_position(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "path", ["first", tmp, "last", tmp]):
            ensure_pydeps_first_on_syspath(Path(tmp))
            self.assertEqual(sys.path, [tmp, "first", "last"])

    def test_failed_reload_restores_previous_module_family(self):
        import yt_dlp
        previous = {key: value for key, value in sys.modules.copy().items()
                    if key == "yt_dlp" or key.startswith("yt_dlp.")}
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "path", list(sys.path)), \
                patch("yt_downloader.app_paths.importlib.import_module", side_effect=ImportError("incompatible")):
            with self.assertRaises(ImportError):
                reload_yt_dlp(Path(tmp))
        self.assertIs(sys.modules["yt_dlp"], yt_dlp)
        for name, module in previous.items():
            self.assertIs(sys.modules[name], module)

    def test_script_mode_app_dir_points_to_application_root(self):
        with patch.object(sys, "platform", "win32"), patch.object(sys, "frozen", False, create=True):
            self.assertEqual(get_app_dir(), Path(__file__).resolve().parents[1])
            self.assertTrue((get_app_dir() / "vod_downloader.py").exists())

    def test_windows_frozen_paths_remain_beside_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(sys, "platform", "win32"), \
                    patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(root / "vod_downloader.exe")):
                self.assertEqual(get_app_dir(), root.resolve())
                self.assertEqual(get_tool_path("deno", root), root / "deno.exe")
                self.assertEqual(get_tool_path("ffmpeg", root), root / "ffmpeg.exe")
                self.assertEqual(get_default_output_dir(), "downloads")

    def test_macos_state_and_default_downloads_are_outside_application_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with patch.object(sys, "platform", "darwin"), \
                    patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(home / "Example.app/Contents/MacOS/app")), \
                    patch.object(Path, "home", return_value=home):
                expected = home / "Library/Application Support/YouTube Downloader"
                self.assertEqual(get_app_dir(), expected)
                self.assertEqual(get_default_output_dir(), str(home / "Downloads/YouTube Downloader"))
                self.assertFalse(expected.exists())

    def test_macos_native_tools_fall_back_to_bundle_then_prefer_user_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resources, state = root / "bundle", root / "state"
            (resources / "tools").mkdir(parents=True)
            state.mkdir()
            for name in ("deno", "ffmpeg", "ffprobe"):
                (resources / "tools" / name).write_bytes(b"bundled")
            with patch.object(sys, "platform", "darwin"), \
                    patch.object(sys, "_MEIPASS", str(resources), create=True):
                for name in ("deno", "ffmpeg", "ffprobe"):
                    self.assertEqual(get_tool_path(name, state), resources / "tools" / name)
                (state / "deno").write_bytes(b"user override")
                self.assertEqual(get_tool_path("deno", state), state / "deno")
                self.assertEqual(get_tool_path("ffmpeg", state), resources / "tools/ffmpeg")


if __name__ == "__main__":
    unittest.main()
