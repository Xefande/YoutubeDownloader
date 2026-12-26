from contextlib import nullcontext
import unittest
from unittest.mock import Mock, patch

from yt_downloader import studio_download as studio, studio_windows as win, youtube_offline as offline
from yt_downloader.contracts import AppError

ID = "abc123_XYZ-"
EDITOR = f"https://studio.youtube.com/video/{ID}/edit"
WATCH = f"https://www.youtube.com/watch?v={ID}"


class Surface:
    """Synthetic Windows controls, with no Chrome process or user data."""
    def __init__(self):
        self.open = False
        self.actions = []
        self.ready = False
        self.labels = {"link": "Letöltés", "row": "Letöltés", "video": "https://youtu.be/" + ID,
                       "share": "Megosztás", "offline": "Letöltés", "done": "Letöltve"}
        self.fields = {"doc": EDITOR, "title": "Title"}
        self.hwnd = 1

    def scope(self):
        return nullcontext()

    def foreground(self):
        return self.hwnd

    def visible(self, obj):
        return bool(obj)

    def prop(self, element, key):
        if key == win.NAME:
            return self.labels.get(element)
        if key == win.AUTO_ID and element == "group":
            return "actions"
        if key == win.OFFSCREEN:
            return False

    def value(self, obj):
        return self.fields.get(obj)

    def parent(self, element):
        return "group" if element == "share" else None

    def document(self, hwnd):
        return "doc"

    def find(self, root, *criteria):
        fields = dict(criteria)
        if root == "row" and fields == {win.CONTROL: win.HYPERLINK}:
            return "link"
        if win.AUTO_ID in fields and root == "doc":
            return {"video-link": "video", "textbox": "title", "overflow-menu-button": "menu",
                    "text-item-0": "row" if self.open else None}.get(fields[win.AUTO_ID])
        if root == "doc" and fields.get(win.NAME) == "Megosztás":
            return "share"
        if root == "group":
            for name in (["done"] if self.ready else ["offline"]):
                if self.labels[name] == fields.get(win.NAME):
                    return name
        return None

    def invoke(self, element):
        self.actions.append(element)
        if element == "menu":
            self.open = not self.open
        if element == "offline":
            self.ready = True


class ChromeDownloads(unittest.TestCase):
    def setUp(self):
        self.ui = Surface()
        self.output = Mock()
        self.enterContext(patch.object(win, "browser_for_window", return_value="Chrome"))
        self.enterContext(patch.object(studio.time, "sleep"))

    def run_studio(self, dry=False):
        return studio._request(self.ui, "chrome", ID, Mock(), Mock(), self.output, dry)

    def test_exact_upload_uses_the_link_once_after_starting_observation(self):
        self.output.begin.side_effect = lambda: self.assertEqual(self.ui.actions, ["menu"])
        self.assertEqual(self.run_studio(), "Title")
        self.output.begin.assert_called_once()
        self.assertEqual(self.ui.actions, ["menu", "link"])

    def test_check_only_closes_its_menu_without_file_or_download(self):
        self.assertIsNone(self.run_studio(True))
        self.output.begin.assert_not_called()
        self.assertEqual(self.ui.actions, ["menu", "menu"])

    def test_studio_error_does_not_wait_for_a_missing_editor(self):
        self.ui.labels["video"] = None
        find = self.ui.find
        def error_page(root, *criteria):
            if dict(criteria) == {win.CONTROL: win.TEXT, win.NAME: "Hoppá, valami hiba történt."}:
                return "error"
            return find(root, *criteria)
        self.ui.find = error_page
        with patch.object(studio.time, "sleep", side_effect=AssertionError("unexpected wait")):
            with self.assertRaisesRegex(AppError, "active Chrome channel"):
                self.run_studio()
        self.assertFalse(self.ui.actions)
        self.output.begin.assert_not_called()

    def test_wrong_upload_changed_title_and_disabled_or_renamed_actions(self):
        self.ui.labels["video"] = "https://youtu.be/different12"
        self.assertIsNone(studio._editor(self.ui, "doc", ID))
        self.ui = Surface()
        self.ui.open = True
        self.ui.labels["link"] = "Delete"
        self.assertIsNone(studio._download_item(self.ui, "doc"))
        self.ui.labels["row"] = "Delete"
        self.assertIsNone(studio._download_item(self.ui, "doc"))
        self.assertFalse(self.ui.actions)
        self.ui = Surface()
        self.output.begin.side_effect = lambda: self.ui.fields.update(title="Other")
        with self.assertRaises(AppError):
            self.run_studio()
        self.assertEqual(self.ui.actions, ["menu"])

    def test_switched_tab_or_foreground_stops_before_request(self):
        for change in (lambda: self.ui.fields.update(doc=EDITOR + "?other=1"),
                       lambda: setattr(self.ui, "hwnd", 2)):
            self.ui = Surface()
            self.output.begin.side_effect = change
            with self.assertRaises(AppError) as error:
                self.run_studio()
            self.assertEqual(error.exception.code, "CONFLICT")
            self.assertEqual(self.ui.actions, ["menu"])

    def test_non_chrome_and_lookalike_origins_are_rejected(self):
        for address in ("https://studio.youtube.com.evil.example/video/" + ID + "/edit", WATCH,
                        EDITOR + "#other", "http://" + EDITOR[8:]):
            self.ui.fields["doc"] = address
            self.assertIsNone(win.active_document(self.ui, "chrome", EDITOR))
        self.ui.fields["doc"] = EDITOR
        with patch.object(win, "browser_for_window", return_value=None):
            self.assertIsNone(win.active_document(self.ui, "chrome", EDITOR))

    def watch(self, dry=False):
        return offline._watch(self.ui, "chrome", WATCH, Mock(), Mock(), dry)

    def test_offline_action_needs_explicit_confirmation_from_youtube(self):
        self.ui.fields["doc"] = WATCH
        self.assertEqual(self.watch(True), {"dry_run": True})
        self.assertFalse(self.ui.actions)
        self.assertEqual(self.watch(), {"offline": True})
        self.assertEqual(self.ui.actions, ["offline"])
        # An existing download must never be toggled off.
        self.assertEqual(self.watch(), {"offline": True})
        self.assertEqual(self.ui.actions, ["offline"])

    def test_ad_outside_video_actions_is_not_a_download(self):
        self.ui.fields["doc"] = WATCH
        find = self.ui.find
        self.ui.find = lambda parent, *args: ("advert" if parent == "doc" and
            dict(args).get(win.NAME) == "Download" else find(parent, *args))
        self.ui.labels["offline"] = "Subscribe"
        with patch.object(offline.time, "monotonic", side_effect=[0, 0, 0, 6, 6]):
            with self.assertRaises(AppError):
                self.watch()
        self.assertFalse(self.ui.actions)

    def test_autoplay_cannot_change_download_target(self):
        self.ui.fields["doc"] = WATCH
        self.ui.invoke = lambda item: self.ui.fields.update(doc=WATCH + "X")
        with self.assertRaises(AppError) as error:
            self.watch()
        self.assertEqual(error.exception.code, "CONFLICT")
