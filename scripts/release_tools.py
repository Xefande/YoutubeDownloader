"""Build and verify an auditable Windows release from the canonical checkout.

The build is repeatable from pinned inputs; PyInstaller output is not claimed to
be byte-for-byte reproducible. Source and binary hashes identify each artifact.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_archive import (archive_release, files_in, publish_release, sha256,
                                     verify_archive, verify_inventory, write_manifest)
from scripts.windows_smoke import smoke_archived_install
from scripts.release_evidence import check_smoke
from scripts.release_setup import build_setup, validate_setup
from yt_downloader import __version__
from yt_downloader.branding import APP_ID, APP_NAME, WINDOW_TITLE

TOOLS = ("deno.exe", "ffmpeg.exe", "ffprobe.exe", "ffplay.exe")
PUBLISHER_NAME = "Xefande"
PUBLISHER_CERT_SHA256 = "b4efcdf54727dfb7e61772e04224cd467f7b93f622b6a57449cb6ac7ca49c6b4"
SIGNED_FILES = ("app/YTDownloader.exe", "install.ps1", "shortcuts.ps1")
SHORTCUT_ICON = "YouTube-Downloader.ico"
APP_FILES = (
    "YTDownloader.exe", "vod_downloader.config.json", "release-info.json", SHORTCUT_ICON, *TOOLS,
)
PACKAGE_FILES = (
    "Install.cmd", "Uninstall.cmd", "install.ps1", "shortcuts.ps1", "README.txt", "publisher.cer",
    "PROJECT_README.md", "README.md", "CHANGELOG.md", "RELEASE_NOTES_HU.md",
    "examples/client_example.py", "examples/ClientExample.cs",
    "examples/agent-stdio.json", "docs/AGENT_INTEGRATION.md", "docs/AGENT_INTEGRATION_HU.md",
    "docs/USER_GUIDE.md", "docs/USER_GUIDE_HU.md",
    "docs/AI_COMMAND.md", "docs/TECHNICAL_GUIDE.md",
    "yt_downloader/assets/logo-256.png", "docs/ARCHITECTURE_HU.md",
    "docs/REFACTOR_AUDIT_1.5.0_HU.md", f"docs/releases/v{__version__}_HU.md",
)
DEFAULT_OUTPUT = ROOT / "_release" / f"v{__version__}"
PACKAGE_NAME = f"YouTube-Downloader-v{__version__}-win64"
ASSETS = ROOT / "yt_downloader" / "assets"
REQUIRED_ASSETS = ("logo.png", "app.ico", "logo-32.png", "logo-48.png", "logo-256.png")
PROVENANCE = ROOT / "buildcore" / "provenance"


def validate_portable_config(path: Path) -> None:
    from dataclasses import asdict
    from yt_downloader.config import AppConfig

    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("Release config must be an object.")
    out_dir = config.get("out_dir")
    if not isinstance(out_dir, str) or not out_dir.strip():
        raise ValueError("Release config output directory is empty.")
    output = PureWindowsPath(out_dir)
    if output.drive or output.root or ".." in output.parts:
        raise ValueError("Release config output directory must stay relative to the app.")
    # A fresh install and missing-config startup must share the same defaults.
    if config != asdict(AppConfig()):
        raise ValueError("Release config differs from AppConfig defaults.")


def validate_payload(app: Path, *, require_release_info: bool = True) -> None:
    names = APP_FILES if require_release_info else ("vod_downloader.config.json", *TOOLS)
    for name in names:
        path = app / name
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing or empty release payload: {path}")
    validate_portable_config(app / "vod_downloader.config.json")
    if require_release_info:
        info = json.loads((app / "release-info.json").read_text(encoding="utf-8"))
        if info != release_info():
            raise ValueError("Installed release metadata differs from source identity or runtime dependency.")
        if (app / SHORTCUT_ICON).read_bytes() != (ASSETS / "app.ico").read_bytes():
            raise ValueError("Installed shortcut icon differs from the chosen application icon.")


def release_info() -> dict:
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    match = re.search(r"^yt-dlp(?:\[[^]]+\])?==([^\s;]+)", requirements, re.MULTILINE)
    if match is None:
        raise ValueError("A pinned yt-dlp version is required for installation metadata.")
    return {"schema_version": 1, "name": APP_NAME, "window_title": WINDOW_TITLE, "app_id": APP_ID, "version": __version__,
            "bundled_yt_dlp_version": match.group(1)}


def verify_manifest(folder: Path) -> dict:
    metadata = json.loads((folder / "release.json").read_text(encoding="utf-8"))
    if metadata.get("version") != __version__:
        raise ValueError("Release manifest version does not match application version.")
    if metadata.get("name") != APP_NAME or metadata.get("app_id") != APP_ID:
        raise ValueError("Release manifest application identity does not match.")
    if metadata.get("window_title") != WINDOW_TITLE:
        raise ValueError("Release manifest window title does not match.")
    if not re.fullmatch(r"[0-9a-f]{40}", metadata.get("source_commit", "")):
        raise ValueError("Release manifest must record a complete source commit.")
    if metadata.get("source_dirty") is not False:
        raise ValueError("Release must be built from a clean source checkout.")
    if (metadata.get("public_google_desktop_client") is not True
            or metadata.get("google_audience") not in ("testing", "production")):
        raise ValueError("The signed release must declare its embedded Google Desktop client and audience.")
    verify_inventory(folder, metadata)
    return metadata


def validate_executable_version(path: Path) -> None:
    import pefile

    with pefile.PE(str(path), fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        if pe.FILE_HEADER.Machine != 0x8664:
            raise ValueError("Release executable must target Windows x64.")
        values = {}
        for info in getattr(pe, "FileInfo", []):
            for item in info:
                for table in getattr(item, "StringTable", []):
                    values.update(table.entries)
        expected = __version__.encode("ascii")
        if values.get(b"ProductVersion") != expected or values.get(b"FileVersion") != expected:
            raise ValueError("Executable version metadata does not match application version.")
        if values.get(b"ProductName") != APP_NAME.encode() or values.get(b"FileDescription") != APP_NAME.encode():
            raise ValueError("Executable display name does not match application branding.")
        if values.get(b"CompanyName") != PUBLISHER_NAME.encode("ascii"):
            raise ValueError("Executable publisher metadata does not match application branding.")
        fixed = pe.VS_FIXEDFILEINFO[0]
        actual = (fixed.FileVersionMS >> 16, fixed.FileVersionMS & 0xFFFF,
                  fixed.FileVersionLS >> 16, fixed.FileVersionLS & 0xFFFF)
        product = (fixed.ProductVersionMS >> 16, fixed.ProductVersionMS & 0xFFFF,
                   fixed.ProductVersionLS >> 16, fixed.ProductVersionLS & 0xFFFF)
        if actual != windows_version(__version__) or product != windows_version(__version__):
            raise ValueError("Executable numeric Windows version does not match application version.")


def icon_frames(path: Path) -> list[bytes]:
    """Read raw ICO image frames; these exact bytes must appear in the EXE."""
    data = path.read_bytes()
    if len(data) < 6:
        raise ValueError("Icon file is incomplete.")
    reserved, kind, count = struct.unpack_from("<HHH", data)
    if reserved != 0 or kind != 1 or count < 2 or len(data) < 6 + count * 16:
        raise ValueError("Release icon must be a valid multi-size ICO.")
    frames = []
    sizes = set()
    for index in range(count):
        width, height, colors, reserved, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", data, 6 + index * 16)
        if offset < 6 + count * 16 or size == 0 or offset + size > len(data):
            raise ValueError("Icon image frame exceeds the icon file.")
        sizes.add((width or 256, height or 256))
        frames.append(data[offset:offset + size])
    if not {(16, 16), (32, 32), (48, 48), (256, 256)}.issubset(sizes):
        raise ValueError("Release icon must include 16, 32, 48 and 256 pixel sizes.")
    return frames


def verify_embedded_client(archive, audience, expected=None):
    """Verify the actual one-file payload, not just the build flags or a local vault."""
    from yt_downloader import google_channel
    from yt_downloader.contracts import AppError

    names = [name for name in archive.toc
             if PureWindowsPath(name).name.casefold() == "google_desktop_public.json"]
    if len(names) != 1 or names[0].replace("\\", "/") != "yt_downloader/google_desktop_public.json":
        raise ValueError("Missing or duplicate embedded Google Desktop configuration.")
    raw = archive.extract(names[0])
    try:
        _, packaged = google_channel.parse_publisher_settings(raw)
    except AppError:
        raise ValueError("Invalid embedded Google Desktop configuration.") from None
    if packaged != audience or (expected is not None and raw != expected):
        raise ValueError("Embedded Google client differs from the declared build input.")


def validate_embedded_branding(executable: Path, audience: str, expected=None) -> None:
    import pefile
    from PyInstaller.archive.readers import CArchiveReader

    expected_frames = icon_frames(ASSETS / "app.ico")
    with pefile.PE(str(executable), fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        frames = []
        for resource_type in pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if resource_type.id != pefile.RESOURCE_TYPE["RT_ICON"]:
                continue
            for resource_id in resource_type.directory.entries:
                for language in resource_id.directory.entries:
                    item = language.data.struct
                    frames.append(pe.get_data(item.OffsetToData, item.Size))
        if sorted(frames) != sorted(expected_frames):
            raise ValueError("Executable icon resources differ from the chosen application icon.")
    archive = CArchiveReader(str(executable))
    verify_embedded_client(archive, audience, expected)
    embedded = {name.replace("\\", "/"): name for name in archive.toc}
    for path in (ROOT / "yt_downloader" / "api_v1").glob("*.json"):
        name = f"yt_downloader/api_v1/{path.name}"
        if name not in embedded or archive.extract(embedded[name]) != path.read_bytes():
            raise ValueError(f"Missing or changed embedded API file: {name}")
    for name in REQUIRED_ASSETS:
        if not (ASSETS / name).is_file():
            raise ValueError(f"Missing application branding asset: {name}")
    for path in files_in(ASSETS):
        name = f"yt_downloader/assets/{path.relative_to(ASSETS).as_posix()}"
        if name not in embedded or archive.extract(embedded[name]) != path.read_bytes():
            raise ValueError(f"Executable is missing or changed a branding asset: {name}")
    # EJS scripts are runtime inputs used by current yt-dlp's YouTube extractor.
    import yt_dlp_ejs
    ejs_root = Path(yt_dlp_ejs.__file__).parent
    scripts = sorted(ejs_root.rglob("*.js"))
    if not scripts:
        raise ValueError("The installed yt-dlp EJS package has no solver scripts.")
    for path in scripts:
        name = f"yt_dlp_ejs/{path.relative_to(ejs_root).as_posix()}"
        if name not in embedded or archive.extract(embedded[name]) != path.read_bytes():
            raise ValueError(f"Executable is missing or changed a bundled EJS script: {name}")


def validate_provenance(app: Path, provenance: Path) -> None:
    for name in ("tools.json", "runtime-dependencies.json", "vendor/FFmpeg-LICENSE.txt",
                 "vendor/FFmpeg-README.txt", "vendor/Deno-LICENSE.md", "vendor/sources.json"):
        if not (provenance / name).is_file() or (provenance / name).stat().st_size == 0:
            raise ValueError(f"Missing release provenance or vendor notice: {name}")
    tools = json.loads((provenance / "tools.json").read_text(encoding="utf-8"))
    binaries = {item["name"]: item["sha256"] for item in tools["binaries"]}
    if set(binaries) != set(TOOLS):
        raise ValueError("Tool provenance does not describe all bundled binaries.")
    for name, digest in binaries.items():
        if sha256(app / name) != digest:
            raise ValueError(f"Bundled {name} differs from its verified vendor provenance.")
    packages = json.loads((provenance / "runtime-dependencies.json").read_text(encoding="utf-8"))["packages"]
    for package in packages:
        if importlib.metadata.version(package["name"]) != package["version"]:
            raise ValueError(f"Runtime dependency provenance is stale: {package['name']}")


def validate_build_inputs(tools: Path) -> None:
    # The source launcher's settings belong to its user. The installer ships these defaults.
    validate_portable_config(ROOT / "buildcore/app/vod_downloader.config.json")
    validate_provenance(tools, PROVENANCE)
    for source, embedded in (("tools.json", "bundled-tools.json"),
                             ("runtime-dependencies.json", "bundled-runtime.json")):
        if json.loads((PROVENANCE / source).read_bytes()) != json.loads((ROOT / "yt_downloader/api_v1" / embedded).read_bytes()):
            raise ValueError(f"Stale embedded inventory: {embedded}")


def validate_release(folder: Path, *, expected_client=None) -> dict:
    validate_payload(folder / "app")
    for name in PACKAGE_FILES:
        if not (folder / name).is_file() or (folder / name).stat().st_size == 0:
            raise ValueError(f"Missing or empty release package file: {name}")
    metadata = verify_manifest(folder)
    validate_executable_version(folder / "app" / "YTDownloader.exe")
    validate_embedded_branding(folder / "app" / "YTDownloader.exe", metadata["google_audience"], expected_client)
    packaged_provenance = folder / "provenance"
    for source in files_in(PROVENANCE):
        if source.read_bytes() != (packaged_provenance / source.relative_to(PROVENANCE)).read_bytes():
            raise ValueError(f"Packaged provenance differs from the release source: {source.name}")
    validate_provenance(folder / "app", PROVENANCE)
    signing = metadata.get("signing", {})
    expected = signature_evidence(signing)
    actual = run_authenticode("Verify", folder, signing["certificate_thumbprint"])
    if signature_evidence(actual) != expected:
        raise ValueError("Release signing evidence differs from the actual file signatures.")
    return metadata


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True, encoding="utf-8").strip()


def source_state() -> dict:
    if Path(git("rev-parse", "--show-toplevel")).resolve() != ROOT:
        raise ValueError("Release must use the canonical inner Git repository.")
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Commit source changes before building a release; the canonical repository is dirty.")
    return {"source_commit": git("rev-parse", "HEAD"), "source_dirty": False}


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


def write_version_resource(path: Path) -> None:
    numbers = windows_version(__version__)
    path.write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers!r}, prodvers={numbers!r}, "
        "mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)), kids=["
        "StringFileInfo([StringTable('040904B0', ["
        f"StringStruct('CompanyName', {PUBLISHER_NAME!r}), StringStruct('FileDescription', {APP_NAME!r}), "
        f"StringStruct('FileVersion', '{__version__}'), StringStruct('ProductVersion', '{__version__}'), "
        f"StringStruct('ProductName', {APP_NAME!r}), StringStruct('OriginalFilename', 'YTDownloader.exe')])]), "
        "VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n",
        encoding="utf-8",
    )


def run_authenticode(mode: str, folder: Path | None, thumbprint: str,
                     signtool: Path | None = None,
                     timestamp_server: str = "http://timestamp.digicert.com") -> dict:
    if not re.fullmatch(r"[0-9A-Fa-f]{40}", thumbprint):
        raise ValueError("An existing self-signing certificate thumbprint is required.")
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(ROOT / "scripts" / "authenticode.ps1"), "-Mode", mode,
               "-CertificateThumbprint", thumbprint, "-TimestampServer", timestamp_server]
    if folder is not None:
        command += ["-ReleaseDirectory", str(folder)]
    if signtool is not None:
        command += ["-SignToolPath", str(signtool)]
    # Let Windows PowerShell initialize its own modules instead of inheriting
    # PowerShell 7's incompatible module search path through this Python process.
    environment = {key: value for key, value in os.environ.items() if key.casefold() != "psmodulepath"}
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=240,
                            env=environment)
    if result.returncode:
        raise ValueError(f"Authenticode {mode} failed: {result.stderr.strip() or result.stdout.strip()}")
    return json.loads(result.stdout.lstrip("\ufeff"))


def signature_evidence(report: dict) -> dict:
    """Compare cryptographic proof separately from machine-specific root trust."""
    if (report.get("kind") != "self-signed" or report.get("publisher") != f"CN={PUBLISHER_NAME}" or
            report.get("certificate_file") != "publisher.cer"):
        raise ValueError("Expected explicit self-signed publisher evidence.")
    thumbprint = report.get("certificate_thumbprint", "")
    certificate_hash = report.get("certificate_sha256", "")
    if not re.fullmatch(r"[0-9A-F]{40}", thumbprint) or certificate_hash != PUBLISHER_CERT_SHA256:
        raise ValueError("Invalid signing certificate identity.")
    files = report.get("files", {})
    if set(files) != set(SIGNED_FILES):
        raise ValueError("Signing evidence must cover exactly the application and owned PowerShell scripts.")
    evidence = {}
    for path, item in files.items():
        if (item.get("FileDigestVerified") is not True or item.get("CmsSignatureVerified") is not True or
                item.get("DigestAlgorithm") != "SHA256" or item.get("Thumbprint") != thumbprint or
                item.get("Subject") != f"CN={PUBLISHER_NAME}" or
                not re.fullmatch(r"[0-9a-fA-F]{64}", item.get("FileSha256", ""))):
            raise ValueError(f"Missing or mismatched cryptographic signature proof: {path}")
        evidence[path] = {"sha256": item["FileSha256"].lower(), "thumbprint": item["Thumbprint"]}
    return {"certificate_sha256": certificate_hash, "files": evidence}


def dependency_versions() -> dict[str, str]:
    result = {}
    for path in (ROOT / "requirements.txt", ROOT / "requirements-build.txt"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if "==" not in line or line.lstrip().startswith("#"):
                continue
            name, expected = line.strip().split("==", 1)
            name = name.split("[", 1)[0]
            actual = importlib.metadata.version(name)
            if actual != expected:
                raise ValueError(f"Build dependency {name}: expected {expected}, found {actual}.")
            result[name] = actual
    return result


def tool_versions(tools: Path) -> dict[str, str]:
    result = {}
    for name in TOOLS:
        command = [str(tools / name), "--version" if name == "deno.exe" else "-version"]
        output = subprocess.check_output(command, stderr=subprocess.STDOUT, text=True, encoding="utf-8", timeout=30)
        result[name] = output.splitlines()[0]
    return result


def _public_client_data(source: Path, scratch: Path, audience: str) -> list[str]:
    """Stage only the two native Desktop fields and publisher-declared audience."""
    if not source or not source.is_absolute() or audience not in ("testing", "production"):
        raise ValueError("A dedicated Desktop client and explicit Google audience are required.")
    from yt_downloader import google_channel
    from yt_downloader.contracts import AppError, loads

    try:
        path = source.absolute()
        if path.resolve().is_relative_to(ROOT) or ".." in path.parts:
            raise ValueError
        fields = google_channel.serialize_client(google_channel.read_client(path))
        # The interactive importer ignores unrelated metadata. Publishing is stricter.
        with path.open("rb") as stream:
            data = loads(stream.read(65537).decode("utf-8-sig"))
        allowed = {"client_id", "client_secret", "auth_uri", "token_uri", "project_id",
                   "auth_provider_x509_cert_url", "redirect_uris"}
        if not isinstance(data, dict) or set(data) != {"installed"}:
            raise ValueError
        app = data["installed"]
        if (not isinstance(app, dict) or set(app) - allowed
                or any(app.get(key) != value for key, value in fields.items())
                or app.get("redirect_uris", ["http://localhost"]) != ["http://localhost"]
                or fields["client_secret"].startswith(("AIza", "ya29"))):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, AppError):
        raise ValueError("Provide a distributable Google Desktop OAuth client outside the checkout.") from None
    target = scratch / "google_desktop_public.json"
    with target.open("x", encoding="utf-8") as stream:
        json.dump(dict(fields, audience=audience), stream, separators=(",", ":"))
    return ["--add-data", f"{target}{os.pathsep}yt_downloader"]


def build_release(output: Path, tools: Path, signing_certificate_thumbprint: str,
                  signtool: Path | None = None,
                  timestamp_server: str = "http://timestamp.digicert.com",
                  *, public_google_desktop_client: Path, google_audience: str) -> Path:
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise ValueError("Windows x64 is required to build this release.")
    if sys.version_info[:2] != (3, 12):
        raise ValueError("The release build requires Python 3.12.")
    run_authenticode("Preflight", None, signing_certificate_thumbprint, signtool, timestamp_server)
    state = source_state()
    # Re-check the publishers for every release, including a direct Python build.
    # The offline validator remains usable for a previously built candidate.
    for script in ("refresh_native.py", "refresh_dependencies.py"):
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / script)], check=True, cwd=ROOT, timeout=360)
    dependencies = dependency_versions()
    validate_build_inputs(tools)
    versions = tool_versions(tools)
    for name in REQUIRED_ASSETS:
        if not (ASSETS / name).is_file():
            raise ValueError(f"Missing application branding asset: {name}")
    icon_frames(ASSETS / "app.ico")
    folder = output / PACKAGE_NAME
    if folder.exists() or (folder.parent / f"{folder.name}.zip").exists() or (output / "Setup").exists():
        raise FileExistsError(f"Versioned release already exists: {folder}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".yt-downloader-build-", dir=output.parent) as scratch:
        scratch_path = Path(scratch)
        google_data = _public_client_data(public_google_desktop_client, scratch_path, google_audience)
        expected_client = (scratch_path / "google_desktop_public.json").read_bytes()
        version_file = scratch_path / "version.txt"
        write_version_resource(version_file)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
            "--console", "--hide-console", "hide-early",
            "--name", "YTDownloader", "--version-file", str(version_file),
            "--icon", str(ASSETS / "app.ico"),
            "--add-data", f"{ASSETS}{os.pathsep}yt_downloader/assets",
            "--add-data", f"{ROOT / 'yt_downloader' / 'api_v1'}{os.pathsep}yt_downloader/api_v1",
            *google_data,
            "--collect-data", "jsonschema_specifications",
            "--copy-metadata", "yt-dlp", "--copy-metadata", "yt-dlp-ejs",
            "--hidden-import", "yt_downloader.maintenance",
            "--hidden-import", "packaging.requirements", "--hidden-import", "packaging.version",
            "--distpath", str(scratch_path / "dist"), "--workpath", str(scratch_path / "build"),
            "--specpath", str(scratch_path), str(ROOT / "vod_downloader.py"),
        ], check=True, cwd=ROOT)
        if source_state() != state:
            raise ValueError("Source checkout changed during build; refusing to package it.")
        deliverables = scratch_path / "deliverables"
        staged = deliverables / PACKAGE_NAME
        app = staged / "app"
        app.mkdir(parents=True)
        shutil.copy2(scratch_path / "dist" / "YTDownloader.exe", app / "YTDownloader.exe")
        shutil.copy2(ASSETS / "app.ico", app / SHORTCUT_ICON)
        for name in TOOLS:
            shutil.copy2(tools / name, app / name)
        from dataclasses import asdict
        from yt_downloader.config import AppConfig
        (app / "vod_downloader.config.json").write_text(json.dumps(asdict(AppConfig()), indent=2) + "\n", encoding="utf-8")
        (app / "release-info.json").write_text(json.dumps(release_info(), indent=2) + "\n", encoding="utf-8")
        for name in ("Install.cmd", "Uninstall.cmd", "install.ps1", "shortcuts.ps1", "README.txt"):
            shutil.copy2(ROOT / "buildcore" / name, staged / name)
        shutil.copy2(ROOT / "README.md", staged / "PROJECT_README.md")
        shutil.copy2(ROOT / "README.md", staged / "README.md")
        shutil.copy2(ROOT / "CHANGELOG.md", staged / "CHANGELOG.md")
        shutil.copy2(ROOT / "docs" / "releases" / f"v{__version__}_HU.md", staged / "RELEASE_NOTES_HU.md")
        # Preserve relative Markdown links and the README logo in the extracted ZIP.
        shutil.copytree(ROOT / "docs", staged / "docs")
        (staged / "examples").mkdir()
        for sample in ("client_example.py", "ClientExample.cs"):
            shutil.copy2(ROOT / "scripts" / sample, staged / "examples" / sample)
        shutil.copy2(ROOT / "examples/agent-stdio.json", staged / "examples/agent-stdio.json")
        readme_assets = staged / "yt_downloader" / "assets"
        readme_assets.mkdir(parents=True)
        shutil.copy2(ASSETS / "logo-256.png", readme_assets / "logo-256.png")
        shutil.copytree(PROVENANCE, staged / "provenance")
        signing = run_authenticode("Sign", staged, signing_certificate_thumbprint, signtool, timestamp_server)
        signature_evidence(signing)
        write_manifest(staged, {
            "schema_version": 1, "name": APP_NAME, "window_title": WINDOW_TITLE, "app_id": APP_ID, "version": __version__,
            "target": "windows-x64", **state,
            "public_google_desktop_client": bool(google_data),
            "google_audience": google_audience,
            "built_at_utc": datetime.now(timezone.utc).isoformat(),
            "python": platform.python_version(), "dependencies": dependencies, "tools": versions,
            "branding": {path.name: sha256(path) for path in files_in(ASSETS)},
            "signing": signing,
        })
        metadata = validate_release(staged, expected_client=expected_client)
        archive = archive_release(staged)
        smoke = smoke_archived_install(archive, __version__)
        (deliverables / f"{PACKAGE_NAME}-smoke.json").write_text(json.dumps(smoke, indent=2) + "\n", encoding="utf-8")
        check_smoke(staged, metadata, state, __version__)
        build_setup(staged, archive, metadata, run_authenticode, signtool, timestamp_server)
        validate_setup(staged, metadata, run_authenticode)
        if source_state() != state:
            raise ValueError("Source checkout changed before publication.")
        publish_release(deliverables, output, PACKAGE_NAME)
    archive = output / archive.name
    print(f"Release validation OK: {folder}\nRelease archive: {archive}\nSHA256: {sha256(archive)}")
    return folder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    build.add_argument("--tools", type=Path, default=ROOT / "buildcore" / "app")
    build.add_argument("--signing-certificate-thumbprint", required=True)
    build.add_argument("--signtool", type=Path)
    build.add_argument("--public-google-desktop-client", type=Path, metavar="PATH", required=True,
                       help="Embed a distributable public Google Desktop OAuth client from outside the checkout.")
    build.add_argument("--google-audience", required=True, choices=("testing", "production"),
                       help="Declare the Google project audience. This does not publish an OAuth app.")
    build.add_argument("--timestamp-server", default="http://timestamp.digicert.com")
    validate = commands.add_parser("validate")
    target = validate.add_mutually_exclusive_group()
    target.add_argument("--release", type=Path)
    target.add_argument("--inputs-only", action="store_true", help="Check build inputs without validating a previous build.")
    args = parser.parse_args()
    try:
        if args.command == "build":
            build_release(args.output.resolve(), args.tools.resolve(), args.signing_certificate_thumbprint,
                          args.signtool, args.timestamp_server, public_google_desktop_client=args.public_google_desktop_client,
                          google_audience=args.google_audience)
        elif not args.inputs_only and (args.release or any(DEFAULT_OUTPUT.glob(f"{PACKAGE_NAME}*"))):
            folder = (args.release or DEFAULT_OUTPUT / PACKAGE_NAME).resolve()
            metadata = validate_release(folder)
            verify_archive(folder)
            check_smoke(folder, metadata, source_state(), __version__)
            validate_setup(folder, metadata, run_authenticode)
            print(f"Release, ZIP, SHA-256, clean source and installed smoke verified: {folder}")
            print("Google audience (publisher declaration):", metadata["google_audience"])
            if metadata["google_audience"] == "testing":
                print("TEST ONLY: Google sign-in requires an invited test account. Do not publish this installer.")
        else:
            # Maintains the pre-build payload check; explicitly does not imply release readiness.
            validate_build_inputs(ROOT / "buildcore" / "app")
            print("Payload input validation OK. No installer or release was verified.")
        return 0
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError, importlib.metadata.PackageNotFoundError) as error:
        print(f"Release validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
