from __future__ import annotations

import unittest
from yt_dlp import YoutubeDL

from yt_downloader.formats import build_audio_only_format, build_video_format, choose_merge_output_format


class FormatBuilderTests(unittest.TestCase):
    def test_actual_engine_honors_language_before_codec_and_muxed_fallback(self):
        streams = [
            ("english", "m4a", "none", "mp4a.40.2", "en"),
            ("hungarian", "webm", "none", "opus", "hu"),
            ("video", "mp4", "avc1.640028", "none", None),
            ("combined", "mp4", "avc1.640028", "mp4a.40.2", "en"),
        ]
        formats = [dict(format_id=i, url="https://example.test/" + i, ext=ext, vcodec=v,
                        acodec=a, language=lang, height=1080 if v != "none" else None,
                        protocol="https") for i, ext, v, a, lang in streams]
        with YoutubeDL({"quiet": True}, auto_init=False) as engine:
            selector = engine.build_format_selector(build_video_format(
                max_height=1080, max_video_bitrate_kbps=None, audio_lang_code="hu"))
            selected, = engine._select_formats(formats, selector)
            self.assertEqual(selected["format_id"], "video+hungarian")
            selected, = engine._select_formats([formats[-1]], selector)
            self.assertEqual(selected["format_id"], "combined")

    def test_4k_video_prefers_resolution_before_h264_fallback(self):
        fmt = build_video_format(max_height=2160, max_video_bitrate_kbps=4000, audio_lang_code="de")

        self.assertTrue(fmt.startswith("bv[height<=2160][tbr<=4000]+ba[language^=de]/"))
        self.assertIn("bv*[height<=2160][tbr<=4000]+ba", fmt)

    def test_1080p_video_prefers_h264_aac_first(self):
        fmt = build_video_format(max_height=1080, max_video_bitrate_kbps=None, audio_lang_code="hu")

        self.assertTrue(fmt.startswith("bv[height<=1080][vcodec^=avc1]+ba[acodec^=mp4a][language^=hu]/"))
        self.assertIn("bv[height<=1080]+ba[language^=hu]", fmt)

    def test_audio_only_format_uses_requested_language_when_available(self):
        self.assertEqual(
            build_audio_only_format(audio_preset_key="Audio only (m4a - fast, no conversion)", audio_lang_code="en"),
            "bestaudio[ext=m4a][language^=en]/bestaudio[language^=en]/b[language^=en]/bestaudio[ext=m4a]/bestaudio/b",
        )
        self.assertEqual(
            build_audio_only_format(audio_preset_key="Audio only (mp3 - requires ffmpeg)", audio_lang_code="default"),
            "bestaudio/b",
        )

    def test_merge_container_uses_mkv_above_1080p(self):
        self.assertEqual(choose_merge_output_format("mp4", 2160), "mkv")
        self.assertEqual(choose_merge_output_format("mp4", 1080), "mp4")
        self.assertEqual(choose_merge_output_format("mp4", None), "mp4")


if __name__ == "__main__":
    unittest.main()

