from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader.app_paths import get_default_output_dir
from yt_downloader.config import AppConfig, load_or_create_config, normalize_config, parse_after_date, write_json


class ConfigTests(unittest.TestCase):
    def test_wrong_json_shape_is_rejected_without_changing_user_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            for payload in ("null", "[]", '"text"', "{broken"):
                path.write_text(payload, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_or_create_config(path)
                self.assertEqual(path.read_text(encoding="utf-8"), payload)

    def test_normalization_is_pure_and_rejects_invalid_field_types(self):
        raw = {"quality_label": [], "audio_label": {}, "out_dir": 7, "after": [],
               "audio_track_lang": ["en"], "concurrent_fragments": True, "retries": 2.8,
               "folder_template": [], "file_template": None, "subs_langs": "en",
               "merge_output_format": {}, "max_video_bitrate_kbps": True}
        original = json.loads(json.dumps(raw))
        cfg = normalize_config(raw)
        self.assertEqual(cfg, AppConfig(out_dir=get_default_output_dir(), gui_first_run=False))
        self.assertEqual(raw, original)

    def test_invalid_date_string_stays_visible_for_user_correction(self):
        self.assertEqual(normalize_config({"after": "20260231"}).after, "20260231")

    def test_repairing_missing_output_uses_the_platform_default(self):
        with patch("yt_downloader.config.get_default_output_dir", return_value="/home/editor/Videos"):
            self.assertEqual(normalize_config({"out_dir": " "}).out_dir, "/home/editor/Videos")
            self.assertEqual(normalize_config({"out_dir": "downloads"}).out_dir, "downloads")

    def test_failed_atomic_save_keeps_previous_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            write_json(path, {"out_dir": "old"})
            with patch("yt_downloader.config.os.replace", side_effect=OSError("locked")):
                with self.assertRaises(OSError):
                    write_json(path, {"out_dir": "new"})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"out_dir": "old"})
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_bom_and_unicode_settings_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps({"out_dir": "árvíztűrő"}), encoding="utf-8-sig")
            self.assertEqual(load_or_create_config(path).out_dir, "árvíztűrő")
    def test_parse_after_date_accepts_and_normalizes_supported_formats(self):
        self.assertEqual(parse_after_date("2025-02-01"), "20250201")
        self.assertEqual(parse_after_date("20250201"), "20250201")
        self.assertIsNone(parse_after_date(""))
        self.assertIsNone(parse_after_date(None))

    def test_parse_after_date_rejects_impossible_compact_dates(self):
        for value in ["20250231", "20251301", "2025/02/01", "202501"]:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_after_date(value)

    def test_load_or_create_config_creates_default_config(self):
        with tempfile.TemporaryDirectory() as tmp, patch("yt_downloader.app_paths.sys.platform", "win32"):
            path = Path(tmp) / "vod_downloader.config.json"
            cfg = load_or_create_config(path)

            self.assertIsInstance(cfg, AppConfig)
            self.assertTrue(path.exists())
            self.assertEqual(cfg.out_dir, "downloads")

    def test_macos_new_config_defaults_to_downloads_but_preserves_saved_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path = home / "state/settings.json"
            with patch("yt_downloader.app_paths.sys.platform", "darwin"), \
                    patch.object(Path, "home", return_value=home):
                cfg = load_or_create_config(path)
                self.assertEqual(cfg.out_dir, str(home / "Downloads/YouTube Downloader"))
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["out_dir"], cfg.out_dir)
                write_json(path, {"out_dir": "my-existing-downloads"})
                self.assertEqual(load_or_create_config(path).out_dir, "my-existing-downloads")

    def test_load_or_create_config_migrates_and_sanitizes_old_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vod_downloader.config.json"
            path.write_text(
                json.dumps(
                    {
                        "out_dir": "videos",
                        "output_template": "%(id)s.%(ext)s",
                        "quality_label": "Up to 2160p",
                        "audio_track_lang": "German",
                        "audio_label": "Audio only (mp3 – requires ffmpeg)",
                        "audio_only": "true",
                        "max_video_bitrate_kbps": "4 Mbps",
                        "subs": "yes",
                        "subs_langs": ["en", "bad-code", "hu", "en"],
                        "concurrent_fragments": "8",
                        "retries": "0",
                        "fragment_retries": "not-a-number",
                        "unknown_key": "drop-me",
                    }
                ),
                encoding="utf-8",
            )

            cfg = load_or_create_config(path)

            self.assertEqual(cfg.file_template, "%(id)s.%(ext)s")
            self.assertEqual(cfg.quality_label, "2160p max (4K)")
            self.assertEqual(cfg.audio_label, "Audio only (mp3 - requires ffmpeg)")
            self.assertTrue(cfg.audio_only)
            self.assertEqual(cfg.audio_track_lang, "de")
            self.assertEqual(cfg.max_video_bitrate_kbps, 4000)
            self.assertTrue(cfg.subs)
            self.assertEqual(cfg.subs_langs, ["en", "hu"])
            self.assertEqual(cfg.concurrent_fragments, 8)
            self.assertEqual(cfg.retries, 10)
            self.assertEqual(cfg.fragment_retries, 10)

    def test_load_or_create_config_defaults_unknown_preset_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vod_downloader.config.json"
            path.write_text(
                json.dumps(
                    {
                        "quality_label": "not-a-quality",
                        "audio_label": "not-an-audio-preset",
                    }
                ),
                encoding="utf-8",
            )

            cfg = load_or_create_config(path)

            self.assertEqual(cfg.quality_label, "Best available (H.264+AAC MP4 preferred)")
            self.assertEqual(cfg.audio_label, "Audio only (m4a - fast, no conversion)")


if __name__ == "__main__":
    unittest.main()
