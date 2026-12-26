import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_downloader import application, cli, jobs, mcp_server, media_probe
from yt_downloader.contracts import AppError

URL = "https://youtu.be/abcdefghijk"


class AgeAccess(unittest.TestCase):
    def test_storyboards_are_not_playable_media(self):
        ydl = Mock()
        ydl.extract_info.return_value = dict(id="abcdefghijk", age_limit=18,
                                            formats=[dict(vcodec="none", acodec="none", ext="mhtml")])
        with self.assertRaises(AppError) as error:
            media_probe.metadata(ydl, URL, lambda: None)
        self.assertEqual(error.exception.code, "AUTH_REQUIRED")
        self.assertIn("verify your age", error.exception.action)

    def test_desktop_delivers_denial_without_turning_off_account(self):
        from yt_downloader.automation_ui import Automation
        ui = Mock(view_epoch=1, _is_destroying=False)
        ui.use_account.get.return_value = True
        callback = Mock()
        with patch("yt_downloader.automation_ui.threading.Thread") as thread:
            Automation.call(ui, "probe", {}, callback)
            send = thread.call_args.kwargs["args"][-1]
            result = dict(error=media_probe.sanitized(Exception("confirm your age")).as_dict())
            send(result)
        callback.assert_called_once_with(result)
        ui.use_account.set.assert_not_called()
        ui.forget_private.assert_not_called()

    def test_denials(self):
        for reason in ("Sign in to confirm your age", "Age verification required",
                       "age-restricted video", "Verify your age"):
            error = media_probe.sanitized(Exception(reason + " private-marker"))
            self.assertEqual(error.code, "AUTH_REQUIRED")
            self.assertIn("verify your age", error.action)
            self.assertNotIn("private-marker", str(error.as_dict()))

    def test_video_notice_is_not_a_request_to_verify_the_account_age_again(self):
        engine = Mock()
        engine.extract_info.return_value = dict(id="abcdefghijk", age_limit=18,
            playabilityStatus={"status": "CONTENT_CHECK_REQUIRED"},
            formats=[dict(format_id="1", width=1280, height=720, vcodec="avc1", acodec="aac")])
        with self.assertRaises(AppError) as caught:
            media_probe.metadata(engine, URL, lambda: None, linked=True)
        for error in (caught.exception, media_probe.sanitized(Exception("inappropriate for some users"))):
            self.assertEqual(error.code, "AUTH_REQUIRED")
            self.assertIn("content notice", error.action)
            self.assertNotIn("age-verification", error.action)

    def test_allowed(self):
        engine = Mock()
        engine.extract_info.return_value = dict(
            id="abcdefghijk", age_limit=18, formats=[
                dict(format_id="1", width=3840, height=2160, vcodec="avc1", acodec="mp4a.40.2", ext="mp4")])
        with patch.object(media_probe, "engine", return_value=contextlib.nullcontext(engine)):
            data = media_probe.probe(dict(url=URL), object(), "offline")
        self.assertEqual(data["access_mode"], "linked")
        self.assertTrue(data["tracks"])

    def test_channels(self):
        engine = Mock()
        engine.extract_info.return_value = dict(
            id="abcdefghijk", age_limit=18, formats=[], playabilityStatus=dict(status="LOGIN_REQUIRED"))

        def worker(app, payload):
            return media_probe.probe(payload["options"], None, payload["scope"])

        with tempfile.TemporaryDirectory() as tmp, patch.object(application, "default_home", return_value=Path(tmp)), \
                patch.object(jobs, "_probe", worker), patch.object(media_probe, "engine",
                return_value=contextlib.nullcontext(engine)), contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.run(["probe", "--url", URL, "--json"])
            response = json.loads(output.getvalue())
            self.assertEqual(code, AppError("AUTH_REQUIRED").exit_code, response)
            server = mcp_server.Server(dict(channel="mcp"), io.BytesIO())
            server.ready = True
            reply = server.handle("tools/call", dict(name="ytd_probe", arguments=dict(url=URL)))
            self.assertTrue(reply["isError"])
            for body in (response, reply["structuredContent"]):
                self.assertEqual(body["error"]["code"], "AUTH_REQUIRED")
                self.assertIn("approved personal profile", body["error"]["action"])

    def test_gui_failed_item(self):
        from yt_downloader.automation_ui import Automation
        gui = Mock(results=[], own_job=False, checking_download=False)
        gui.use_account.get.return_value = True
        gui.access_hint.side_effect = lambda: Automation.access_hint(gui)
        error = media_probe.sanitized(Exception("verify your age sensitive-marker"))
        Automation.observe(gui, dict(status="failed", items=[
            dict(index=0, status="failed", error=error.as_dict())]))
        log = gui._log.call_args_list[0].args[0]
        self.assertIn(error.message, log)
        self.assertIn(error.action, log)
        self.assertNotIn("sensitive-marker", log)
        self.assertEqual(gui._download_finished.call_args.args[1:], ("Age check required", Automation.access_hint(gui)))

    @unittest.skipUnless(os.name == "nt", "Windows profile storage")
    def test_approved_download_plan(self):
        from yt_downloader import media_pipeline

        def run_worker(app, jid, token):
            jobs._run_job(app, jid, token, app.store.claim(jid, token))

        engine = Mock()
        engine.extract_info.return_value = dict(
            id="abcdefghijk", age_limit=18, formats=[
                dict(format_id="1", width=3840, height=2160, vcodec="avc1", acodec="mp4a.40.2", ext="mp4")])
        with tempfile.TemporaryDirectory() as tmp, patch.object(application, "default_home", return_value=Path(tmp)), \
                patch.object(jobs, "launch", run_worker), patch.object(media_pipeline, "engine",
                return_value=contextlib.nullcontext(engine)) as open_engine, patch.object(media_pipeline, "preflight"), \
                patch("yt_downloader.account_check.check_session") as verified:
            gui = application.Application(dict(channel="gui"))
            rev = gui.profiles.execute("profiles", {})["revision"]
            gui.profiles.execute("create_profile", dict(name="studio", revision=rev))
            args = dict(profile="studio")
            revision = gui.execute("account_status", args)["data"]["account_revision"]
            req = gui.execute("account_connect", dict(args, account_revision=revision, idempotency_key="age-test"))
            path = Path(tmp) / "fixture.txt"
            path.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n")
            gui.accounts.approve("studio", req["data"]["request_id"], path, cli=True, mcp=True)
            verified.assert_called_once()
            output = Path(tmp) / "media"
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                cli.run(["download", "--profile", "studio", "--url", URL, "--dry-run",
                         "--output", str(output), "--json"])
            response = json.loads(stdout.getvalue())
            self.assertEqual(response["summary"]["planned"], 1, response)
            server = mcp_server.Server(dict(channel="mcp", roots=[str(output)], toolset="standard",
                                            account_profiles={"studio": gui.execution(args)["instance"]}), io.BytesIO())
            server.ready = True
            reply = server.handle("tools/call", dict(name="ytd_download", arguments=dict(
                args, url=URL, output=str(output), dry_run=True)))
            self.assertEqual(reply["structuredContent"]["summary"]["planned"], 1, reply)
            self.assertEqual(open_engine.call_count, 2)
            for call in open_engine.call_args_list:
                self.assertIsNotNone(call.args[1])

    @unittest.skipUnless(os.name == "nt", "Windows profile storage and bundled media tools")
    def test_strict_cli_and_mcp_publish_only_authorized_audio_video(self):
        import shutil
        import subprocess
        import yt_dlp
        from yt_downloader import app_paths, media_export

        ffmpeg = app_paths.get_tool_path("ffmpeg")
        if not ffmpeg.is_file() or not app_paths.get_tool_path("ffprobe").is_file():
            self.skipTest("Requires the verified FFmpeg and FFprobe tools")
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = home / "synthetic.mp4"
        subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-n",
                        "-f", "lavfi", "-i", "color=c=blue:size=1280x720:rate=10:duration=1",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1",
                        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(source)],
                       check=True, timeout=30)

        def dispatch(app, jid, token):
            jobs._run_job(app, jid, token, app.store.claim(jid, token))

        def transfer(path, info, **kwargs):
            self.assertEqual(info["format_id"], "simulated")
            shutil.copyfile(source, path)
            return True, None

        # Keep the actual engine, worker, account guards, export and verification.
        # Substitute only the remote provider and the source bytes.
        self.enterContext(patch.object(application, "default_home", return_value=home))
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", home / "missing"))
        self.enterContext(patch.object(app_paths, "get_yt_dlp", return_value=yt_dlp))
        self.enterContext(patch.object(jobs, "launch", dispatch))
        network = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        extract = self.enterContext(patch.object(yt_dlp.YoutubeDL, "extract_info"))
        download = self.enterContext(patch.object(yt_dlp.YoutubeDL, "dl", side_effect=transfer))
        gui = application.Application(dict(channel="gui"))
        rev = gui.profiles.execute("profiles", {})["revision"]
        gui.profiles.execute("create_profile", dict(name="studio", revision=rev))
        args = dict(profile="studio")
        instance = gui.execution(args)["instance"]
        root = home / "media"
        server = mcp_server.Server(dict(channel="mcp", roots=[str(root)], toolset="standard",
                                       account_profiles={"studio": instance}), io.BytesIO())
        server.ready = True

        def submit(channel, folder, *, guest=False, dry_run=False):
            flags = ["--guest"] if guest else ["--profile", "studio", "--require-account"]
            options = dict(guest=True) if guest else dict(args, require_account=True)
            if dry_run:
                flags.append("--dry-run")
                options["dry_run"] = True
            if channel == "cli":
                with contextlib.redirect_stdout(io.StringIO()) as stdout:
                    cli.run(["download", *flags, "--url", URL,
                             "--quality", "720p", "--no-subtitles", "--output", str(folder), "--json"])
                return json.loads(stdout.getvalue())
            reply = server.handle("tools/call", dict(name="ytd_download", arguments=dict(
                options, url=URL, quality="720p", subtitles=[], output=str(folder))))
            return reply["structuredContent"]

        identity = {"id": "UC" + "a" * 22, "title": "Synthetic"}
        gui.accounts.set_channel("studio", None, identity)
        self.assertEqual(gui.accounts.details("studio")["google_channel"], identity)
        self.assertFalse(gui.accounts.details("studio")["can_use"])
        for channel in ("cli", "mcp"):
            result = submit(channel, root / channel)
            self.assertNotIn(identity["id"], json.dumps(result))
            self.assertEqual(result["error"]["code"], "AUTH_REQUIRED", result)
        extract.assert_not_called()
        download.assert_not_called()

        revision = gui.accounts.details("studio")["account_revision"]
        request = gui.execute("account_connect", dict(args, account_revision=revision, idempotency_key="age-test"))
        fixture = home / "synthetic.txt"
        fixture.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n"
                           ".youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n", encoding="ascii")
        gui.accounts.approve("studio", request["data"]["request_id"], fixture, cli=True, mcp=True)

        extract.return_value = dict(id="abcdefghijk", age_limit=18, formats=[],
                                    playabilityStatus={"status": "LOGIN_REQUIRED"})
        for channel in ("cli", "mcp"):
            result = submit(channel, root / channel)
            self.assertEqual(result["access_mode"], "linked", result)
            self.assertEqual(result["items"][0]["error"]["code"], "AUTH_REQUIRED", result)
            self.assertIn("verify your age", result["items"][0]["error"]["action"])
        self.assertFalse(any(path.is_file() for path in root.rglob("*")))
        download.assert_not_called()

        for fields in (dict(availability="private"), dict(availability="private", age_limit=18)):
            extract.return_value = dict(id="abcdefghijk", formats=[], **fields)
            for channel in ("cli", "mcp"):
                with self.subTest(channel=channel, metadata=fields):
                    result = submit(channel, root / channel)
                    self.assertEqual(result["access_mode"], "linked", result)
                    error = result["items"][0]["error"]
                    self.assertEqual(error["code"], "AUTH_REQUIRED", result)
                    self.assertIn("private", error["message"].casefold())
                    self.assertNotIn("verify your age", error["action"].casefold())
                    download.assert_not_called()
                    self.assertFalse(any(path.is_file() for path in root.rglob("*")))

        extract.return_value = dict(id="abcdefghijk", title="Simulated video", age_limit=18,
                                    availability="private", formats=[
            dict(format_id="simulated", width=1280, height=720, fps=10, vcodec="avc1", acodec="mp4a.40.2",
                 ext="mp4", protocol="https", url="https://example.invalid/media", filesize=source.stat().st_size)])
        for availability in ("private", "needs_auth"):
            extract.return_value["availability"] = availability
            for channel in ("cli", "mcp"):
                with self.subTest(channel=channel, availability=availability):
                    folder = root / channel
                    guest = submit(channel, folder, guest=True, dry_run=True)
                    self.assertEqual(guest["access_mode"], "guest", guest)
                    item, = guest["items"]
                    self.assertEqual(item["error"]["code"], "AUTH_REQUIRED", guest)
                    self.assertNotIn("plan", item)
                    linked = submit(channel, folder, dry_run=True)
                    self.assertEqual(linked["access_mode"], "linked", linked)
                    self.assertEqual(linked["items"][0]["status"], "planned", linked)
                    download.assert_not_called()
                    self.assertFalse(any(path.is_file() for path in root.rglob("*")))

        def verify_download(item, folder):
            self.assertEqual(item["status"], "completed", item)
            path = Path(item["file_path"])
            self.assertTrue(path.resolve().is_relative_to(folder))
            self.assertEqual(item["size_bytes"], path.stat().st_size)
            self.assertEqual(item["resolution"], "1280x720")
            streams = media_export.inspect(path, lambda: None)
            self.assertCountEqual([s["codec_type"] for s in streams], ["video", "audio"])
            self.assertTrue(all(int(s["nb_read_packets"]) > 0 for s in streams))

        # A permitted viewer session may receive media for a channel other than
        # the user's. Studio and Google's channel ownership check have no role.
        owner = self.enterContext(patch("yt_downloader.account_service.AccountService.check_upload",
                                        side_effect=AssertionError("viewer called Studio")))
        for availability, uploader in (("private", identity["id"]), ("public", "UC" + "b" * 22)):
            extract.return_value.update(availability=availability, channel_id=uploader,
                                        playabilityStatus={"status": "OK"})
            for channel in ("cli", "mcp"):
                folder = root / availability / channel
                result = submit(channel, folder)
                self.assertEqual(result["access_mode"], "linked", result)
                item, = result["items"]
                verify_download(item, folder)
        self.assertEqual(download.call_count, 4)
        self.assertNotEqual(extract.return_value["channel_id"], identity["id"])
        self._viewer_window(home, root / "gui", extract, download, verify_download)
        # A previous successful download must not overrule a later refusal.
        extract.return_value["playabilityStatus"] = {"status": "AGE_CHECK_REQUIRED"}
        for channel in ("cli", "mcp"):
            result = submit(channel, root / "public" / channel)
            self.assertEqual(result["items"][0]["error"]["code"], "AUTH_REQUIRED")
            self.assertIn("verify your age", result["items"][0]["error"]["action"])
        self.assertEqual(download.call_count, 6)
        owner.assert_not_called()
        network.assert_not_called()

    def _viewer_window(self, home, folder, extract, download, verify_download):
        import gc
        import time
        from yt_downloader.ui import App

        allowed = dict(extract.return_value)
        denied = dict(allowed, playabilityStatus={"status": "AGE_CHECK_REQUIRED"})

        def wait():
            end = time.monotonic() + 15
            while ui.downloading and time.monotonic() < end:
                ui.update()
                time.sleep(.015)
            ui.update()
            self.assertFalse(ui.downloading)

        self.addCleanup(gc.collect)
        ui = App(config_path=home / "missing", hidden=True)
        try:
            ui.withdraw()
            self.assertTrue(ui.load_profile("studio"))
            self.assertTrue(ui.use_account.get())
            ui.account_button.invoke()
            self.assertFalse(ui.use_account.get())
            ui.var_out.set(str(folder))
            ui.var_open_folder.set(False)
            ui.var_subs.set(False)
            ui.txt_urls.insert("1.0", URL)
            ui.update()
            extract.return_value = denied
            ui.btn_start.invoke()
            wait()
            self.assertEqual(download.call_count, 4)
            self.assertTrue(ui.btn_viewer.winfo_manager(), ui.var_status_detail.get())
            self.assertFalse(ui.btn_save_own.winfo_manager())
            self.assertFalse(ui.use_account.get())
            extract.return_value = allowed
            ui.btn_viewer.invoke()
            wait()
            self.assertTrue(ui.use_account.get())
            self.assertTrue(ui.job_scope["require_account"])
            self.assertEqual(ui.job_scope["account_revision"], ui.account_revision)
            self.assertEqual(download.call_count, 5)
            self.assertFalse(ui.btn_viewer.winfo_manager())
            item, = ui.results
            verify_download(item, folder)

            # Opening the real verification destination is not proof of access.
            # A refusal must survive the retry. Only a new OK may publish media.
            retry_folder = folder / "verification"
            ui.var_out.set(str(retry_folder))
            extract.return_value = denied
            ui.btn_start.invoke()
            wait()
            with patch("yt_downloader.browser_ui.launch",
                       side_effect=lambda owner, target, browser, done: done(True)) as launch:
                for response in (denied, allowed):
                    self.assertTrue(ui.btn_verify_age.winfo_manager())
                    ui.btn_verify_age.invoke()
                    self.assertEqual(launch.call_args.args[1:3], ("age", "Chrome"))
                    self.assertEqual(download.call_count, 5)
                    self.assertEqual(ui.btn_start.cget("text"), "Retry with account")
                    extract.return_value = response
                    ui.btn_start.invoke()
                    wait()
                    self.assertTrue(ui.job_scope["require_account"])
                    self.assertNotIn("guest", ui.job_scope)
                    if response is denied:
                        self.assertEqual(ui.results[0]["error"]["code"], "AUTH_REQUIRED")
                        self.assertFalse(any(retry_folder.rglob("*.mp4")))
            item, = ui.results
            verify_download(item, retry_folder)
        finally:
            ui.destroy()
