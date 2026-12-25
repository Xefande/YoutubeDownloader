
'''Offline release-input tests. Fixture ZIPs are never executed.'''
import copy
import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import refresh_native as native

read_notice = native.fetch


def sha(value):
    return hashlib.sha256(value).hexdigest()


class NativeReleaseTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.app = self.root / "app"
        self.origin = self.root / "inventory"
        self.vendor = self.origin / "vendor"
        self.cache = self.root / "qa"
        self.manifest = self.origin / "tools.json"
        self.sources = self.vendor / "sources.json"
        for folder in (self.app, self.vendor, self.cache):
            folder.mkdir(parents=True)
        for k, v in dict(ROOT=self.root, APP=self.app, ORIGIN=self.origin, REPORT=self.cache,
                         MANIFEST=self.manifest, SOURCES=self.sources).items():
            obj = patch.object(native, k, v)
            obj.start()
            self.addCleanup(obj.stop)
        self.offers = {}
        for family in native.NAMES:
            archive = self.cache / (family + ".zip")
            with zipfile.ZipFile(archive, "x") as z:
                for name in native.app_paths.FAMILIES[family]:
                    z.writestr("bin/" + name, ("new_" + name).encode())
                if family == "ffmpeg":
                    z.writestr("LICENSE", "Synthetic license")
                    z.writestr("README.txt", "Version: 10.1-essentials_build-www.gyan.dev\n"
                               "Source Code: https://github.com/FFmpeg/FFmpeg/commit/abcdef0123\n")
            artifact = dict(filename=archive.name, url="https://unused.invalid/" + archive.name,
                            sha256=sha(archive.read_bytes()))
            self.offers[family] = dict(version="10.1" if family == "ffmpeg" else "3.1.1", files=[artifact])
        self.prev = dict(artifacts=[dict(tool=name, version="1.0", sha256="d"*64) for name in native.NAMES.values()],
                         binaries=[], verification=dict(Deno="digest", FFmpeg="digest"))
        for name in native.FILES:
            path = self.app / name
            path.write_bytes(("old_" + name).encode())
            self.prev["binaries"].append(dict(name=name, sha256=sha(path.read_bytes())))
        self.manifest.write_bytes(native.encode(self.prev))
        self.sources.write_bytes(native.encode(dict(FFmpeg={}, Deno={}, other={"preserve": 1})))
        for key in ("FFmpeg-README.txt", "FFmpeg-LICENSE.txt", "Deno-LICENSE.md"):
            (self.vendor / key).write_bytes(b"earlier")
        for target, attr, options in [
            (native, "fetch", dict(return_value=b"MIT License\nthe Deno authors\n")),
            (native.maintenance, "download", dict(side_effect=ValueError("No external download in unit tests."))),
            (native.maintenance, "native_smoke", {}),
            (native.maintenance, "native_call", dict(return_value="local fixture"))]:
            obj = patch.object(target, attr, **options)
            obj.start()
            self.addCleanup(obj.stop)

    def test_apply_and_recheck(self):
        wheel = dict(tool="yt-dlp", version="2025.10.1", sha256="2"*64)
        def concurrent_update(*_args):
            data = native.read(self.manifest)
            if wheel not in data["artifacts"]:
                data["artifacts"].append(wheel)
                self.manifest.write_bytes(native.encode(data))
        native.maintenance.native_smoke.side_effect = concurrent_update
        self.assertFalse(native.current(self.app, self.prev, self.offers))
        with patch("builtins.print"):
            native.apply(self.offers)
        native.maintenance.download.assert_not_called()
        self.assertEqual(native.maintenance.native_smoke.call_count, 2)
        self.assertTrue(native.current(self.app, native.read(self.manifest), self.offers))
        self.assertEqual(native.read(self.manifest)["artifacts"][-1], wheel)
        self.assertEqual(native.read(self.sources)["other"], {"preserve": 1})
        previous, = list(self.cache.glob("before-*"))
        for name in native.FILES:
            self.assertEqual((self.app/name).read_bytes(), ("new_" + name).encode())
            self.assertEqual((previous/name).read_bytes(), ("old_" + name).encode())

    def test_unknown_native_never_replaced(self):
        path = self.app / "deno.exe"
        path.write_bytes(b"external")
        with self.assertRaises(ValueError):
            native.current(self.app, self.prev, self.offers)
        self.assertEqual(path.read_bytes(), b"external")

    def test_repack_and_downgrade(self):
        for version in ("1.0", "0.9"):
            pinned = copy.deepcopy(self.offers)
            pinned["deno"]["version"] = version
            with self.assertRaises(ValueError):
                native.compare(self.prev, pinned)

    def test_modified_cache_never_executed(self):
        (self.cache / "ffmpeg.zip").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            native.apply(self.offers)
        native.maintenance.native_smoke.assert_not_called()
        native.binaries(self.app, self.prev)

    def test_failed_validation_preserves_managed_set(self):
        native.maintenance.native_smoke.side_effect = [None, RuntimeError("Bad FFprobe")]
        with self.assertRaises(RuntimeError):
            native.apply(self.offers)
        native.binaries(self.app, native.read(self.manifest))
        self.assertFalse(list(self.cache.glob("before-*")))

    def test_redirected_license_denied(self):
        with patch.object(native.urllib.request, "urlopen") as opener:
            response = opener.return_value.__enter__.return_value
            response.geturl.return_value = "https://third-party.invalid/LICENSE.md"
            with self.assertRaises(ValueError):
                read_notice(native.LICENSE_URL.format("3.1.1"), {"raw.githubusercontent.com"}, 1000)
            response.read.assert_not_called()

    def test_rollback_on_locked_member(self):
        stage = self.cache / "staging"
        stage.mkdir()
        mapped = {self.app / fn: stage / fn for fn in native.FILES}
        for path in mapped.values():
            path.write_bytes(b"new")
        original = os.replace
        def lock(src, dest):
            if src == stage / "ffprobe.exe":
                raise PermissionError("locked")
            original(src, dest)
        with patch.object(os, "replace", side_effect=lock), self.assertRaises(PermissionError):
            native.commit(mapped, self.cache / "backup")
        native.binaries(self.app, self.prev)
        for path in mapped:
            self.assertEqual((self.cache / "backup" / path.name).read_bytes(), path.read_bytes())
