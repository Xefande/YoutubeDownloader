from __future__ import annotations

import json
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from dataclasses import asdict
from unittest.mock import patch
import zipfile

from scripts import release_tools as release
from yt_downloader import __version__
from yt_downloader.config import AppConfig
from yt_downloader.tool_access import tool_access


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_package(self):
        package = self.root / release.PACKAGE_NAME
        (package / "app").mkdir(parents=True)
        for name in release.APP_FILES:
            (package / "app" / name).write_bytes(b"fixture-binary")
        (package / "app" / "vod_downloader.config.json").write_text(json.dumps(asdict(AppConfig())), encoding="utf-8")
        for name in release.PACKAGE_FILES:
            (package / name).parent.mkdir(parents=True, exist_ok=True)
            (package / name).write_text("fixture", encoding="utf-8")
        release.write_manifest(package, {"name": release.APP_NAME, "window_title": release.WINDOW_TITLE,
                                         "app_id": release.APP_ID, "version": __version__,
                                         "source_commit": "a" * 40, "source_dirty": False,
                                         "public_google_desktop_client": True, "google_audience": "testing"})
        return package

    def test_manifest_detects_changed_missing_and_extra_files(self):
        package = self.make_package()
        release.verify_manifest(package)
        executable = package / "app" / "YTDownloader.exe"
        original = executable.read_bytes()
        executable.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "hashes"):
            release.verify_manifest(package)
        executable.write_bytes(original)
        extra = package / "unexpected.txt"
        extra.write_text("extra")
        with self.assertRaisesRegex(ValueError, "inventory"):
            release.verify_manifest(package)
        extra.unlink()
        executable.unlink()
        with self.assertRaisesRegex(ValueError, "inventory"):
            release.verify_manifest(package)

    def test_checksum_manifest_covers_metadata(self):
        package = self.make_package()
        path = package / "release.json"
        data = json.loads(path.read_text())
        data["source_commit"] = "b" * 40
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "checksum"):
            release.verify_manifest(package)

    def test_archive_keeps_full_semver_name_and_all_content(self):
        package = self.make_package()
        archive = release.archive_release(package)
        self.assertEqual(archive.name, f"{release.PACKAGE_NAME}.zip")
        with zipfile.ZipFile(archive) as zipped:
            self.assertIn(f"{release.PACKAGE_NAME}/release.json", zipped.namelist())
        self.assertTrue(archive.with_suffix(".zip.sha256").is_file())
        with self.assertRaises(FileExistsError):
            release.archive_release(package)

    def test_archive_rejects_bad_sidecar_and_duplicate_entries(self):
        package = self.make_package()
        archive = release.archive_release(package)
        checksum = archive.with_suffix(".zip.sha256")
        checksum.write_text("0" * 64 + "  " + archive.name + "\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "ZIP checksum"):
            release.verify_archive(package)
        with warnings.catch_warnings(), zipfile.ZipFile(archive, "a") as zipped:
            warnings.simplefilter("ignore", UserWarning)
            zipped.writestr(f"{package.name}/release.json", b"duplicate")
        checksum.write_text(f"{release.sha256(archive)}  {archive.name}\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "inventory"):
            release.verify_archive(package)

    def test_archive_rejects_wrong_content_even_with_matching_sidecar(self):
        package = self.make_package()
        release.archive_release(package)
        (package / "README.txt").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ZIP content mismatch"):
            release.verify_archive(package)

    def test_custom_destination_collision_returns_only_our_files_to_staging(self):
        staged = self.root / "staging"
        output = self.root / "releases"
        output.mkdir()
        (staged / "test").mkdir(parents=True)
        for suffix in ("-smoke.json", ".zip.sha256", ".zip"):
            (staged / ("test" + suffix)).write_bytes(b"new")
        old = output / "test.zip"
        old.write_bytes(b"previous")
        with self.assertRaises(FileExistsError):
            release.publish_release(staged, output, "test")
        self.assertEqual(list(output.iterdir()), [old])
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertEqual(len(list(staged.iterdir())), 4)

    def test_portable_config_rejects_all_absolute_or_escaping_paths(self):
        path = self.root / "config.json"
        for output in ("C:/Users/someone/Videos", "D:/Videos", "\\\\server\\share", "../downloads", "", "/tmp"):
            with self.subTest(output=output):
                data = asdict(AppConfig())
                data["out_dir"] = output
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    release.validate_portable_config(path)

    def test_build_inputs_need_native_tools_and_defaults_but_no_previous_application(self):
        app = self.root / "buildcore/app"
        app.mkdir(parents=True)
        defaults = json.dumps(asdict(AppConfig()))
        (self.root / "vod_downloader.config.json").write_text('{"subs":true,"quality_label":"1080p max"}')
        config = app / "vod_downloader.config.json"
        config.write_text(defaults)
        for name in release.TOOLS:
            (app / name).write_bytes(b"fixture")
        release.validate_payload(app, require_release_info=False)
        api = self.root / "yt_downloader/api_v1"
        api.mkdir(parents=True)
        for source, embedded in (("tools.json", "bundled-tools.json"),
                                 ("runtime-dependencies.json", "bundled-runtime.json")):
            (api / embedded).write_bytes((release.PROVENANCE / source).read_bytes())
        with patch.object(release, "ROOT", self.root), patch.object(release, "validate_provenance") as check:
            release.validate_build_inputs(app)
            check.assert_called_once_with(app, release.PROVENANCE)
            (api / "bundled-tools.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "Stale embedded inventory: bundled-tools"):
                release.validate_build_inputs(app)
            config.write_text('{"out_dir":"downloads"}')
            with self.assertRaisesRegex(ValueError, "defaults"):
                release.validate_build_inputs(app)

    def test_release_config_has_the_same_defaults_as_fresh_start(self):
        path = release.ROOT / "buildcore" / "app" / "vod_downloader.config.json"
        release.validate_portable_config(path)

    def test_dirty_or_wrong_repository_is_not_releasable(self):
        with patch.object(release, "git", side_effect=[str(release.ROOT), " M README.md"]):
            with self.assertRaisesRegex(ValueError, "dirty"):
                release.source_state()
        with patch.object(release, "git", return_value=str(self.root)):
            with self.assertRaisesRegex(ValueError, "canonical"):
                release.source_state()

    def test_version_resource_is_valid_python_and_has_current_version(self):
        path = self.root / "version.txt"
        release.write_version_resource(path)
        text = path.read_text()
        compile(text, str(path), "eval")
        self.assertIn(f"StringStruct('ProductVersion', '{__version__}')", text)
        self.assertIn(f"StringStruct('ProductName', '{release.APP_NAME}')", text)
        self.assertIn("StringStruct('CompanyName', 'Xefande')", text)
        self.assertIn(f"filevers={release.windows_version(__version__)!r}", text)

    def test_windows_version_supports_patch_letters_and_rejects_invalid_components(self):
        self.assertEqual(release.windows_version("1.4.1"), (1, 4, 1, 0))
        self.assertEqual(release.windows_version("1.4.1b"), (1, 4, 1, 2))
        for invalid in ("1.4", "1.4.1beta", "1.4.1.2", "1.4.-1", "65536.0.0"):
            with self.subTest(version=invalid), self.assertRaises(ValueError):
                release.windows_version(invalid)

    def test_signature_evidence_requires_pinned_identity_and_verified_file_digests(self):
        thumbprint = "A" * 40
        report = {
            "kind": "self-signed", "publisher": "CN=Xefande", "certificate_file": "publisher.cer",
            "certificate_thumbprint": thumbprint, "certificate_sha256": release.PUBLISHER_CERT_SHA256,
            "files": {name: {"Subject": "CN=Xefande", "Thumbprint": thumbprint,
                             "FileSha256": "c" * 64, "FileDigestVerified": True,
                             "CmsSignatureVerified": True, "DigestAlgorithm": "SHA256",
                             "WindowsTrustStatus": "UnknownError"} for name in release.SIGNED_FILES},
        }
        expected = release.signature_evidence(report)
        with patch.dict(report, {"certificate_sha256": "0" * 64}):
            with self.assertRaisesRegex(ValueError, "certificate identity"):
                release.signature_evidence(report)
        item = report["files"]["app/YTDownloader.exe"]
        item["WindowsTrustStatus"] = "Valid"
        self.assertEqual(release.signature_evidence(report), expected)
        for field, bad in (("FileDigestVerified", False), ("CmsSignatureVerified", False),
                           ("Thumbprint", "D" * 40), ("DigestAlgorithm", "SHA1")):
            with self.subTest(field=field):
                original = item[field]
                item[field] = bad
                with self.assertRaisesRegex(ValueError, "cryptographic"):
                    release.signature_evidence(report)
                item[field] = original
        report["files"].pop("install.ps1")
        with self.assertRaisesRegex(ValueError, "exactly"):
            release.signature_evidence(report)

    def test_missing_signing_identity_fails_before_invoking_powershell(self):
        with patch.object(release.subprocess, "run") as command:
            with self.assertRaisesRegex(ValueError, "thumbprint"):
                release.run_authenticode("Preflight", None, "")
            command.assert_not_called()

    def test_signing_subprocess_uses_windows_powershell_module_defaults(self):
        result = subprocess.CompletedProcess([], 0, '{"publisher": "CN=Xefande"}', '')
        with patch.dict(os.environ, {"PSModulePath": "incompatible PowerShell 7 modules"}):
            with patch.object(release.subprocess, "run", return_value=result) as command:
                self.assertEqual(release.run_authenticode("Preflight", None, "A" * 40),
                                 {"publisher": "CN=Xefande"})
                self.assertNotIn("psmodulepath", {key.casefold() for key in command.call_args.kwargs["env"]})

    def test_chosen_icon_contains_required_sizes_and_valid_frames(self):
        frames = release.icon_frames(release.ASSETS / "app.ico")
        self.assertGreaterEqual(len(frames), 4)
        bad = self.root / "truncated.ico"
        bad.write_bytes((release.ASSETS / "app.ico").read_bytes()[:-10])
        with self.assertRaisesRegex(ValueError, "frame"):
            release.icon_frames(bad)

    def test_release_info_matches_brand_and_pinned_engine(self):
        info = release.release_info()
        self.assertEqual(info["name"], "YouTube Downloader")
        self.assertEqual(info["window_title"], "Xefande's Vod Downloader")
        self.assertEqual(info["app_id"], "Xefandez.VODDownloader")
        self.assertEqual(info["version"], __version__)
        self.assertRegex(info["bundled_yt_dlp_version"], r"^\d+\.\d+\.\d+$")

    def test_vendor_provenance_rejects_changed_binary(self):
        app = self.root / "app"
        app.mkdir()
        provenance = self.root / "provenance"
        shutil.copytree(release.PROVENANCE, provenance)
        binaries = []
        for name in release.TOOLS:
            path = app / name
            path.write_bytes(b"verified vendor binary")
            binaries.append({"name": name, "sha256": release.sha256(path)})
        (provenance / "tools.json").write_text(json.dumps({"binaries": binaries}), encoding="utf-8")
        release.validate_provenance(app, provenance)
        (app / "deno.exe").write_bytes(b"different binary")
        with self.assertRaisesRegex(ValueError, "verified vendor provenance"):
            release.validate_provenance(app, provenance)


@unittest.skipUnless(os.name == "nt", "Windows installer integration")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="yt-install-test-")
        self.addCleanup(self.temp.cleanup)
        # Apostrophe and spaces must be data, never interpolated PowerShell code.
        self.root = Path(self.temp.name) / "user's local app data"
        self.root.mkdir()
        self.package = Path(self.temp.name) / "package"
        (self.package / "app").mkdir(parents=True)
        shutil.copy2(release.ROOT / "buildcore" / "install.ps1", self.package / "install.ps1")
        for name in ("shortcuts.ps1", "docs/AGENT_INTEGRATION.md", "docs/AGENT_INTEGRATION_HU.md",
                     "docs/USER_GUIDE.md", "docs/USER_GUIDE_HU.md",
                     "docs/AI_COMMAND.md", "docs/TECHNICAL_GUIDE.md",
                     "examples/agent-stdio.json", "examples/client_example.py", "examples/ClientExample.cs",
                     "provenance/vendor/FFmpeg-LICENSE.txt", "provenance/vendor/FFmpeg-README.txt",
                     "provenance/vendor/Deno-LICENSE.md", "provenance/vendor/sources.json",
                     "provenance/runtime-dependencies.json"):
            path = self.package / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"setup fixture")
        for name in release.APP_FILES:
            (self.package / "app" / name).write_bytes(b"new-payload")
        (self.package / "app" / "release-info.json").write_text(json.dumps(release.release_info()), encoding="utf-8")
        shutil.copy2(release.ASSETS / "app.ico", self.package / "app" / release.SHORTCUT_ICON)
        self.target = self.root / "YTDownloader"
        self.env = {**os.environ, "LOCALAPPDATA": str(self.root)}

    def run_installer(self, mode):
        return subprocess.run([
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(self.package / "install.ps1"), "-Mode", mode, "-SkipShortcuts",
        ], env=self.env, capture_output=True, text=True, timeout=30)

    def legacy_home(self):
        self.target.mkdir()
        (self.target / "profiles.json").write_text(json.dumps({
            "schema_version": 1, "profiles": {"default": {}, "old": {}},
        }))
        (self.target / "profiles.lock").touch()
        shutil.copy2(release.ROOT / "vod_downloader.config.json", self.target / "vod_downloader.config.json")
        private = ["profiles.json", "profiles.json.bak", "vault/bindings.dat",
                   "state/" + "a" * 20 + "/jobs.sqlite3"]
        for name in private[1:] + ["vault/notes.dat", "downloads/profiles.json"]:
            path = self.target / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"fixture")
        return [self.target / name for name in private]

    def test_clean_install_after_157_uninstall(self):
        private = self.legacy_home()
        result = self.run_installer("Install")
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in private:
            self.assertFalse(path.exists(), path)
        for name in ("vault/notes.dat", "downloads/profiles.json"):
            self.assertEqual((self.target / name).read_bytes(), b"fixture")
        result = self.run_installer("Uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.target / "profiles.lock").exists())

    def test_legacy_without_vault(self):
        self.legacy_home()
        shutil.rmtree(self.target / "vault")
        result = self.run_installer("Install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.target / "profiles.json").exists())

    def test_locked_legacy_backup_restores_profiles(self):
        private = self.legacy_home()
        before = [path.read_bytes() for path in private]
        with private[1].open("rb"):
            self.assertNotEqual(self.run_installer("Install").returncode, 0)
        self.assertEqual(before, [path.read_bytes() for path in private])
        self.assertFalse((self.target / "YTDownloader.exe").exists())

    def test_two_first_installs_preserve_one_complete_payload(self):
        from concurrent.futures import ThreadPoolExecutor
        import uuid
        self.assertFalse(self.target.exists())
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.run_installer, ["Install", "Install"]))
        self.assertIn(0, [result.returncode for result in results])
        for name in release.APP_FILES:
            self.assertEqual((self.target / name).read_bytes(), (self.package / "app" / name).read_bytes())
        self.assertEqual(uuid.UUID((self.target / ".installation-id").read_text()).version, 4)
        self.assertFalse(list(self.target.glob(".install-*")))

    def test_install_upgrade_and_uninstall_preserve_user_files(self):
        first = self.run_installer("Install")
        self.assertEqual(first.returncode, 0, first.stderr)
        config = self.target / "vod_downloader.config.json"
        config.write_bytes(b"user-settings")
        downloads = self.target / "downloads"
        downloads.mkdir()
        user_video = downloads / "my-video.mp4"
        user_video.write_bytes(b"my-content")
        state = "state/" + "a" * 20
        private = ["profiles.json", "profiles.json.bak", "profiles.delete-pending", "profiles.lock", "vault/bindings.dat",
                   "vault/bindings.revoked-" + "0" * 32 + ".dat",
                   *(state + "/jobs.sqlite3" + suffix for suffix in ("", "-wal", "-shm", "-journal"))]
        keep = ["vault/notes.dat", "downloads/profiles.json", state + "/clip.mp4", "state/personal/jobs.sqlite3"]
        for name in private + keep:
            path = self.target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"example")
        (self.target / "YTDownloader.exe").write_bytes(b"old-payload")
        upgrade = self.run_installer("Install")
        self.assertEqual(upgrade.returncode, 0, upgrade.stderr)
        self.assertEqual(config.read_bytes(), b"user-settings")
        self.assertEqual((self.target / "YTDownloader.exe").read_bytes(), b"new-payload")
        self.assertEqual((self.target / release.SHORTCUT_ICON).read_bytes(), (release.ASSETS / "app.ico").read_bytes())
        self.assertFalse(list(self.target.glob(".install-*")))
        for name in private:
            self.assertEqual((self.target / name).read_bytes(), b"example")
        with (self.target / "vault/bindings.dat").open("rb"):
            self.assertNotEqual(self.run_installer("Uninstall").returncode, 0)
        self.assertTrue((self.target / ".installation-id").exists())
        self.assertTrue((self.target / "profiles.json").exists())
        uninstall = self.run_installer("Uninstall")
        self.assertEqual(uninstall.returncode, 0, uninstall.stderr)
        for name in private:
            self.assertFalse((self.target / name).exists(), name)
        for name in keep:
            self.assertEqual((self.target / name).read_bytes(), b"example")
        self.assertFalse((self.target / "YTDownloader.exe").exists())
        self.assertEqual(config.read_bytes(), b"user-settings")
        self.assertEqual(user_video.read_bytes(), b"my-content")
        self.assertEqual(self.run_installer("Install").returncode, 0)
        self.assertFalse((self.target / "profiles.json").exists())
        self.assertFalse((self.target / "vault/bindings.dat").exists())
        self.assertEqual(user_video.read_bytes(), b"my-content")

    def test_real_profile_and_protected_account_are_removed_only_on_uninstall(self):
        from yt_downloader import app_paths
        from yt_downloader.account_service import AccountService
        self.assertEqual(self.run_installer("Install").returncode, 0)
        with patch.object(app_paths, "APP_DIR", self.target), \
                patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.target / "missing"):
            service = AccountService(self.target)
            rev = service.store.execute("profiles", {})["revision"]
            service.store.execute("create_profile", dict(name="local-test", revision=rev))
            before = service.details("local-test")
            service.execute("account_connect", dict(profile="local-test", idempotency_key="test-uninstall",
                            account_revision=before["account_revision"]), {"channel": "gui"})
            self.assertEqual(self.run_installer("Install").returncode, 0)
            self.assertEqual(service.details("local-test")["request_state"], "pending")
            uninstall = self.run_installer("Uninstall")
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr)
            self.assertFalse(service.vault.path.exists())
            self.assertFalse(service.store.path.exists())
            self.assertEqual(self.run_installer("Install").returncode, 0)
            fresh = AccountService(self.target)
            listing = fresh.store.execute("profiles", {})
            self.assertEqual([item["name"] for item in listing["profiles"]], ["default"])
            fresh.store.execute("create_profile", dict(name="local-test", revision=listing["revision"]))
            state = fresh.details("local-test")
            self.assertEqual(state["state"], "unlinked")
            self.assertNotEqual(before["account_revision"], state["account_revision"])

    def test_incomplete_payload_fails_before_changing_installation(self):
        (self.package / "app" / "ffprobe.exe").unlink()
        result = self.run_installer("Install")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.target.exists())

    def test_support_ownership_and_preserving_edited_examples(self):
        self.assertEqual(self.run_installer("Install").returncode, 0)
        sample = self.target / "examples/agent-stdio.json"
        sample.write_bytes(b"personal copy")
        self.assertNotEqual(self.run_installer("Install").returncode, 0)
        self.assertEqual(self.run_installer("Uninstall").returncode, 0)
        self.assertEqual(sample.read_bytes(), b"personal copy")
        self.assertFalse((self.target / "support/install.ps1").exists())

    def test_unrecognized_existing_binary_is_never_overwritten_or_removed(self):
        self.target.mkdir()
        conflict = self.target / "ffmpeg.exe"
        conflict.write_bytes(b"belongs to somebody else")
        for mode in ("Uninstall", "Install"):
            with self.subTest(mode=mode):
                conflict.write_bytes(b"belongs to somebody else")
                result = self.run_installer(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("YTD_SETUP_CONFLICT=ffmpeg.exe", result.stdout)
                self.assertEqual(conflict.read_bytes(), b"belongs to somebody else")
                self.assertFalse((self.target / "YTDownloader.exe").exists())

    def test_unrelated_setup_document_preserved(self):
        guide = self.target / "docs/AGENT_INTEGRATION.md"
        guide.parent.mkdir(parents=True)
        guide.write_bytes(b"my unrelated document")
        self.assertNotEqual(self.run_installer("Install").returncode, 0)
        self.assertEqual(guide.read_bytes(), b"my unrelated document")
        self.assertFalse((self.target / "YTDownloader.exe").exists())

    def test_install_and_uninstall_respect_active_download_in_another_process(self):
        self.assertEqual(self.run_installer("Install").returncode, 0)
        binary = self.target / "YTDownloader.exe"
        binary.write_bytes(b"working")
        with tool_access(self.target, exclusive=False):
            for mode in ("Install", "Uninstall"):
                self.assertNotEqual(self.run_installer(mode).returncode, 0)
                self.assertEqual(binary.read_bytes(), b"working")
        self.assertEqual(self.run_installer("Install").returncode, 0)

    def test_managed_filename_collision_preserves_directory_and_user_files(self):
        collision = self.target / "ffprobe.exe"
        collision.mkdir(parents=True)
        user_file = collision / "notes.txt"
        user_file.write_text("keep")
        result = self.run_installer("Install")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(user_file.read_text(), "keep")
        self.assertFalse((self.target / "YTDownloader.exe").exists())

    def test_uninstall_refuses_a_busy_payload_before_revoking_identity(self):
        self.assertEqual(self.run_installer("Install").returncode, 0)
        paths = [self.target / name for name in (*release.APP_FILES, ".installation-id")]
        before = {p: p.read_bytes() for p in paths}
        with (self.target / "ffprobe.exe").open("rb"):
            self.assertNotEqual(self.run_installer("Uninstall").returncode, 0)
        self.assertEqual(before, {p: p.read_bytes() for p in paths})
        self.assertEqual(self.run_installer("Uninstall").returncode, 0)

    def test_locked_binary_rolls_back_previously_replaced_files(self):
        self.target.mkdir()
        for name in release.APP_FILES:
            (self.target / name).write_bytes(b"old-payload")
        (self.target / "release-info.json").write_text(json.dumps(release.release_info()))
        before = {name: (self.target / name).read_bytes() for name in release.APP_FILES}
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateFileW(str(self.target / "deno.exe"), 0x80000000, 0, None, 3, 0, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            result = self.run_installer("Install")
        finally:
            kernel32.CloseHandle(handle)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(before, {name: (self.target / name).read_bytes() for name in release.APP_FILES})
        self.assertFalse(list(self.target.glob(".install-*")))

    def test_older_equal_and_unknown_overrides_are_preserved_outside_import_path(self):
        for version in ("2020.01.01", release.release_info()["bundled_yt_dlp_version"], "invalid", None):
            with self.subTest(version=version):
                override = self.target / "_pydeps"
                module = override / "yt_dlp"
                module.mkdir(parents=True)
                if version is not None:
                    (module / "version.py").write_text(f"__version__ = {version!r}\n", encoding="utf-8")
                (override / "custom-content.txt").write_text("preserve me")
                before = set(self.target.glob("_pydeps.before-upgrade-*"))
                result = self.run_installer("Install")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(override.exists())
                new = set(self.target.glob("_pydeps.before-upgrade-*")) - before
                self.assertEqual(len(new), 1)
                self.assertEqual((next(iter(new)) / "custom-content.txt").read_text(), "preserve me")

    def test_known_newer_override_remains_active(self):
        module = self.target / "_pydeps" / "yt_dlp"
        module.mkdir(parents=True)
        (module / "version.py").write_text("__version__ = '2099.01.01'\n", encoding="utf-8")
        result = self.run_installer("Install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(module.is_dir())
        self.assertEqual(list(self.target.glob("_pydeps.before-upgrade-*")), [])

    def test_locked_override_rolls_back_all_installed_binaries(self):
        self.target.mkdir()
        for name in release.APP_FILES:
            (self.target / name).write_bytes(b"old-payload")
        (self.target / "release-info.json").write_text(json.dumps(release.release_info()))
        before = {name: (self.target / name).read_bytes() for name in release.APP_FILES}
        module = self.target / "_pydeps" / "yt_dlp"
        module.mkdir(parents=True)
        locked = module / "version.py"
        locked.write_text("__version__ = '2020.01.01'\n", encoding="utf-8")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        # Permit reads so version inspection succeeds, but prohibit delete/rename.
        handle = kernel32.CreateFileW(str(locked), 0x80000000, 1, None, 3, 0, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            result = self.run_installer("Install")
        finally:
            kernel32.CloseHandle(handle)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(locked.exists())
        self.assertEqual(before, {name: (self.target / name).read_bytes() for name in release.APP_FILES})

    def test_shortcut_identity_and_owned_link_cleanup(self):
        helper = release.ROOT / "buildcore" / "shortcuts.ps1"
        script = Path(self.temp.name) / "shortcut-test.ps1"
        script.write_text("""
param([string]$Helper, [string]$Folder, [string]$SourceIcon)
$ErrorActionPreference = 'Stop'
. $Helper
$target = Join-Path $Folder 'YTDownloader.exe'
$otherTarget = Join-Path $Folder 'unrelated.exe'
$link = Join-Path $Folder 'YouTube Downloader.lnk'
$otherLink = Join-Path $Folder 'unrelated.lnk'
$icon = Join-Path $Folder 'YouTube-Downloader.ico'
Copy-Item -LiteralPath $SourceIcon -Destination $icon
Set-Content -LiteralPath $target -Value 'fixture'
Set-Content -LiteralPath $otherTarget -Value 'other'
New-BrandedShortcut -Path $link -Target $target -WorkingDirectory $Folder -AppId 'Xefandez.VODDownloader' -Description 'YouTube Downloader' -IconPath $icon
New-BrandedShortcut -Path $otherLink -Target $otherTarget -WorkingDirectory $Folder -AppId 'Other.App' -Description 'Other' -IconPath $icon
if ([Xefandez.ShortcutIdentity]::Get($link) -ne 'Xefandez.VODDownloader') { throw 'Wrong shortcut AppUserModelID' }
$shell = New-Object -ComObject WScript.Shell
$saved = $shell.CreateShortcut($link)
if ($saved.TargetPath -ne $target -or $saved.IconLocation -ne "$icon,0" -or $saved.Description -ne 'YouTube Downloader') { throw 'Wrong shortcut target/icon/description' }
Remove-OwnedShortcut -Path $otherLink -Target $target
if (-not (Test-Path -LiteralPath $otherLink)) { throw 'Unrelated shortcut removed' }
Remove-OwnedShortcut -Path $link -Target $target
if (Test-Path -LiteralPath $link) { throw 'Owned shortcut not removed' }
""", encoding="utf-8")
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Helper", str(helper), "-Folder", str(self.root), "-SourceIcon", str(release.ASSETS / "app.ico")], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dedicated_shortcut_icon_resolves_to_chosen_artwork_in_windows_shell(self):
        from windows_icon_probe import icon_pixel_details, shell_icon_location

        helper = release.ROOT / "buildcore" / "shortcuts.ps1"
        script = Path(self.temp.name) / "resolve-icon-test.ps1"
        icon = self.root / release.SHORTCUT_ICON
        shutil.copy2(release.ASSETS / "app.ico", icon)
        script.write_text("""
param([string]$Helper, [string]$Folder, [string]$Icon)
$ErrorActionPreference = 'Stop'
. $Helper
$target = Join-Path $Folder 'YTDownloader.exe'
Set-Content -LiteralPath $target -Value 'not an executable; shortcut must use the explicit ICO'
New-BrandedShortcut -Path (Join-Path $Folder 'YouTube Downloader.lnk') -Target $target -WorkingDirectory $Folder -AppId 'Xefandez.VODDownloader' -Description 'YouTube Downloader' -IconPath $Icon
""", encoding="utf-8")
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Helper", str(helper), "-Folder", str(self.root), "-Icon", str(icon)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Resolve through the real Shell, then load the artwork it selected.
        # SHGetFileInfo's rendered shortcut adds an arrow; querying an ICO as
        # a file yields its associated image-editor icon, not its own frames.
        resolved, index = shell_icon_location(self.root / "YouTube Downloader.lnk")
        self.assertEqual(resolved, icon)
        self.assertEqual(index, 0)
        self.assertEqual(icon_pixel_details(resolved, shell=False),
                         icon_pixel_details(release.ASSETS / "app.ico", shell=False))

    def test_pinned_refresh_changes_only_owned_link_presentation(self):
        helper = release.ROOT / "buildcore" / "shortcuts.ps1"
        script = Path(self.temp.name) / "pin-test.ps1"
        script.write_text("""
param([string]$Helper, [string]$Folder, [string]$SourceIcon)
$ErrorActionPreference = 'Stop'
. $Helper
$target = Join-Path $Folder 'YTDownloader.exe'
$otherTarget = Join-Path $Folder 'unrelated.exe'
$owned = Join-Path $Folder 'old-pin-name.lnk'
$unrelated = Join-Path $Folder 'unrelated.lnk'
$icon = Join-Path $Folder 'YouTube-Downloader.ico'
Copy-Item -LiteralPath $SourceIcon -Destination $icon
$shell = New-Object -ComObject WScript.Shell
foreach ($item in @(@($owned, $target), @($unrelated, $otherTarget))) {
    $link = $shell.CreateShortcut($item[0])
    $link.TargetPath = $item[1]
    $link.IconLocation = "$($item[1]),0"
    $link.Arguments = '--preserved-user-argument'
    $link.WorkingDirectory = $Folder
    $link.Save()
}
$before = [Convert]::ToBase64String([IO.File]::ReadAllBytes($unrelated))
Update-OwnedPinnedShortcuts -Directory $Folder -Target $target -IconPath $icon -AppId 'Xefandez.VODDownloader' -Description 'YouTube Downloader'
$link = $shell.CreateShortcut($owned)
if ($link.TargetPath -ne $target -or $link.IconLocation -ne "$icon,0" -or $link.Arguments -ne '--preserved-user-argument' -or $link.WorkingDirectory -ne $Folder) { throw 'Pinned shortcut lost its target, arguments or working directory' }
if ([Xefandez.ShortcutIdentity]::Get($owned) -ne 'Xefandez.VODDownloader') { throw 'Wrong pinned AppUserModelID' }
if (-not (Test-Path -LiteralPath $owned)) { throw 'Pin was renamed or removed' }
if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($unrelated)) -ne $before) { throw 'Unrelated pin changed' }
""", encoding="utf-8")
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Helper", str(helper), "-Folder", str(self.root), "-SourceIcon", str(release.ASSETS / "app.ico")], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_owned_legacy_launchers_migrate_to_new_name(self):
        helper = release.ROOT / "buildcore" / "shortcuts.ps1"
        script = Path(self.temp.name) / "launcher-migration-test.ps1"
        script.write_text("""
param([string]$Helper, [string]$Folder, [string]$SourceIcon)
$ErrorActionPreference = 'Stop'
. $Helper
$target = Join-Path $Folder 'YTDownloader.exe'
$desktop = Join-Path $Folder 'Desktop'
$programs = Join-Path $Folder 'Programs'
$icon = Join-Path $Folder 'YouTube-Downloader.ico'
Copy-Item -LiteralPath $SourceIcon -Destination $icon
New-Item -ItemType Directory -Path $desktop -Force | Out-Null
New-Item -ItemType Directory -Path $programs -Force | Out-Null
$legacyNames = @('YTDownloader', 'Xefandez VOD Downloader')
foreach ($name in $legacyNames) {
    $menu = Join-Path $programs $name
    New-Item -ItemType Directory -Path $menu -Force | Out-Null
    New-BrandedShortcut -Path (Join-Path $desktop "$name.lnk") -Target $target -WorkingDirectory $Folder -AppId 'Xefandez.VODDownloader' -Description $name -IconPath $icon
    New-BrandedShortcut -Path (Join-Path $menu "$name.lnk") -Target $target -WorkingDirectory $Folder -AppId 'Xefandez.VODDownloader' -Description $name -IconPath $icon
}
# Preserve unrelated content even inside a former application menu.
$keep = Join-Path (Join-Path $programs 'YTDownloader') 'personal.txt'
Set-Content -LiteralPath $keep -Value 'keep me'
Install-AppShortcuts -Desktop $desktop -Programs $programs -Target $target -IconPath $icon -AppName 'YouTube Downloader' -AppId 'Xefandez.VODDownloader' -LegacyNames $legacyNames
foreach ($name in $legacyNames) {
    if (Test-Path -LiteralPath (Join-Path $desktop "$name.lnk")) { throw 'Old desktop launcher remains' }
    if (Test-Path -LiteralPath (Join-Path (Join-Path $programs $name) "$name.lnk")) { throw 'Old Start Menu launcher remains' }
}
if (-not (Test-Path -LiteralPath (Join-Path $desktop 'YouTube Downloader.lnk'))) { throw 'New desktop launcher is missing' }
if (-not (Test-Path -LiteralPath (Join-Path (Join-Path $programs 'YouTube Downloader') 'YouTube Downloader.lnk'))) { throw 'New Start Menu launcher is missing' }
if (-not (Test-Path -LiteralPath $keep)) { throw 'Unrelated Start Menu content was removed' }
""", encoding="utf-8")
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Helper", str(helper), "-Folder", str(self.root), "-SourceIcon", str(release.ASSETS / "app.ico")], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_test_runner_propagates_native_failure(self):
        fake = Path(self.temp.name) / "failing-python.cmd"
        fake.write_text("@exit /b 7\n", encoding="ascii")
        for extra, message in (([], "syntax validation failed"), (["-SkipCompile"], "Unit tests failed")):
            with self.subTest(message=message):
                result = subprocess.run([
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(release.ROOT / "scripts" / "run_tests.ps1"), "-PythonExecutable", str(fake), *extra,
                ], capture_output=True, text=True, timeout=30)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)


if __name__ == "__main__":
    unittest.main()
