import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_downloader import application, cli, jobs, mcp_server, media_probe
from yt_downloader.contracts import AGE_CHECK_URL, AppError


URL = "https://youtu.be/abcdefghijk"
REASON = "Private video. Sign in with an authorized account. provider-marker"


class PrivateAccess(unittest.TestCase):
    def test_real_engine_preserves_the_provider_denial(self):
        module = media_probe.app_paths.get_yt_dlp()

        def extract(ydl, url, download):
            if ydl.params.get("ignore_no_formats_error"):
                return dict(id="abcdefghijk", formats=[])
            raise Exception(REASON)

        with patch.object(module.YoutubeDL, "extract_info", new=extract):
            with self.assertRaises(AppError) as caught:
                with media_probe.engine({}, None, lambda: None, lambda _: None) as ydl:
                    media_probe.metadata(ydl, URL, lambda: None)
            self.assert_private_error(caught.exception.as_dict())

    def test_empty_or_storyboard_only_response_is_not_a_missing_audio_track(self):
        engine = Mock()
        for tracks in ([], [dict(vcodec="images", acodec="none", url="thumbnail")]):
            engine.extract_info.return_value = dict(id="abcdefghijk", url=URL, formats=tracks)
            with self.assertRaises(AppError) as caught:
                media_probe.metadata(engine, URL, lambda: None)
            self.assertEqual(caught.exception.code, "UNAVAILABLE")

    def assert_private_error(self, error):
        self.assertEqual(error["code"], "AUTH_REQUIRED")
        self.assertIn("private", error["message"].casefold())
        action = error["action"].casefold()
        for word in ("approved", "profile", "access"):
            self.assertIn(word, action)
        self.assertNotIn(AGE_CHECK_URL, str(error))
        self.assertNotIn("provider-marker", str(error))

    def test_denial_without_playable_streams(self):
        for fields in (
            dict(availability="private"),
            dict(reason=REASON),
            dict(playabilityStatus=dict(reason=REASON)),
            dict(playabilityStatus=dict(messages=[REASON])),
            dict(availability="private", age_limit=18),
            dict(availability="private", age_limit=18,
                 formats=[dict(vcodec="none", acodec="none", ext="mhtml")]),
        ):
            with self.subTest(fields=fields):
                engine = Mock()
                engine.extract_info.return_value = {"id": "abcdefghijk", "formats": [], **fields}
                with self.assertRaises(AppError) as caught:
                    media_probe.metadata(engine, URL, lambda: None)
                self.assert_private_error(caught.exception.as_dict())

    def test_provider_exception_is_sanitized(self):
        self.assert_private_error(media_probe.sanitized(Exception(REASON)).as_dict())

    def test_listed_streams_do_not_override_access_requirements(self):
        for availability in ("private", "needs_auth"):
            for linked, status in ((False, "OK"), (True, "LOGIN_REQUIRED")):
                with self.subTest(availability=availability, linked=linked, status=status):
                    engine = Mock()
                    engine.extract_info.return_value = dict(
                        id="abcdefghijk", availability=availability, age_limit=18,
                        playabilityStatus=dict(status=status), formats=[dict(vcodec="avc1", acodec="aac")])
                    with self.assertRaises(AppError) as caught:
                        media_probe.metadata(engine, URL, lambda: None, linked=linked)
                    if availability == "private":
                        self.assert_private_error(caught.exception.as_dict())
                    else:
                        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
                        self.assertIn(AGE_CHECK_URL, caught.exception.action)

    def test_explicit_refusal_beats_listed_formats_even_on_linked_profile(self):
        for reason, code in ((REASON, "AUTH_REQUIRED"), ("Confirm your age", "AUTH_REQUIRED"),
                             ("Video unavailable", "UNAVAILABLE")):
            with self.subTest(reason=reason):
                engine = Mock()
                engine.extract_info.return_value = dict(
                    id="abcdefghijk", playabilityStatus=dict(status="UNPLAYABLE", reason=reason),
                    formats=[dict(vcodec="avc1", acodec="aac")])
                with self.assertRaises(AppError) as caught:
                    media_probe.metadata(engine, URL, lambda: None, linked=True)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(AGE_CHECK_URL in caught.exception.action, reason == "Confirm your age")

    def test_linked_private_video_with_playable_media(self):
        engine = Mock()
        engine.extract_info.return_value = dict(
            id="abcdefghijk", availability="private", age_limit=18,
            formats=[dict(format_id="1", width=1920, height=1080, vcodec="avc1",
                          acodec="mp4a.40.2", ext="mp4")])
        with patch.object(media_probe, "engine", return_value=contextlib.nullcontext(engine)):
            data = media_probe.probe(dict(url=URL), object(), "offline")
        self.assertEqual(data["access_mode"], "linked")
        self.assertTrue(data["tracks"])

    def test_cli_and_mcp_private_denials(self):
        engine = Mock()
        engine.extract_info.return_value = dict(
            id="abcdefghijk", formats=[], availability="private", age_limit=18,
            playabilityStatus=dict(status="LOGIN_REQUIRED", reason=REASON))

        def worker(app, payload):
            return media_probe.probe(payload["options"], None, payload["scope"])

        with contextlib.ExitStack() as stack:
            home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(patch.object(application, "default_home", return_value=home))
            stack.enter_context(patch.object(jobs, "_probe", worker))
            stack.enter_context(patch.object(media_probe, "engine", return_value=contextlib.nullcontext(engine)))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = cli.run(["probe", "--url", URL, "--json"])
            with self.subTest(channel="cli"):
                self.assertEqual(code, AppError("AUTH_REQUIRED").exit_code)
                self.assert_private_error(json.loads(output.getvalue())["error"])
            server = mcp_server.Server(dict(channel="mcp"), io.BytesIO())
            server.ready = True
            reply = server.handle("tools/call", dict(name="ytd_probe", arguments=dict(url=URL)))
            with self.subTest(channel="mcp"):
                self.assertTrue(reply["isError"])
                self.assert_private_error(reply["structuredContent"]["error"])
