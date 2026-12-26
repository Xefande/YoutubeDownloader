"""Independent negative tests for the one-file release and dependency inventory."""
import copy
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import refresh_dependencies as refresh, release_setup as setup


class WheelTests(unittest.TestCase):
    def test_require_complete_unique_verified_wheel_set(self):
        row = dict(metadata=dict(name="yt_dlp", version="1.2.3"), is_yanked=False,
                   download_info=dict(url="https://files.pythonhosted.org/packages/example.whl",
                                      archive_info={"hashes":{"sha256":"f"*64}}))
        names = ["yt-dlp[default]"]
        result = refresh.read_report({"install":[row]}, names)
        self.assertIn("--hash=sha256:" + "f"*64, refresh.lock(names, result))
        for items in ([], [row, row], [dict(row,is_yanked=True)]):
            with self.assertRaises(ValueError):
                refresh.read_report({"install":items}, names)
        for url in ("http://files.pythonhosted.org/a.whl", "https://example.invalid/a.whl",
                    "https://files.pythonhosted.org/source.tar.gz"):
            altered = copy.deepcopy(row)
            altered["download_info"]["url"] = url
            with self.assertRaises(ValueError):
                refresh.read_report({"install":[altered]}, names)

    def test_lock_covers_build_and_runtime_and_matches_both_embedded_copies(self):
        current = json.loads((refresh.PROVENANCE / "latest-check.json").read_bytes())
        items = {row["name"]:row for key in ("runtime_packages","build_packages") for row in current[key]}
        runtime, build = map(refresh.pins, refresh.FILES)
        names = dict(runtime, **build)
        self.assertEqual({refresh.canonical(n):v for n,v in names.items()}, {k:v["version"] for k,v in items.items()})
        self.assertEqual(refresh.lock(names, items), (refresh.PROVENANCE / "windows.lock").read_text())
        sources = json.loads((refresh.PROVENANCE / "vendor/sources.json").read_bytes())
        self.assertEqual(sources["yt-dlp"]["version"], items["yt-dlp"]["version"])
        self.assertTrue(sources["yt-dlp"]["package"].endswith("/" + items["yt-dlp"]["version"] + "/"))
        for name, file in (("tools","tools"),("runtime","runtime-dependencies")):
            self.assertEqual(json.loads((refresh.EMBEDDED/f"bundled-{name}.json").read_bytes()),
                             json.loads((refresh.PROVENANCE/f"{file}.json").read_bytes()))


class OneClickTests(unittest.TestCase):
    def test_single_file_archive_and_bound_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            folder = base / "full"
            internal = base / "full.zip"
            internal.write_bytes(b"fixture")
            folder.mkdir()
            thumb = "A"*40
            meta = dict(version="1.5.12", google_audience="testing", source_commit="d"*40,
                        signing=dict(certificate_thumbprint=thumb))
            def compile_fake(exe,*_):
                exe.write_bytes(b"signed test")
            def sign(_, directory, *args):
                return dict(Thumbprint=thumb, Subject="CN=Xefande", FileSha256=setup.sha256(directory/setup.SETUP),
                            FileDigestVerified=True, CmsSignatureVerified=True, DigestAlgorithm="SHA256")
            expected = ["fresh_install", "installed_version", "fresh_google_signin_offline", "agent_guides",
                        "repair", "local_uninstall", "profiles_removed", "media_preserved"]
            with (patch.object(setup, "compile_setup", compile_fake),
                  patch.object(setup, "verify_setup_install", return_value=expected)):
                setup.build_setup(folder, internal, meta, sign, None, "")
            setup.validate_setup(folder, meta, sign)
            with self.assertRaises(ValueError):
                setup.validate_setup(folder, {**meta, "google_audience": "production"}, sign)
            with self.assertRaises(ValueError):
                setup.validate_setup(folder, {**meta, "source_commit":"b"*40}, sign)
            with self.assertRaises(ValueError):
                setup.validate_setup(folder, meta, lambda *args:dict(sign(*args), CmsSignatureVerified=False))
            single = setup.distribution(base / "Setup",meta["version"])
            with ZipFile(single, "a") as archive:
                archive.writestr("unwanted.txt", "extra")
            single.with_name(single.name+".sha256").write_text(setup.checksum(single))
            report = base / "Setup/setup.json"
            record = json.loads(report.read_bytes())
            record["zip_sha256"] = setup.sha256(single)
            report.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "single setup EXE"):
                setup.validate_setup(folder, meta, sign)
