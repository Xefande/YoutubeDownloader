"""Build the portable Windows application with the pinned dependencies."""
from __future__ import annotations

import importlib.metadata
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent


def windows_version(version: str) -> tuple[int, int, int, int]:
    """Map a patch revision letter to the fourth Windows version component."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)([a-z]?)", version)
    if match is None:
        raise ValueError(f"Unsupported release version: {version}")
    major, minor, patch, revision = match.groups()
    numbers = (int(major), int(minor), int(patch), ord(revision) - ord("a") + 1 if revision else 0)
    if any(number > 65535 for number in numbers):
        raise ValueError("Windows version components must fit in 16 bits.")
    return numbers


def build() -> Path:
    if (sys.platform != "win32" or sys.version_info[:2] != (3, 12)
            or struct.calcsize("P") != 8 or platform.machine().lower() not in {"amd64", "x86_64"}):
        raise ValueError("Build requires Windows x64 and Python 3.12 x64.")
    for filename in ("requirements.txt", "requirements-build.txt"):
        for line in (ROOT / filename).read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith(("#", "-r ")):
                continue
            name, expected = line.strip().split("==", 1)
            actual = importlib.metadata.version(name.split("[", 1)[0])
            if actual != expected:
                raise ValueError(f"{name}: expected {expected}, found {actual}. Run Build.cmd.")

    from yt_downloader import __version__
    from yt_downloader.branding import APP_NAME

    assets = ROOT / "yt_downloader" / "assets"
    for name in ("app.ico", "logo-32.png", "logo-48.png", "logo-256.png"):
        if not (assets / name).is_file():
            raise ValueError(f"Missing application artwork: {name}")
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    version_file = work / "version.txt"
    numbers = windows_version(__version__)
    version_file.write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers!r}, prodvers={numbers!r}, "
        "mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)), kids=["
        "StringFileInfo([StringTable('040904B0', ["
        f"StringStruct('CompanyName', 'Xefande'), StringStruct('FileDescription', {APP_NAME!r}), "
        f"StringStruct('FileVersion', '{__version__}'), StringStruct('ProductVersion', '{__version__}'), "
        f"StringStruct('ProductName', {APP_NAME!r}), StringStruct('OriginalFilename', 'YTDownloader.exe')])]), "
        "VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n",
        encoding="utf-8",
    )
    dist = ROOT / "dist"
    resources = {
        "docs": [ROOT / "docs" / name for name in (
            "USER_GUIDE.md", "USER_GUIDE_HU.md", "AGENT_INTEGRATION.md",
            "AGENT_INTEGRATION_HU.md", "AI_COMMAND.md", "TECHNICAL_GUIDE.md",
        )],
        "examples": [
            ROOT / "scripts" / "client_example.py",
            ROOT / "scripts" / "ClientExample.cs",
            ROOT / "examples" / "agent-stdio.json",
        ],
    }
    for files in resources.values():
        for source in files:
            if not source.is_file():
                raise FileNotFoundError(source)
    subprocess.run([
        sys.executable, "-B", "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
        "--console", "--hide-console", "hide-early",
        "--name", "YTDownloader", "--version-file", str(version_file),
        "--icon", str(assets / "app.ico"),
        "--add-data", f"{assets}{os.pathsep}yt_downloader/assets",
        "--add-data", f"{ROOT / 'yt_downloader' / 'api_v1'}{os.pathsep}yt_downloader/api_v1",
        "--collect-data", "jsonschema_specifications",
        "--copy-metadata", "yt-dlp", "--copy-metadata", "yt-dlp-ejs",
        "--hidden-import", "yt_downloader.maintenance",
        "--hidden-import", "packaging.requirements", "--hidden-import", "packaging.version",
        "--distpath", str(dist), "--workpath", str(work / "pyinstaller"),
        "--specpath", str(work), str(ROOT / "vod_downloader.py"),
    ], check=True, cwd=ROOT)
    executable = dist / "YTDownloader.exe"
    if not executable.is_file():
        raise FileNotFoundError(f"Build did not produce {executable}")
    for folder, files in resources.items():
        destination = dist / folder
        destination.mkdir(exist_ok=True)
        for source in files:
            shutil.copy2(source, destination / source.name)
    return executable


if __name__ == "__main__":
    try:
        result = build()
    except (OSError, ValueError, subprocess.SubprocessError, importlib.metadata.PackageNotFoundError) as error:
        print(f"Build failed: {error}", file=sys.stderr)
        raise SystemExit(1)
    print(f"Build complete: {result}")
    print("Deno and FFmpeg are not included. Use Update tools in the app before the first download.")
