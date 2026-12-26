import unittest
from unittest.mock import Mock, patch

from yt_downloader.automation_ui import Automation


class WatchButtonTests(unittest.TestCase):
    video = "https://www.youtube.com/watch?v=abc_123-XYZ"

    def setUp(self):
        self.ui = Automation()
        self.ui.btn_watch = Mock()
        self.ui._get_urls = Mock()
        self.ui._log = Mock()

    @patch("yt_downloader.browser_ui.launch")
    def test_invalid_or_multiple(self, launch):
        for urls in ([], [self.video, self.video], ["https://www.youtube.com/playlist?list=PL123"],
                     ["https://example.com/watch?v=abc_123-XYZ"], [self.video[:-1]]):
            self.ui._get_urls.return_value = urls
            self.assertIsNone(self.ui.watch_target(urls))
            self.ui.watch_video()
        launch.assert_not_called()

    @patch("yt_downloader.browser_ui.launch")
    def test_explicit_click_only(self, launch):
        self.ui._get_urls.return_value = ["https://youtu.be/abc_123-XYZ?t=60"]
        self.assertEqual(self.ui.watch_target(self.ui._get_urls()), self.video)
        launch.assert_not_called()
        self.ui.watch_video()
        self.assertEqual(launch.call_args.args[:3], (self.ui, self.video, "Automatic"))
        launch.call_args.args[3](True)
        self.ui._log.assert_not_called()
        self.ui.youtube_browser = "Edge"
        self.ui.watch_video()
        self.assertEqual(launch.call_args.args[:3], (self.ui, self.video, "Edge"))
        launch.call_args.args[3](False)
        self.ui._log.assert_called_once()
        self.ui.btn_watch.state.assert_called_with(["!disabled"])
