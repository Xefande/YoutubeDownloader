"""Desktop rendering of a saved fallback video with optional subtitles missing."""
import unittest
from copy import deepcopy
from unittest.mock import Mock

from yt_downloader.automation_ui import Automation
from yt_downloader.contracts import AppError, snapshot


def saved(index=0):
    path = f"clip-{index}.mp4"
    return dict(index=index, status="completed", file_path=path, has_video=True, resolution="1280x720",
                artifacts=[dict(kind="video", file_path=path)], requested_quality="4K", selected_quality="720p",
                fallback_reason="lower quality")


def partial(index=0, kind="subtitle", reason="FORMAT_UNAVAILABLE", language="en"):
    missing = dict(kind=kind, language=language, reason=reason, retryable=False, track_id=None)
    return dict(saved(index), status="partial", missing_outputs=[missing], error=AppError("PARTIAL").as_dict())


class MissingSubtitlesTests(unittest.TestCase):
    def render(self, items, status="partial"):
        ui = Mock(checking_download=False, own_job=False, results=[])
        result = snapshot("download", "job_example1", status, total=len(items), items=items,
                          error=AppError("PARTIAL" if status == "partial" else "FORMAT_UNAVAILABLE"))
        before = deepcopy(result)
        Automation.observe(ui, result)
        self.assertEqual(result, before)
        ui._download_finished.assert_called_once()
        return ui._download_finished.call_args.args, "\n".join(c.args[0] for c in ui._log.call_args_list)

    def test_saved_fallback_explains_optional_english_subtitles(self):
        outcome, activity = self.render([partial()])
        self.assertEqual(outcome, ("warning", "Video saved", "English subtitles unavailable"))
        for text in ("clip-0.mp4", "1280x720", "4K → 720p", "English subtitles unavailable"):
            self.assertIn(text, activity)
        for text in ("PARTIAL", "Partial", "{", "retryable"):
            self.assertNotIn(text, activity)

    def test_multiple_saved_videos_show_languages_by_item(self):
        outcome, activity = self.render([saved(), partial(1), partial(2, language="hu")])
        self.assertEqual(outcome[1], "3 videos saved")
        self.assertIn("English subtitles unavailable", activity)
        self.assertIn("Missing subtitles: hu", activity)
        self.assertNotIn("PARTIAL", activity)

    def test_other_missing_outputs_and_transfer_errors_stay_partial(self):
        for item in (partial(kind="audio"), partial(reason="NETWORK"), partial(reason="OUTPUT_ERROR"),
                     dict(partial(), has_video=False), dict(partial(), file_path=None)):
            with self.subTest(item=item):
                outcome, activity = self.render([item])
                self.assertEqual(outcome[:2], ("warning", "Partial"))
                self.assertIn(item["missing_outputs"][0]["reason"], activity)
                self.assertNotIn("{", activity)

    def test_strict_failure_is_visible_even_in_mixed_batch(self):
        failed = dict(index=1, status="failed", error=AppError(
            "FORMAT_UNAVAILABLE", "Missing required subtitle: en.").as_dict())
        for items, status in (([failed], "failed"), ([partial(), failed], "partial")):
            with self.subTest(status=status):
                outcome, activity = self.render(items, status)
                self.assertEqual(outcome[1], status.title())
                self.assertIn("Missing required subtitle: en.", activity)
