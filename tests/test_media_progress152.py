"""Offline checks for the production engine and persisted worker progress."""
import unittest
from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from yt_downloader import jobs, media_pipeline, media_probe


class Progress(unittest.TestCase):
    def test_combined_output_does_not_restart_when_audio_begins(self):
        def track(key, length):
            return SimpleNamespace(kind="audio", ref=key, fmt={"format_id": key, "filesize": length})
        events = []
        meter = media_pipeline.OutputProgress(events.append)
        video, audio = track("v", 90), track("a", 10)
        meter.begin([video, video, audio], {}, {})
        meter.select(video)
        meter(dict(phase="fetching", downloaded_bytes=89))
        meter.completed = 90
        meter.select(audio)
        meter(dict(phase="fetching"))
        meter(dict(phase="fetching", downloaded_bytes=5, total_bytes=10))
        self.assertEqual([(e["downloaded_bytes"], e["total_bytes"]) for e in events],
                         [(89, 100), (90, 100), (95, 100)])
        meter.begin([video, audio, track("other", None)], {}, {"v": object()})
        meter.select(audio)
        meter(dict(phase="fetching", downloaded_bytes=2))
        self.assertIsNone(events[-1]["total_bytes"])
        self.assertEqual(events[-1]["downloaded_bytes"], 2)

    def test_engine_filters_private_fields(self):
        class Engine(nullcontext):
            def __init__(self, config):
                super().__init__(self)
                self.hook = config["progress_hooks"][0]

            def dl(self, name, info, **kwargs):
                self.hook(dict(status="downloading", downloaded_bytes=8, info_dict=info, filename=name))
                self.hook(dict(status="finished", downloaded_bytes=13, total_bytes=13))
                return True, True

        events = []
        with patch.object(media_probe.app_paths, "get_yt_dlp", return_value=SimpleNamespace(YoutubeDL=Engine)):
            with media_probe.engine({}, None, lambda: None, events.append) as ydl:
                ydl.dl("private", dict(title="private", url="private", filesize=13))
        self.assertEqual(events[0], dict(phase="fetching", total_bytes=13))
        self.assertEqual(events[1]["downloaded_bytes"], 8)
        self.assertTrue(events[2]["finished"])
        self.assertNotIn("private", str(events))

    def test_fast_batch_preserves_transitions_and_limits_byte_updates(self):
        def download(url, idx, opts, session, scope, check, report):
            report(dict(phase="planning"))
            report(dict(phase="fetching"))
            for count in range(1, 100):
                report(dict(downloaded_bytes=count))
            report(dict(downloaded_bytes=100, finished=True))
            for phase in ("converting", "verifying", "publishing"):
                report(dict(phase=phase))
            return dict(status="completed")

        app = Mock(state=Path.cwd())
        app.accounts.session.return_value = None
        payload = dict(context={}, options={}, scope="guest", access=dict(access_mode="guest"),
                       follow=False, instance="default", urls=["a", "b"], indices=[0, 1])
        with patch.object(jobs, "tool_access", return_value=nullcontext()), patch.object(
                jobs, "validate_schema"), patch.object(media_pipeline, "download_one", download), patch.object(
                jobs.time, "monotonic", return_value=0):
            jobs._run_job(app, "job", "token", payload)
        events = [call.args[2]["progress"] for call in app.store.save.call_args_list
                  if call.args[2].get("progress")]
        for idx in range(2):
            rows = [e for e in events if e["index"] == idx]
            self.assertEqual([e["phase"] for e in rows], [
                "probing", "planning", "fetching", "fetching", "fetching", "converting", "verifying", "publishing"])
            self.assertEqual([e["downloaded_bytes"] for e in rows[2:5]], [None, 1, 100])
