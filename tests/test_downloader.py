from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yt_downloader.config import AppConfig
from yt_downloader.downloader import build_download_plan, make_subtitle_renamer, resolve_output_dir


class DownloaderPlanTests(unittest.TestCase):
    def test_resolve_output_dir_keeps_absolute_and_roots_relative_in_app_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            self.assertEqual(resolve_output_dir("downloads", app_dir), app_dir / "downloads")

            absolute = app_dir / "absolute"
            self.assertEqual(resolve_output_dir(str(absolute), app_dir), absolute)

    def test_build_video_plan_adds_tooling_subtitles_dry_run_and_mkv_for_4k(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            deno = app_dir / "deno.exe"
            ffmpeg = app_dir / "ffmpeg.exe"
            deno.write_bytes(b"")
            ffmpeg.write_bytes(b"")
            cfg = AppConfig(
                out_dir="downloads",
                quality_label="2160p max (4K)",
                max_video_bitrate_kbps=6000,
                audio_track_lang="en",
                subs=True,
                subs_langs=["en", "hu", "en", "de"],
            )

            plan = build_download_plan(
                cfg=cfg,
                app_dir=app_dir,
                deno_exe=deno,
                ffmpeg_exe=ffmpeg,
                logger=object(),
                progress_hooks=[lambda event: None],
                dry_run=True,
            )

            opts = plan.ydl_opts
            self.assertEqual(plan.out_dir, app_dir / "downloads")
            self.assertEqual(opts["merge_output_format"], "mkv")
            self.assertEqual(opts["ffmpeg_location"], str(app_dir))
            self.assertEqual(opts["js_runtimes"], {"deno": {"path": str(deno)}})
            self.assertEqual(opts["remote_components"], set())
            self.assertEqual(opts["subtitleslangs"], ["en", "hu", "de"])
            self.assertTrue(opts["simulate"])
            self.assertIn("[height<=2160]", opts["format"])
            self.assertIn("[tbr<=6000]", opts["format"])
            self.assertEqual(len(opts["progress_hooks"]), 1)
            self.assertEqual(len(opts["postprocessor_hooks"]), 1)

    def test_build_audio_mp3_plan_adds_extract_audio_postprocessor(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            cfg = AppConfig(audio_only=True, audio_label="Audio only (mp3 - requires ffmpeg)", audio_track_lang="de")

            plan = build_download_plan(
                cfg=cfg,
                app_dir=app_dir,
                deno_exe=app_dir / "deno.exe",
                ffmpeg_exe=app_dir / "ffmpeg.exe",
                logger=object(),
            )

            self.assertEqual(plan.ydl_opts["format"], "bestaudio[language^=de]/b[language^=de]/bestaudio/b")
            self.assertEqual(plan.ydl_opts["postprocessors"][0]["key"], "FFmpegExtractAudio")
            self.assertEqual(plan.ydl_opts["postprocessors"][0]["preferredcodec"], "mp3")

    def test_subtitle_renamer_runs_after_final_move_and_preserves_hyphenated_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "video-id.en.vtt"
            path.write_text("WEBVTT", encoding="utf-8")
            # Raw downloader progress must never mutate files still owned by yt-dlp.
            make_subtitle_renamer()({"status": "finished", "filename": str(path)})
            self.assertTrue(path.exists())
            info = {"requested_subtitles": {"en": {"filepath": str(path)}}}
            make_subtitle_renamer()({"status": "finished", "postprocessor": "MoveFiles", "info_dict": info})

            names = {item.name for item in Path(tmp).iterdir()}
            self.assertNotIn("video-id.en.vtt", names)
            self.assertIn("video-id-EN.vtt", names)
            self.assertEqual(Path(info["requested_subtitles"]["en"]["filepath"]).name, "video-id-EN.vtt")

    def test_ffmpeg_location_tracks_actual_tool_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg = root / "tools" / "ffmpeg.exe"
            ffmpeg.parent.mkdir()
            ffmpeg.write_bytes(b"tool")
            plan = build_download_plan(cfg=AppConfig(), app_dir=root, deno_exe=root / "deno.exe",
                                       ffmpeg_exe=ffmpeg, logger=object())
            self.assertEqual(plan.ydl_opts["ffmpeg_location"], str(ffmpeg.parent))


if __name__ == "__main__":
    unittest.main()
