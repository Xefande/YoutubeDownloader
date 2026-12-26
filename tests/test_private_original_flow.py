"""Single-link private originals through the normal desktop and automation workers."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from yt_downloader import app_paths, application, cli, google_channel, jobs, mcp_server, owner_archive, owner_grant
from yt_downloader.consent import Consent
from yt_downloader.contracts import AppError
from yt_downloader.presets import QUALITY_PRESETS

URL = "https://youtu.be/abc_123-XYZ"
SIGNED = "https://storage.googleapis.com/synthetic/export.zip?signature=never-expose"


def dispatch(app, jid, token):
    jobs._run_job(app, jid, token, app.store.claim(jid, token))


@unittest.skipUnless(os.name == "nt", "Windows protected profile storage")
class PrivateOriginalFlow(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.output = self.home / "media"
        self.enterContext(patch.object(application, "default_home", return_value=self.home))
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.home / "missing"))
        self.enterContext(patch.object(jobs, "launch", dispatch))
        for target in ("socket.socket.connect", "webbrowser.open", "os.startfile", "tkinter.messagebox._show",
                       "yt_downloader.browser_ui.launch", "yt_downloader.media_pipeline.engine"):
            guard = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(guard.assert_not_called)

        self.enterContext(patch.object(google_channel, "publisher_client", return_value=None))
        self.enterContext(patch.object(google_channel, "source_client", return_value=None))
        gui = self.gui = application.Application(dict(channel="gui"))
        rev = gui.profiles.execute("profiles", {})["revision"]
        gui.profiles.execute("create_profile", dict(name="studio", revision=rev))
        instance = gui.execution(dict(profile="studio"))["instance"]
        service = gui.accounts
        client = google_channel.restore_client(dict(client_id="sample.apps.googleusercontent.com",
                                                     client_secret="synthetic"))
        service.configure_google(client)
        identity = dict(id="UC" + "t" * 22, title="Synthetic channel")
        connection = google_channel.Connection(identity, client.client_id, "synthetic-refresh-grant-for-studio")
        revision = service.set_channel("studio", None, connection, instance=instance)
        grant = dict(client_id=client.client_id, scope=owner_grant.SCOPE, access_token="fake",
                     expires_at=int(time.time()) + 3600)
        with patch.object(owner_grant, "connect", return_value=grant) as connect:
            service.approve_originals("studio", instance, None, revision,
                                      service.details("studio")["account_revision"], Consent(None),
                                      lambda *args: self.fail("unexpected sign-in"))
            connect.assert_called_once()

        self.video = dict(id="abc_123-XYZ", channel_id=identity["id"], title="Selected upload", duration=1.,
                          width=1920, height=1080, filename="synthetic.mp4", upload_date="20200101")

        def recheck(client, saved, cancellation, *, inspect_upload):
            self.assertEqual(saved, connection)
            return saved, inspect_upload("synthetic-token", identity["id"])

        self.verify = self.enterContext(patch.object(google_channel, "recheck", side_effect=recheck))
        self.lookup = self.enterContext(patch.object(google_channel, "_google", side_effect=self.lookup_upload))
        self.urls = self.enterContext(patch.object(owner_grant, "urls", return_value=[SIGNED]))
        self.fetch = self.enterContext(patch.object(owner_archive, "fetch", side_effect=self.copy_source))
        self.server = mcp_server.Server(dict(channel="mcp", roots=[str(self.output)], toolset="standard",
                                             account_profiles={"studio": instance}), io.BytesIO())
        self.server.ready = True

    def lookup_upload(self, host, target, *, token):
        self.assertEqual(host, "www.googleapis.com")
        query = parse_qs(urlsplit(target).query)
        self.assertEqual(query["id"], [self.video["id"]])
        if query["part"] == ["snippet,status"]:
            snippet = dict(channelId=self.video["channel_id"], title=self.video["title"],
                           publishedAt="2020-01-01T12:00:00Z")
            return dict(items=[dict(id=self.video["id"], snippet=snippet, status=dict(privacyStatus="private"))])
        self.assertEqual(query["part"], ["fileDetails"])
        details = dict(fileName=self.video["filename"], fileSize=self.video["size"], durationMs="1000",
                       videoStreams=[dict(widthPixels=1920, heightPixels=1080)])
        return dict(items=[dict(id=self.video["id"], fileDetails=details)])

    def enable(self):
        service = self.gui.accounts
        service.permissions("studio", service.details("studio")["account_revision"], cli=True, mcp=True)

    def prepare_source(self):
        ffmpeg = app_paths.get_tool_path("ffmpeg")
        if not ffmpeg.is_file() or not app_paths.get_tool_path("ffprobe").is_file():
            self.skipTest("Bundled FFmpeg and FFprobe required")
        self.source = self.home / "synthetic.mp4"
        subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-n",
                        "-f", "lavfi", "-i", "color=c=cyan:size=1920x1080:rate=10:duration=1",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1",
                        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(self.source)],
                       check=True, timeout=30)
        self.video["size"] = self.source.stat().st_size

    def copy_source(self, urls, video, path, check, progress):
        self.assertEqual(urls, [SIGNED])
        self.assertEqual(video, self.video)
        self.assertFalse(path.exists())
        check()
        shutil.copyfile(self.source, path)
        progress(dict(phase="fetching", downloaded_bytes=video["size"], total_bytes=video["size"]))

    def submit(self, channel, folder, guest=False, quality="720p"):
        if channel == "cli":
            flags = ["--guest"] if guest else ["--require-account"]
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                cli.run(["download", "--profile", "studio", *flags, "--url", URL, "--quality", quality,
                         "--no-subtitles", "--output", str(folder), "--json"])
            return json.loads(stdout.getvalue())
        access = dict(guest=True) if guest else dict(require_account=True)
        reply = self.server.handle("tools/call", dict(name="ytd_download", arguments=dict(
            access, profile="studio", url=URL, output=str(folder), quality=quality, subtitles=[])))
        return reply["structuredContent"]

    def verify_output(self, result, folder, resolution="1280x720"):
        self.assertNotIn("never-expose", json.dumps(result))
        self.assertNotIn(self.video["channel_id"], json.dumps(result))
        item, = result["items"]
        self.assertEqual(item["status"], "completed", result)
        self.assertEqual(item["video_id"], self.video["id"])
        self.assertEqual(item["resolution"], resolution)
        saved = Path(item["file_path"])
        self.assertTrue(saved.resolve().is_relative_to(folder))
        self.assertEqual(saved.stat().st_size, item["size_bytes"])
        probe = subprocess.check_output([str(app_paths.get_tool_path("ffprobe")), "-v", "error", "-show_entries",
                                         "stream=codec_type,width,height", "-of", "json", str(saved)], timeout=15)
        streams = json.loads(probe)["streams"]
        self.assertCountEqual([s["codec_type"] for s in streams], ["video", "audio"])
        picture, = [s for s in streams if s["codec_type"] == "video"]
        self.assertEqual(f"{picture['width']}x{picture['height']}", resolution)
        self.assertEqual([p for p in folder.rglob("*") if p.is_file()], [saved])
        self.verify.assert_called_once()
        self.assertEqual(self.lookup.call_count, 2)
        self.urls.assert_called_once()
        self.fetch.assert_called_once()
        self.assertFalse(self.fetch.call_args.args[2].exists())

    def test_cli_mcp_require_separate_permissions_before_network(self):
        for channel in ("cli", "mcp"):
            result = self.submit(channel, self.output / channel)
            self.assertIn(result["error"]["code"], ("AUTH_REQUIRED", "POLICY_DENIED"), result)
        self.verify.assert_not_called()
        self.urls.assert_not_called()
        self.fetch.assert_not_called()

    def test_cli_mcp_single_original(self):
        self.prepare_source()
        self.enable()
        for channel, quality, resolution in (("cli", "1080p", "1920x1080"), ("mcp", "720p", "1280x720")):
            with self.subTest(channel=channel):
                for provider in (self.verify, self.lookup, self.urls, self.fetch):
                    provider.reset_mock()
                folder = self.output / channel
                self.verify_output(self.submit(channel, folder, quality=quality), folder, resolution)

    def test_other_channels_video_never_starts_export(self):
        self.enable()
        self.video["channel_id"] = "UC" + "x" * 22
        result = self.submit("cli", self.output / "wrong-owner")
        self.assertEqual(result["error"]["code"], "POLICY_DENIED", result)
        self.lookup.assert_called_once()
        self.urls.assert_not_called()
        self.fetch.assert_not_called()

    def test_explicit_guest_never_reads_owner_grant(self):
        self.enable()
        with patch("yt_downloader.media_pipeline.engine", side_effect=AppError("AUTH_REQUIRED")), \
                patch("yt_downloader.media_pipeline.preflight"):
            for channel in ("cli", "mcp"):
                result = self.submit(channel, self.output / channel, guest=True)
                self.assertEqual(result["access_mode"], "guest", result)
        self.verify.assert_not_called()
        self.urls.assert_not_called()
        self.fetch.assert_not_called()

    def test_one_click_in_desktop_profile(self):
        import gc
        from yt_downloader.ui import App

        self.prepare_source()
        self.addCleanup(gc.collect)
        ui = App(config_path=self.home / "missing", hidden=True)
        try:
            ui.withdraw()
            self.assertTrue(ui.load_profile("studio"))
            self.assertTrue(ui.use_account.get())
            folder = self.output / "gui"
            ui.var_out.set(str(folder))
            ui.var_open_folder.set(False)
            ui.var_subs.set(False)
            ui.var_quality.set(next(name for name, height in QUALITY_PRESETS.items() if height == 720))
            ui.txt_urls.insert("1.0", URL)
            ui.update()
            ui.btn_start.invoke()
            deadline = time.monotonic() + 15
            while ui.downloading and time.monotonic() < deadline:
                ui.update()
                time.sleep(.015)
            ui.update()
            self.assertFalse(ui.downloading)
            self.assertTrue(ui.job_scope["require_account"])
            self.verify_output(dict(items=ui.results), folder)
        finally:
            ui.destroy()
