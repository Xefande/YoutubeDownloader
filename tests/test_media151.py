
'''Offline application-service tests with disposable colour, silence and timed text.'''
import contextlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from jsonschema import Draft202012Validator

from yt_downloader import app_paths, media_export, media_pipeline, media_probe, media_select
from yt_downloader.contracts import AppError, aggregate, resource, result, snapshot, source, validate_request

URL = "https://youtu.be/YE7VzlLtp-4"
SCOPE = "offline-guest"
BUNDLED = Path(__file__).resolve().parents[1] / "buildcore" / "app"


def check():
    pass


def video(key="main", height=720, **kwargs):
    return dict(dict(format_id=key, width=1280, height=height, vcodec="avc1.4d001f",
                     acodec="none", ext="mp4", fps=30, dynamic_range="SDR"), **kwargs)


def audio(key, lang, role, **kwargs):
    return dict(format_id=key, vcodec="none", acodec="mp4a.40.2", ext="m4a",
                language=lang, audio_role=role, **kwargs)


def info():
    return dict(id="YE7VzlLtp-4", title="Árvíz 東京", upload_date="20261001", formats=[
        video(), audio("one", "hu", "original", audio_is_default=True), audio("two", "en", "dubbed"),
        audio("three", "hu", "commentary")], subtitles={"hu": [dict(ext="vtt")]},
        automatic_captions={"hu": [dict(ext="vtt")], "de": [dict(ext="vtt", url="https://example.test/?tlang=de")]})


class Selection(unittest.TestCase):
    def test_quality(self):
        tracks = media_select.catalog(info(), SCOPE)
        opts = dict(quality="2160p", mode="video_only")
        auto = media_select.make_plan(tracks, opts)
        self.assertEqual(auto.tried, ["2160p", "1440p", "1080p", "720p"])
        self.assertEqual(auto.selected, "720p")
        with self.assertRaises(AppError):
            media_select.make_plan(tracks, dict(opts, fallback="exact"))
        self.assertEqual(media_select.make_plan(tracks, dict(opts, quality="1080p")).selected, "720p")
        plan = media_select.make_plan(tracks, dict(opts, fallback="lower"))
        self.assertEqual(plan.tried, ["2160p", "1440p", "1080p", "720p"])
        self.assertEqual(plan.selected, "720p")
        formats = [video("top", 2160, width=3840, acodec="aac", dynamic_range="HDR10"),
                   video("mid", 1440, width=2560)]
        pool = media_select.catalog(dict(id="a", formats=formats), SCOPE)
        self.assertEqual(media_select.make_plan(pool, opts).selected, "2160p")
        self.assertEqual(media_select.make_plan(pool, dict(opts, dynamic_range="sdr")).selected, "1440p")
        with self.assertRaises(AppError):
            media_select.make_plan(pool, dict(opts, bitrate_kbps=4000))
        self.assertEqual(media_select.quality(video(width=1080, height=1920)), "1080p")

    def test_audio_language_and_scope(self):
        data = info()
        data["formats"] += [audio("pt", "pt-BR", "dubbed"), audio("hu-variant", "hu", "original")]
        data["formats"][1]["audio_track_id"] = data["formats"][-1]["audio_track_id"] = "dedupe"
        tracks = media_select.catalog(data, SCOPE)
        self.assertEqual(len([t for t in tracks if t.kind == "audio"]), 4)
        self.assertEqual(len([t for t in tracks if t.kind == "subtitle"]), 2)
        ref = next(t.ref for t in tracks if t.role == "commentary")
        with self.assertRaises(AppError):
            media_select.make_plan(media_select.catalog(data, "other"), dict(audio_track_ids=[ref]))
        with self.assertRaises(AppError):
            media_select.make_plan(tracks, dict(audio_lang="pt-PT", strict_language=True))
        plan = media_select.make_plan(tracks, dict(audio_lang="pt-PT"))
        self.assertEqual(plan.outputs[0].tracks[1].lang, "pt-BR")
        self.assertTrue(plan.warnings)
        self.assertEqual(media_select.make_plan(tracks, dict(audio_track_ids=[ref])).outputs[0].tracks[1].role,
                         "commentary")

    def test_default_mp4_selects_compatible_audio_independent_of_scope(self):
        def candidate(key, codec, rate, count=2, note="medium"):
            return dict(format_id=key, vcodec="none", acodec=codec, language="en",
                        audio_channels=count, abr=rate, format_note=note, language_preference=-1)
        data = dict(id="YE7VzlLtp-4", extractor_key="Youtube", formats=[
            video(), candidate("251", "opus", 130), candidate("140", "mp4a.40.2", 129),
            candidate("139", "mp4a.40.5", 48), candidate("258", "mp4a.40.2", 387, 6),
            candidate("380", "ac-3", 384, 6), candidate("140-drc", "mp4a.40.2", 130, note="medium, DRC")])
        for scope in ("default", "studio", "other", "guest"):
            tracks = media_select.catalog(data, scope)
            self.assertEqual(len([t for t in tracks if t.kind == "audio"]), 3)
            plan = media_select.make_plan(tracks, dict(quality="best", container="mp4"))
            self.assertEqual(plan.outputs[0].tracks[1].fmt["format_id"], "140")

    def test_native_variants_dont_hide_another_commentary(self):
        data = info()
        data["extractor_key"] = "Youtube"
        data["formats"] = [
            dict(audio("a64", "hu", "original"), language_preference=10, abr=64),
            dict(audio("a192", "hu", "original"), language_preference=10, abr=192),
            audio("c1", "hu", "commentary"), audio("c2", "hu", "commentary"),
            audio("a3", "en-desc", "unknown")]
        pool = [t for t in media_select.catalog(data, SCOPE) if t.kind == "audio"]
        self.assertEqual(len(pool), 4)
        original = next(t for t in pool if t.role == "original")
        self.assertEqual(original.fmt["format_id"], "a192")
        self.assertEqual(len([t for t in pool if t.role == "commentary"]), 2)
        self.assertEqual(next(t for t in pool if t.role == "descriptive").lang, "en")
        forged = original.ref.split("_")
        forged[1] = str(int(forged[1]) - 10)
        with self.assertRaises(AppError):
            media_select.exact(pool, ["_".join(forged)])

    def test_network_errors_do_not_leak(self):
        for message, code in (("HTTP Error 429", "NETWORK"), ("Login required", "AUTH_REQUIRED")):
            exc = media_probe.sanitized(Exception(message + " credential=marker"))
            self.assertEqual(exc.code, code)
            self.assertNotIn("marker", str(exc))


class Crash(BaseException):
    """Simulate interruption outside the normal recovery handler."""


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.work = Path(cls.tmp.name).resolve()
        cls.tools = app_paths.get_tool_path("ffmpeg").parent if app_paths.get_tool_path("ffmpeg").exists() else BUNDLED
        if not (cls.tools / "ffmpeg.exe").exists():
            raise unittest.SkipTest("Requires the bundled Windows FFmpeg and FFprobe")
        patcher = patch.object(app_paths, "APP_DIR", cls.tools)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cmd = [str(app_paths.get_tool_path("ffmpeg")), "-nostdin", "-v", "error", "-n"]
        subprocess.run([*cmd, "-f", "lavfi", "-i", "color=size=1280x720:rate=10:duration=1",
                        "-c:v", "libx264", "-preset", "ultrafast", str(cls.work / "main.mp4")], check=True)
        for tag, channels, duration in (("one", "stereo", 1), ("two", "mono", 1), ("three", "mono", .5)):
            subprocess.run([*cmd, "-f", "lavfi", "-i", f"anullsrc=r=48000:cl={channels}:d={duration}",
                            "-c:a", "aac", str(cls.work / (tag + ".m4a"))], check=True)
        (cls.work / "manual.vtt").write_text("WEBVTT\n\n00:00:00.010 --> 00:00:00.820\nÁrvíztűrő\n", "utf8")
        (cls.work / "automatic.vtt").write_text("WEBVTT\n\n00:00:00.150 --> 00:00:00.780\nMásodik\n", "utf8")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.work)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.calls = []
        self.bad = set()
        self.data = info()
        for name, value in (("engine", lambda *args: contextlib.nullcontext(None)),
                            ("metadata", lambda *args: self.data), ("fetch", self.fetch)):
            patcher = patch.object(media_pipeline, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fetch(self, ydl, data, track, work, sources, callback):
        name = track.role if track.kind == "subtitle" else track.fmt["format_id"]
        if name not in sources:
            self.calls.append(name)
            if name in self.bad:
                raise AppError("NETWORK", retryable=True)
            sources[name] = self.work / (name + "." + track.fmt["ext"])
        return sources[name]

    def run_item(self, **args):
        opts = dict(output=str(self.root), _cache_dir=str(self.root / ".cache"), **args)
        item = media_pipeline.download_one(URL, 0, opts, None, SCOPE, check, lambda d: None)
        error = AppError("PARTIAL") if item["status"] == "partial" else None
        payload = snapshot("download", "job_0123456789abcdef", "partial" if error else "completed",
                           error=error, items=[item], total=1, dry_run=args.get("dry_run", False))
        errors = list(Draft202012Validator(resource("download-result.schema.json")).iter_errors(payload))
        self.assertFalse(errors, [(str(e.path), e.message[:160]) for e in errors[:6]])
        return item

    def test_dry(self):
        with patch.object(media_probe, "engine", return_value=contextlib.nullcontext(None)), \
                patch.object(media_probe, "metadata", return_value=self.data):
            p = media_pipeline.probe(dict(url=URL), None, SCOPE)
        Draft202012Validator(resource("data-result.schema.json")).validate(result("probe", p))
        item = self.run_item(mode="video_only", dry_run=True)
        self.assertEqual(item["status"], "planned")
        self.assertFalse(self.calls)
        self.assertFalse(list(self.root.iterdir()))

    def test_silent_repair_and_collision(self):
        item = self.run_item(mode="video_only")
        self.assertFalse(item["has_audio"])
        self.assertEqual(item["resolution"], "1280x720")
        path = Path(item["file_path"])
        self.assertEqual(self.run_item(mode="video_only")["status"], "reused")
        self.assertEqual(self.calls, ["main"])
        path.write_bytes(b"foreign")
        new = self.run_item(mode="video_only")
        self.assertNotEqual(item["file_path"], new["file_path"])
        self.assertEqual(path.read_bytes(), b"foreign")
        with self.assertRaises(AppError):
            self.run_item(mode="video_only", on_exists="fail")

    def test_worker_can_publish_while_holding_the_linked_profile_lock(self):
        from yt_downloader import jobs
        from yt_downloader.application import Application

        def dispatch(app, jid, token):
            jobs._run_job(app, jid, token, app.store.claim(jid, token))

        with patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.root / "missing"), \
                patch.object(jobs, "launch", dispatch):
            home = self.root / "home"
            cli = Application(dict(channel="cli", home=home))
            gui = Application(dict(channel="gui", home=home))
            rev = cli.profiles.execute("profiles", {})["revision"]
            cli.profiles.execute("create_profile", dict(name="studio", revision=rev))
            revision = gui.accounts.details("studio")["account_revision"]
            req = cli.accounts.execute("account_connect", dict(profile="studio", account_revision=revision,
                                       idempotency_key="fixture"), cli.context)
            session = self.root / "synthetic.txt"
            session.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tTEST\tsynthetic\n",
                               encoding="ascii")
            gui.accounts.approve("studio", req["request_id"], session, cli=True, mcp=True)
            session.unlink()
            instance = gui.execution(dict(profile="studio"))["instance"]
            mcp = Application(dict(channel="mcp", home=home, client_id="tester", roots=[str(self.root)],
                                   account_profiles={"studio": instance}, toolset="standard"))
            # Only the source and its response are synthetic. Exercise real FFmpeg, FFprobe
            # and publication for each channel with an allowed age-restricted response.
            ydl = MagicMock()
            ydl.extract_info.return_value = dict(self.data, age_limit=18)
            with patch.object(media_pipeline, "engine", return_value=contextlib.nullcontext(ydl)), \
                    patch.object(media_pipeline, "metadata", media_probe.metadata):
                for channel in (cli, gui, mcp):
                    dest = self.root / channel.context["channel"]
                    reply = channel.execute("download", dict(url=URL, output=str(dest), profile="studio",
                                            require_account=True, mode="video_only", quality="720p", wait_seconds=0))
                    self.assertEqual(reply["exit_code"], 0, reply.get("error"))
                    self.assertEqual(reply["access_mode"], "linked")
                    self.assertTrue(Path(reply["items"][0]["file_path"]).is_file())
                    self.assertEqual(reply["items"][0]["resolution"], "1280x720")
            self.assertEqual(self.calls, ["main"] * 3)

    def test_tracks(self):
        request = dict(all_audio=True, subtitles=["hu"], subtitle_source="both", subtitle_layout="both")
        item = self.run_item(**request)
        self.assertEqual([s["type"] for s in item["artifacts"][0]["streams"]],
                         ["video", "audio", "audio", "audio", "subtitle", "subtitle"])
        self.assertEqual(len(item["subtitles"]), 4)
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(item["audio_language"], "hu")
        separate = self.run_item(all_audio=True, audio_layout="separate")
        self.assertEqual(len(separate["artifacts"]), 4)
        self.assertFalse(separate["has_audio"])
        self.assertTrue(all(len(a["streams"]) == 1 for a in separate["artifacts"]))

    def test_repair(self):
        self.bad.add("automatic")
        opts = dict(subtitles=["hu"], subtitle_source="both", subtitle_format="srt")
        item = self.run_item(**opts)
        self.assertEqual(item["status"], "partial")
        self.bad.clear()
        self.calls.clear()
        fixed = self.run_item(**opts)
        self.assertEqual(fixed["status"], "completed")
        self.assertEqual(self.calls, ["automatic"])
        self.assertEqual(fixed["file_path"], item["file_path"])
        self.assertIn("Árvíztűrő", Path(fixed["subtitles"][0]["file_path"]).read_text("utf8"))

    def test_subtitle_only(self):
        for ext in ("srt", "vtt", "ass", "original"):
            item = self.run_item(mode="subtitles", subtitles=["hu"], subtitle_format=ext)
            self.assertFalse(item["has_video"])
            self.assertFalse(item["has_audio"])
        self.assertEqual(set(self.calls), {"manual"})

    def test_audio(self):
        for fmt in ("mp3", "m4a", "aac", "flac", "wav", "opus", "audio_original"):
            with self.subTest(fmt=fmt):
                args = {} if fmt == "audio_original" else dict(sample_rate_hz=48000, channels=1)
                item = self.run_item(mode=fmt, audio_kind="commentary", **args)
                self.assertFalse(item["has_video"])
                self.assertEqual(item["artifacts"][0]["streams"][0]["role"], "commentary")
        with self.assertRaises(AppError):
            self.run_item(mode="opus", sample_rate_hz=96000)


    def test_partial_embedded(self):
        opts = dict(subtitles=["hu"], subtitle_source="both", subtitle_layout="embed")
        self.bad.add("automatic")
        reduced = self.run_item(**opts)
        self.assertEqual(reduced["status"], "partial")
        self.assertEqual(len(reduced["subtitles"]), 1)
        self.assertEqual(len(reduced["artifacts"][0]["streams"]), 3)
        former = Path(reduced["file_path"])
        before = media_export.fingerprint(former)
        self.bad.clear()
        self.calls.clear()
        complete = self.run_item(**opts)
        self.assertEqual(self.calls, ["automatic"])
        self.assertEqual(len(complete["subtitles"]), 2)
        self.assertNotEqual(complete["file_path"], reduced["file_path"])
        self.assertEqual(media_export.fingerprint(former), before)

    def test_content_check(self):
        item = self.run_item(mode="video_only")
        path = Path(item["file_path"])
        cache = self.root / ".cache"
        self.assertTrue(media_pipeline.verify_artifacts(item, cache))
        path.write_bytes(b"x" * path.stat().st_size)
        self.assertFalse(media_pipeline.verify_artifacts(item, cache))

    def test_journal_recovery(self):
        original = media_export.record

        def interrupt(path, data):
            if "temp" not in data:
                raise OSError("full")
            original(path, data)

        with patch.object(media_export, "record", interrupt):
            partial = self.run_item(mode="video_only")
        self.assertEqual(partial["status"], "partial")
        recovered = self.run_item(mode="video_only")
        self.assertEqual(recovered["file_path"], partial["file_path"])
        self.assertEqual(recovered["status"], "reused")
        self.assertEqual(self.calls, ["main"])

    def test_no_replace_race(self):
        original = media_export.record

        def collide(path, data):
            original(path, data)
            if "temp" in data and not hasattr(self, "foreign"):
                self.foreign = Path(data["artifact"]["file_path"])
                self.foreign.write_bytes(b"untouchable")

        with patch.object(media_export, "record", collide):
            item = self.run_item(mode="video_only")
        self.assertNotEqual(item["file_path"], str(self.foreign))
        self.assertEqual(self.foreign.read_bytes(), b"untouchable")

    def test_revocation(self):
        @contextlib.contextmanager
        def denied():
            raise AppError("POLICY_DENIED")
            yield

        with self.assertRaises(AppError) as err:
            self.run_item(mode="video_only", _guard=denied)
        self.assertEqual(err.exception.code, "POLICY_DENIED")
        self.assertFalse(list(self.root.rglob("*.mp4")))

    def test_offset(self):
        src = self.work / "one.m4a"
        shifted = self.root / "offset.m4a"
        subprocess.run([str(app_paths.get_tool_path("ffmpeg")), "-nostdin", "-v", "error", "-n",
                        "-itsoffset", "0.32", "-i", str(src), "-c", "copy", str(shifted)], check=True)
        self.data["formats"][1]["ext"] = "m4a"
        with patch.object(media_pipeline, "fetch",
                          lambda *args: shifted if args[2].kind == "audio" else self.fetch(*args)):
            item = self.run_item(container="mkv")
        picture, sound = media_export.inspect(Path(item["file_path"]), check)
        self.assertAlmostEqual(float(sound["start_time"]) - float(picture["start_time"]), .32, delta=.1)

    def test_T18_abort_before_encode(self):
        with patch.object(media_pipeline, 'export', side_effect=Crash), self.assertRaises(Crash):
            self.run_item(mode='video_only')
        self.assertFalse(list(self.root.rglob('*.mp4')))
        self.assertEqual(self.run_item(mode='video_only')['status'], 'completed')

    def test_T18_abort_after_rename(self):
        record = media_export.record

        def fail(path, data):
            if 'temp' not in data:
                raise Crash
            record(path, data)
        with patch.object(media_export, 'record', fail), self.assertRaises(Crash):
            self.run_item(mode='video_only')
        found = list(self.root.rglob('*.mp4'))
        self.assertEqual(len(found), 1)
        self.calls.clear()
        verified = self.run_item(mode='video_only')
        self.assertEqual(verified['status'], 'reused')
        self.assertEqual(found, [Path(verified['file_path'])])
        self.assertFalse(self.calls)

    def test_T19_no_probe_and_corrupt_file(self):
        real = app_paths.get_tool_path

        def get(name):
            return self.root / 'absent' if name == 'ffprobe' else real(name)
        with patch.object(app_paths, 'get_tool_path', get), self.assertRaises(AppError) as err:
            self.run_item(mode='video_only')
        self.assertEqual(err.exception.code, 'TOOL_MISSING')
        self.assertFalse(self.calls)
        bad = self.root / 'corrupt.mp4'
        bad.write_bytes(b'broken')
        with self.assertRaises(AppError):
            media_export.inspect(bad, lambda: None)
        with self.assertRaises(AppError) as timed:
            media_export.run('ffmpeg', ['-version'], lambda: None, timeout=-1)
        self.assertEqual(timed.exception.code, 'TIMEOUT')

    def test_T11_realistic_429_retry(self):
        fetch = self.fetch

        def limited(*args):
            if args[2].role == 'automatic':
                raise media_probe.sanitized(Exception('HTTP Error 429: Too Many Requests'))
            return fetch(*args)
        opts = dict(subtitles=['hu'], subtitle_source='both', subtitle_format='srt')
        with patch.object(media_pipeline, 'fetch', limited):
            first = self.run_item(**opts)
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['missing_outputs'][0]['reason'], 'NETWORK')
        self.calls.clear()
        self.assertEqual(self.run_item(**opts)['status'], 'completed')
        self.assertEqual(self.calls, ['automatic'])

    def test_T12_expand_with_bound_and_duplicates(self):
        ydl = MagicMock()
        entries = [dict(id=v) for v in ['YE7VzlLtp-4', 'YE7VzlLtp-4', 'eRsGyueVLvQ']]
        ydl.extract_info.return_value = dict(_type='playlist', entries=entries)
        url = 'https://www.youtube.com/playlist?list=PL1234567890123456'
        args = dict(scope='playlist', playlist_limit=2)
        validate_request('download', dict(url=url, **args))
        with patch.object(media_probe, 'engine', return_value=contextlib.nullcontext(ydl)):
            urls = media_probe.expand_urls(url, args, None, 'guest')
        self.assertEqual(urls, [source(URL)[1]] * 2)

    def test_T37_disk_full_between_artifacts(self):
        publish = media_pipeline.publish
        artifact = []

        def full(*args):
            if artifact:
                raise OSError(28, 'No space')
            artifact.append(publish(*args))
            return artifact[0]
        with patch.object(media_pipeline, 'publish', full):
            row = self.run_item(subtitles=['hu'], subtitle_source='manual', subtitle_format='srt')
        self.assertTrue(Path(row['file_path']).exists())
        self.assertEqual(row['missing_outputs'][0]['reason'], 'OUTPUT_ERROR')
        self.assertEqual(aggregate([row])[1].exit_code, 3)
        self.assertEqual(AppError('OUTPUT_ERROR').exit_code, 10)
        self.assertEqual(media_export.safe('a/b'), media_export.safe('a:b'))

    def test_combined(self):
        merged = self.root / "combined.mp4"
        subprocess.run([str(app_paths.get_tool_path("ffmpeg")), "-nostdin", "-v", "error", "-n",
                        "-i", str(self.work / "main.mp4"), "-i", str(self.work / "one.m4a"),
                        "-i", str(self.work / "two.m4a"), "-map", "0:V", "-map", "1:a", "-map", "2:a",
                        "-c", "copy", str(merged)], check=True)
        self.data["formats"] = [video("combined", acodec="aac", audio_streams=[
            dict(language="hu", audio_role="original"), dict(language="hu", audio_role="commentary")])]
        with patch.object(media_pipeline, "fetch", return_value=merged):
            silent = self.run_item(mode="video_only")
            self.assertFalse(silent["has_audio"])
            self.assertEqual(len(silent["artifacts"][0]["streams"]), 1)
            original = self.run_item(mode="audio_original", audio_kind="commentary")
            audio, = media_export.inspect(Path(original["file_path"]), check)
            self.assertEqual(audio["channels"], 1)
            self.assertEqual(audio["codec_name"], "aac")


class EngineIsolation(unittest.TestCase):
    def test_approved_session(self):
        import io
        session = io.StringIO("# Netscape HTTP Cookie File\n"
                              ".youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n"
                              ".youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n")
        for selected in (session, None):
            with media_probe.engine({}, selected, check, lambda event: None) as ydl:
                self.assertEqual(len(ydl.cookiejar), 2 if selected is not None else 0)
                self.assertFalse(ydl.params["cachedir"])
                self.assertFalse(ydl.params["remote_components"])
                if selected:
                    with self.assertRaises(AppError):
                        ydl.urlopen("https://example.invalid/")
        self.assertEqual(session.tell(), 0)
