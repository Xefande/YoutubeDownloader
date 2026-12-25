
'''Offline publisher and crash scenarios. All activation tests use a private temporary installation.'''
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

from yt_downloader import app_paths as paths, maintenance as m, update_sources as publishers
from yt_downloader.contracts import AppError, resource, result, snapshot
from yt_downloader.tool_access import tool_access


def check():
    pass


def release(version="3.0.0"):
    return dict(version=version, files=[dict(url=publishers.DENO_WIN64_ZIP_URL, filename="deno.zip",
                                            sha256="d" * 64)])


def fake_download(family, artifact, root, callback):
    archive = root / artifact["filename"]
    with zipfile.ZipFile(archive, "x") as z:
        z.writestr("deno.exe", b"fixture never executed")
    return archive


def wheel(name, version):
    file = f"{name}-{version}-py3-none-any.whl"
    return dict(info=dict(name=name, version=version, requires_python=">=3.10"),
                urls=[dict(filename=file, packagetype="bdist_wheel", url="https://files.pythonhosted.org/packages/" + file,
                           digests=dict(sha256="7" * 64))])


class Publisher(unittest.TestCase):
    def test_exact_engine_pair(self):
        main = wheel("yt_dlp", "2026.11.23")
        main["info"]["requires_dist"] = ['yt-dlp-ejs==0.8.0; extra == "default"']
        js = wheel("yt_dlp_ejs", "0.8.0")
        with patch.object(publishers, "read_publisher", side_effect=[json.dumps(main), json.dumps(js)]):
            pair = publishers.engine_sources()
        self.assertEqual(pair["ejs"], "0.8.0")
        self.assertEqual(len(pair["files"]), 2)
        js["urls"][0]["url"] = js["urls"][0]["url"].replace("pythonhosted.org", "pythonhosted.org.example")
        with self.assertRaises(ValueError):
            publishers.wheel_for("yt-dlp-ejs", js)

    def test_dependency_mismatch(self):
        versions = dict(m.dependencies())
        msg = Message()
        msg["Name"] = "yt-dlp"
        msg["Version"] = versions["yt-dlp"]
        msg["Requires-Dist"] = "yt-dlp-ejs==" + versions["yt-dlp-ejs"]
        msg["Requires-Dist"] = 'idna>=3; extra == "default"'
        m.validate_wheel(msg, versions)
        for key in ("yt-dlp", "yt-dlp-ejs", "idna"):
            with self.assertRaises(ValueError):
                m.validate_wheel(msg, {**versions, key: "0.0.1"})
        msg["Requires-Python"] = ">=999"
        with self.assertRaises(ValueError):
            m.validate_wheel(msg, versions)

    def test_missing_native_member_and_traversal(self):
        with tempfile.TemporaryDirectory() as work:
            for n, names in enumerate((("ffmpeg.exe", "ffprobe.exe"), ("../deno.exe",),
                                       ("deno.exe", "sub/deno.exe"), ("deno.exe:stream",))):
                folder = Path(work) / str(n)
                folder.mkdir()
                archive = folder / "test.zip"
                with zipfile.ZipFile(archive, "w") as z:
                    for name in names:
                        z.writestr(name, b"fixture")
                with self.assertRaises(ValueError):
                    m.stage_native("ffmpeg" if not n else "deno", archive, folder)
            self.assertFalse((Path(work) / "deno.exe").exists())

    def test_digest_mismatch(self):
        class Reply(io.BytesIO):
            headers = {}
            def geturl(self):
                return publishers.DENO_WIN64_ZIP_URL

        with tempfile.TemporaryDirectory() as work, patch("urllib.request.urlopen", return_value=Reply(b"fixture")):
            with self.assertRaises(ValueError):
                m.download("deno", release()["files"][0], Path(work), check)


@unittest.skipUnless(sys.platform == "win32", "Windows updater")
class Activation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "settings"
        self.app = self.root / "application"
        self.app.mkdir()
        self.store = self.app / paths.TOOLS_DIR
        self.selection = dict(component="deno")
        self.patches = [patch.object(paths, "APP_DIR", self.app),
                        patch.object(m, "download", side_effect=fake_download),
                        patch.object(m, "published_component", return_value=release()),
                        patch.object(m, "smoke")]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def run_update(self, **args):
        rows = m.update({**self.selection, **args}, self.home, check)
        error = None if rows[0]["verified"] else AppError("UPDATE_FAILED")
        payload = snapshot("tools_update", "job_0123456789abcdef", "completed" if not error else "failed",
                           error=error, items=rows)
        Draft202012Validator(resource("update-result.schema.json")).validate(payload)
        return rows[0]

    def test_status_offline_invalid_native_and_preserved_override(self):
        foreign = self.app / "deno.exe"
        foreign.write_bytes(b"unknown")
        legacy = self.app / "_pydeps" / "yt_dlp"
        legacy.mkdir(parents=True)
        (legacy / "__init__.py").write_text("raise RuntimeError('invalid override')", "utf8")
        data = m.status({}, self.home)
        Draft202012Validator(resource("data-result.schema.json")).validate(result("tools_status", data))
        self.assertFalse(data["checked_remote"])
        m.published_component.assert_not_called()
        self.assertFalse(paths.get_tool_path("deno").exists())
        self.assertIsNone(paths.resolve_component(self.app, "engine")[0])
        self.assertTrue((legacy / "__init__.py").exists())
        self.assertEqual(foreign.read_bytes(), b"unknown")
        self.assertEqual(self.run_update()["status"], "updated")
        self.assertEqual(foreign.read_bytes(), b"unknown")
        self.assertNotEqual(paths.get_tool_path("deno"), foreign)

    def test_app_upgrade_prevents_stale_generations_from_shadowing_newer_bundled_tools(self):
        self.assertEqual(self.run_update()["status"], "updated")
        previous = paths.state_at(self.app)
        old_engine = self.store / uuid.uuid4().hex
        old_engine.mkdir()
        previous["engine"] = dict(generation=old_engine.name, version="2025.01.01",
                                  ejs="0.1.0", files={}, sources=["b" * 64])
        m.atomic(self.store / "active.json", previous)
        native = self.app / "deno.exe"
        native.write_bytes(b"bundled native, never executed")
        manifest = paths.published_tools()
        for component in manifest["artifacts"]:
            if component["tool"] == "Deno":
                component["version"] = "4.0.0"
        for file in manifest["binaries"]:
            if file["name"] == "deno.exe":
                file["sha256"] = paths.sha256(native)
        with patch.object(paths, "published_tools", return_value=manifest):
            self.assertEqual(paths.resolve_component(self.app, "deno"), (self.app, "4.0.0", "bundled"))
            engine, origin = m.active("engine")
            self.assertEqual(origin, "bundled")
            self.assertIn("EJS " + m.dependencies()["yt-dlp-ejs"], engine)
            self.assertEqual(paths.state_at(self.app), previous)
            self.assertTrue(old_engine.exists())
            native.write_bytes(b"unexpected change")
            with self.assertRaises(ValueError):
                paths.resolve_component(self.app, "deno")
        # A newer verified update still takes precedence.
        self.assertEqual(paths.resolve_component(self.app, "deno")[1:], ("3.0.0", "verified"))

    def test_bound_plan(self):
        args = dict(check=True, **self.selection)
        plan = m.status(args, self.home)
        Draft202012Validator(resource("data-result.schema.json")).validate(result("tools_status", plan))
        self.assertFalse(self.store.exists())
        token = plan["plan_id"]
        with self.assertRaises(AppError) as err:
            m.update(dict(component="engine", plan_id=token), self.home, check)
        self.assertEqual(err.exception.code, "CONFLICT")
        with patch.object(m.time, "time", return_value=time.time() + m.TTL + 1):
            with self.assertRaises(AppError):
                self.run_update(plan_id=token)
        with patch.object(m, "published_component", return_value=release("4.0.0")):
            with self.assertRaises(AppError):
                self.run_update(plan_id=token)
        self.assertEqual(self.run_update(plan_id=token)["status"], "updated")
        with self.assertRaises(AppError):
            self.run_update(plan_id=token)
        self.assertEqual(self.run_update()["status"], "unchanged")
        self.assertEqual(m.download.call_count, 1)

    def test_exclusive(self):
        for exclusive in (False, True):
            with tool_access(self.app, exclusive=exclusive):
                with self.assertRaises(AppError) as err:
                    self.run_update()
            self.assertEqual(err.exception.code, "TOOLS_BUSY")
        m.published_component.assert_not_called()

    def test_post_switch_rollback(self):
        self.run_update()
        before = paths.state_at(self.app)
        m.published_component.return_value = release("4.0.0")
        def verify(name, folder, version, ejs):
            if version == "4.0.0" and paths.state_at(self.app) != before:
                raise RuntimeError("Bad post-switch check")
        m.smoke.side_effect = verify
        result_row = self.run_update()
        self.assertEqual(result_row["status"], "rolled_back")
        self.assertEqual(paths.state_at(self.app), before)
        self.assertEqual(paths.resolve_component(self.app, "deno")[1], "3.0.0")

    def test_crash_recovery_and_mutation(self):
        self.run_update()
        before = paths.state_at(self.app)
        after = {**before, "deno": dict(before["deno"], version="4.0.0")}
        m.atomic(self.store / "pending.json", dict(family="deno", before=before, after=after))
        m.atomic(self.store / "active.json", after)
        m.recover(self.store)
        self.assertEqual(paths.state_at(self.app), before)
        current = paths.get_tool_path("deno")
        current.write_bytes(b"tamper")
        self.assertFalse(paths.get_tool_path("deno").exists())
        self.assertEqual(current.read_bytes(), b"tamper")

    def test_failures_preserve_other_components(self):
        m.published_component.side_effect = lambda name: release() if name == "deno" else (_ for _ in ()).throw(OSError())
        rows = m.update({}, self.home, check)
        self.assertEqual({r["name"] for r in rows if r["verified"]}, {"deno"})
        self.assertEqual(len([r for r in rows if r["status"] == "failed"]), 2)
        self.assertEqual(set(paths.state_at(self.app)), {"deno"})


class Local(unittest.TestCase):
    def test_isolated_approved_pair(self):
        # Stage a copy of the already pinned release imports. Never execute publisher fixture data.
        import importlib.util
        bundled = m.dependencies()
        if sys.platform != "win32" or "yt-dlp-ejs" not in bundled:
            self.skipTest("Release pair required.")
        with tempfile.TemporaryDirectory() as work:
            stage = Path(work).resolve()
            for package in ("yt_dlp", "yt_dlp_ejs"):
                spec = importlib.util.find_spec(package)
                self.assertIsNotNone(spec)
                shutil.copytree(Path(spec.origin).parent, stage / package,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            before = paths.generation_files(stage)
            script = ("from pathlib import Path; import sys; from yt_downloader import maintenance as m; "
                      "m.test_runtime(Path(sys.argv[1]), sys.argv[2], sys.argv[3])")
            run = [sys.executable, "-B", "-c", script, str(stage), bundled["yt-dlp"]]
            subprocess.run([*run, bundled["yt-dlp-ejs"]], cwd=Path(m.__file__).resolve().parents[1],
                           timeout=55, check=True, capture_output=True)
            self.assertEqual(paths.generation_files(stage), before)
            failed = subprocess.run([*run, "999.0.0"], cwd=Path(m.__file__).resolve().parents[1],
                                    timeout=55, capture_output=True)
            self.assertNotEqual(failed.returncode, 0)

    def test_offline_smoke(self):
        if sys.platform != "win32" or not all(paths.get_tool_path(tool).exists()
                                              for tool in ("deno", "ffmpeg", "ffprobe", "ffplay")):
            self.skipTest("Requires verified bundled native tools.")
        with tempfile.TemporaryDirectory() as home:
            data = m.doctor({}, Path(home))
        Draft202012Validator(resource("data-result.schema.json")).validate(result("doctor", data))
        self.assertTrue(data["ready"], data)
