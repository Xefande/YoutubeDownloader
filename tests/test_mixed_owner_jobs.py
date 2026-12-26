"""Offline mixed batches through the desktop and MCP job entry points."""
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import os
import unittest
from pathlib import Path
import test_private_original_flow as original
from yt_downloader import media_pipeline, owner_grant
from yt_downloader.contracts import source


@unittest.skipUnless(os.name == "nt", "Windows protected profile storage")
class MixedOwnerJobs(unittest.TestCase):
    setUp = original.PrivateOriginalFlow.setUp
    enable = original.PrivateOriginalFlow.enable
    prepare_source = original.PrivateOriginalFlow.prepare_source
    copy_source = original.PrivateOriginalFlow.copy_source

    def lookup_upload(self, host, target, *, token):
        query = parse_qs(urlsplit(target).query)
        if query["id"] == [self.video["id"]]:
            return original.PrivateOriginalFlow.lookup_upload(self, host, target, token=token)
        self.assertEqual(query["part"], ["snippet,status"])
        return dict(items=[dict(id=query["id"][0], status=dict(privacyStatus="public"))])

    def public_download(self, url, index, options, session, scope, check, progress):
        from test_jobs151 import fixture
        row = fixture("examples")["download"]["items"][0]
        video_id = source(url)[0]
        path = Path(options["output"]) / (video_id + ".mp4")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic public download")
        row.update(index=index, video_id=video_id, file_path=str(path), size_bytes=path.stat().st_size)
        row["artifacts"][0].update(file_path=str(path), size_bytes=row["size_bytes"])
        return row

    def test_mixed_jobs_share_one_approval(self):
        self.prepare_source()
        self.enable()
        public = "https://www.youtube.com/watch?v=YE7VzlLtp-4"
        with patch.object(owner_grant, "connect", side_effect=AssertionError("repeat approval")) as approve, \
                patch.object(media_pipeline, "download_one", side_effect=self.public_download) as regular:
            for channel, urls in (("gui", [original.URL, public]), ("mcp", [public, original.URL])):
                with self.subTest(channel=channel):
                    folder = self.output / channel
                    args = dict(profile="studio", require_account=True, urls=urls, output=str(folder),
                                quality="720p", subtitles=[])
                    if channel == "gui":
                        result = self.gui.execute("download_batch", args)
                    else:
                        result = self.server.handle("tools/call", dict(
                            name="ytd_download_batch", arguments=args))["structuredContent"]
                    self.assertEqual([row["video_id"] for row in result["items"]],
                                     [source(url)[0] for url in urls], result)
                    self.assertEqual([row["input_index"] for row in result["items"]], [0, 1])
                    self.assertEqual(result["status"], "completed", result)
                    for item in result["items"]:
                        self.assertTrue(Path(item["file_path"]).is_file())
                    regular.assert_called_once()
                    self.assertEqual(regular.call_args.args[0], public)
                    regular.reset_mock()
            approve.assert_not_called()
            self.assertEqual(self.fetch.call_count, 2)

    def test_wrong_owner_does_not_drop_later_public_items(self):
        self.video["channel_id"] = "UC" + "x" * 22
        urls = [original.URL, "https://www.youtube.com/watch?v=YE7VzlLtp-4", "https://www.youtube.com/watch?v=EXAMPLE0002"]
        with patch.object(media_pipeline, "download_one", side_effect=self.public_download) as regular:
            result = self.gui.execute("download_batch", dict(
                profile="studio", require_account=True, urls=urls, output=str(self.output)))
        self.assertEqual([call.args[0] for call in regular.call_args_list], urls[1:], result)
        self.assertEqual(result["items"][0]["error"]["code"], "POLICY_DENIED")
        self.assertEqual([row["input_index"] for row in result["items"]], [0, 1, 2])
        self.urls.assert_not_called()
