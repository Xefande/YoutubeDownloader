"""Synthetic release inputs. These tests never start a build or contact Google."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import release_tools as release
from yt_downloader import google_channel
from yt_downloader.account_service import AccountService


class PublicDesktopClientTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()
        self.source = self.base / "sample.json"
        self.app = dict(client_id="synthetic.apps.googleusercontent.com", client_secret="fixture-secret",
                        auth_uri="https://accounts.google.com/o/oauth2/auth",
                        token_uri="https://oauth2.googleapis.com/token", redirect_uris=["http://localhost"],
                        project_id="omitted-test-project")

    def test_client_free_and_undeclared_release_are_rejected(self):
        for source, audience in ((None, "testing"), (self.source, "unknown"), (Path("relative"), "production")):
            with self.assertRaises(ValueError):
                release._public_client_data(source, self.scratch, audience)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_only_two_fields_in_data(self):
        self.source.write_text(json.dumps({"installed": self.app}), encoding="utf-8-sig")
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            args = release._public_client_data(self.source, self.scratch, "testing")
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        target = self.scratch / "google_desktop_public.json"
        self.assertEqual(args, ["--add-data", f"{target}{os.pathsep}yt_downloader"])
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")),
                         dict(client_id=self.app["client_id"], client_secret=self.app["client_secret"],
                              audience="testing"))
        self.assertNotIn(str(self.source), str(args))
        self.assertNotIn(self.app["client_secret"], str(args))

    def test_private_or_invalid_input_never_staged(self):
        for data in ({"web": self.app}, {"api_key": "synthetic"}, {"access_token": "synthetic"},
                     {"installed": self.app, "refresh_token": "synthetic"},
                     {"installed": dict(self.app, redirect_uris=["https://example.invalid"])},
                     {"installed": dict(self.app, client_secret="AIzaSynthetic")},
                     {"installed": dict(self.app, token_uri="https://example.invalid")},
                     *({"installed": dict(self.app, **{key: "synthetic"})}
                       for key in ("access_token", "refresh_token", "api_key", "private_key"))):
            with self.subTest(fields=list(data)):
                self.source.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError) as caught:
                    release._public_client_data(self.source, self.scratch, "testing")
                self.assertNotIn("synthetic", str(caught.exception))
                self.assertNotIn(str(self.source), str(caught.exception))
                self.assertEqual(list(self.scratch.iterdir()), [])

    def test_inside_checkout_rejected(self):
        self.source.write_text(json.dumps({"installed": self.app}), encoding="utf-8")
        with patch.object(release, "ROOT", self.base), self.assertRaises(ValueError):
            release._public_client_data(self.source, self.scratch, "testing")

    def test_command_line_requires_desktop_client_and_audience(self):
        args = ["release_tools.py", "build", "--signing-certificate-thumbprint", "test"]
        with patch.object(release, "build_release") as build:
            source = ["--public-google-desktop-client", str(self.source)]
            for extra in ([], source, ["--google-audience", "production"]):
                with patch.object(sys, "argv", args + extra), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        release.main()
            build.assert_not_called()
            with patch.object(sys, "argv", args + source + ["--google-audience", "testing"]):
                self.assertEqual(release.main(), 0)
                self.assertEqual(build.call_args.kwargs["public_google_desktop_client"], self.source)
                self.assertEqual(build.call_args.kwargs["google_audience"], "testing")

    def test_exact_frozen_client_overrides_old_developer_config_and_survives_restart(self):
        package = self.scratch / "yt_downloader"
        package.mkdir()
        self.source.write_text(json.dumps({"installed": self.app}))
        release._public_client_data(self.source, package, "testing")
        with (patch.object(sys, "frozen", True, create=True),
              patch.object(sys, "_MEIPASS", str(self.scratch), create=True),
              patch.object(google_channel, "__file__", str(package / "google_channel.py"))):
            self.assertEqual(google_channel.publisher_audience(), "testing")
            service = Mock()
            self.assertEqual(AccountService._current_client(service), google_channel.read_client(self.source))
            service.vault.read.assert_not_called()
            (package / "google_desktop_public.json").unlink()
            self.assertIsNone(google_channel.publisher_client())

    def test_signed_payload_requires_matching_unique_native_data(self):
        member = r"yt_downloader\google_desktop_public.json"
        data = dict(client_id=self.app["client_id"], client_secret=self.app["client_secret"], audience="testing")
        raw = json.dumps(data).encode()
        archive = Mock(toc=[member])
        archive.extract.return_value = raw
        release.verify_embedded_client(archive, "testing", raw)
        for names, content, audience in (
                ([], raw, "testing"), ([member, member.lower().replace("\\", "/")], raw, "testing"),
                (["wrong/google_desktop_public.json"], raw, "testing"),
                ([member], raw, "production"), ([member], b"{}", "testing"),
                ([member], json.dumps(dict(data, refresh_token="fixture")).encode(), "testing"),
                ([member], json.dumps(dict(data, client_secret="other")).encode(), "testing")):
            archive.toc, archive.extract.return_value = names, content
            with self.assertRaises(ValueError) as caught:
                release.verify_embedded_client(archive, audience, raw)
            self.assertNotIn("fixture", str(caught.exception))
