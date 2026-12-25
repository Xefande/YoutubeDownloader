from __future__ import annotations

import unittest

from scripts.build_macos import external_absolute_dependencies, macos_versions, require_native


class MacReleaseTests(unittest.TestCase):
    def test_revision_is_preserved_in_numeric_build_version(self):
        self.assertEqual(macos_versions("1.4.1b"), ("1.4.1", "1.4.102"))
        self.assertEqual(macos_versions("1.4.1"), ("1.4.1", "1.4.100"))
        self.assertLess(int(macos_versions("1.4.1z")[1].split(".")[-1]),
                        int(macos_versions("1.4.2")[1].split(".")[-1]))
        with self.assertRaises(ValueError):
            macos_versions("1.4.1/../../bad")

    def test_cross_build_and_wrong_architecture_are_rejected(self):
        require_native("arm64", system="darwin", machine="arm64")
        require_native("x86_64", system="darwin", machine="x86_64")
        for arch, system, machine in (("arm64", "win32", "AMD64"),
                                      ("arm64", "darwin", "x86_64"),
                                      ("universal2", "darwin", "arm64")):
            with self.subTest(arch=arch, system=system, machine=machine):
                with self.assertRaises(ValueError):
                    require_native(arch, system=system, machine=machine)

    def test_macho_audit_detects_homebrew_and_build_python_dependencies(self):
        listing = """/tmp/YouTube Downloader.app/Contents/Frameworks/tools/ffmpeg:
    /usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)
    /System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation (compatibility version 1.0.0)
    @rpath/libavcodec.62.dylib (compatibility version 62.0.0)
    /opt/homebrew/opt/libvpx/lib/libvpx.11.dylib (compatibility version 1.0.0)
    /Library/Frameworks/Python.framework/Versions/3.12/Python (compatibility version 3.12.0)
"""
        self.assertEqual(external_absolute_dependencies(listing), [
            "/opt/homebrew/opt/libvpx/lib/libvpx.11.dylib",
            "/Library/Frameworks/Python.framework/Versions/3.12/Python",
        ])


if __name__ == "__main__":
    unittest.main()
