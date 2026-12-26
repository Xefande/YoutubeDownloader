import json
import tempfile
import unittest
from pathlib import Path

from scripts.release_evidence import check_smoke, CHECKS, PREVIOUS_SHA256, sha256


class EvidenceTests(unittest.TestCase):
    def test_require_the_installed_candidate(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "pkg"
            (folder / "app").mkdir(parents=True)
            exe = folder / "app" / "YTDownloader.exe"
            exe.write_bytes(b"candidate")
            archive = folder.with_suffix(".zip")
            archive.write_bytes(b"archive")
            report = Path(work) / "pkg-smoke.json"
            state = dict(source_commit="1"*40, source_dirty=False)
            metadata = dict(version="1.5.12", public_google_desktop_client=True, google_audience="testing", **state)
            data = dict(version="1.5.12", google_audience="testing",
                        previous_version="1.5.11", previous_archive_sha256=PREVIOUS_SHA256,
                        previous_exe_sha256="2"*64, source_commit=state["source_commit"],
                        ok=True, checks=sorted(CHECKS), archive_sha256=sha256(archive), installed_exe_sha256=sha256(exe))

            def check():
                return check_smoke(folder, metadata, state, "1.5.12")

            with self.assertRaises(ValueError):
                check()
            for patch in (dict(ok=1), dict(ok=False), dict(checks=[]), dict(checks=sorted(CHECKS)[1:]),
                          dict(google_audience="production"), dict(google_audience=None),
                          dict(previous_archive_sha256="a"*64), dict(previous_version="1.4.0"),
                          dict(source_commit="b"*40), dict(installed_exe_sha256="c"*64),
                          dict(archive_sha256="d"*64), dict(version="1.5.11")):
                report.write_text(json.dumps({**data, **patch}))
                with self.subTest(patch=patch), self.assertRaises(ValueError):
                    check()
            report.write_text(json.dumps(data))
            self.assertEqual(check(), data)
            for new_state in (dict(source_dirty=True), dict(source_commit="e"*40)):
                with self.assertRaises(ValueError):
                    check_smoke(folder, metadata, {**state, **new_state}, "1.5.12")
            exe.write_bytes(b"wrong file")
            with self.assertRaises(ValueError):
                check()
