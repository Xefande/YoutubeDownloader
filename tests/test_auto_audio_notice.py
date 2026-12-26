import unittest

from yt_downloader.media_select import Plan, Track, choose_audio


class AutoAudioNoticeTests(unittest.TestCase):
    def test_multiple_candidates_only_warn_on_language_fallback(self):
        tracks = [
            Track("audio", lang, "original", [dict(acodec="aac", vcodec="none")], ref)
            for lang, ref in [("hu", "a_123"), ("en", "a_456")]
        ]
        for options, expected in [
            ({}, []),
            ({"audio_lang": "fr"}, ["Requested fr, selected hu (original)."]),
        ]:
            with self.subTest(options=options):
                plan = Plan()
                selected = choose_audio(tracks, options, plan)
                self.assertEqual(selected[0].public()["track_id"], "a_123")
                self.assertEqual(plan.warnings, expected)
