"""Build and verify a native, self-contained macOS .app and versioned ZIP."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from yt_downloader import __version__

APP_NAME = "YouTube Downloader"
TOOLS = ("deno", "ffmpeg", "ffprobe")


def macos_versions(version: str) -> tuple[str, str]:
    """Keep Apple version fields numeric while retaining the app's letter revision."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)([a-z]?)", version)
    if not match:
        raise ValueError(f"Unsupported release version: {version}")
    major, minor, patch = map(int, match.groups()[:3])
    revision = ord(match[4]) - ord("a") + 1 if match[4] else 0
    return f"{major}.{minor}.{patch}", f"{major}.{minor}.{patch * 100 + revision}"


def require_native(arch: str, *, system: str | None = None, machine: str | None = None) -> None:
    if (system or sys.platform) != "darwin":
        raise ValueError("A native macOS machine is required; PyInstaller cannot cross-build from Windows.")
    if arch not in {"arm64", "x86_64"} or (machine or platform.machine()).lower() != arch:
        raise ValueError(f"Use native {arch} Python and tools on the matching macOS architecture.")


def run(*command: str, **kwargs) -> str:
    result = subprocess.run(list(command), check=True, capture_output=True, text=True,
                            encoding="utf-8", timeout=kwargs.pop("timeout", 60), **kwargs)
    return result.stdout.strip()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_state() -> dict:
    top = Path(run("git", "-C", str(ROOT), "rev-parse", "--show-toplevel")).resolve()
    if top != ROOT:
        raise ValueError("Build from the application Git repository, not its outer gitlink.")
    if run("git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Commit the source changes before building a release.")
    return {"source_commit": run("git", "-C", str(ROOT), "rev-parse", "HEAD"), "source_dirty": False}


def dependency_versions() -> dict:
    versions = {}
    for filename in ("requirements.txt", "requirements-build-macos.txt"):
        for line in (ROOT / filename).read_text(encoding="utf-8").splitlines():
            if not line or line.startswith(("#", "-r")):
                continue
            name, expected = line.split("==", 1)
            name = name.split("[", 1)[0]
            actual = importlib.metadata.version(name)
            if actual != expected:
                raise ValueError(f"{name}: expected {expected}, found {actual}.")
            versions[name] = actual
    return versions


def make_icon(scratch: Path) -> Path:
    iconset = scratch / "YouTubeDownloader.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            suffix = "@2x" if scale == 2 else ""
            run("/usr/bin/sips", "-z", str(size * scale), str(size * scale),
                str(ROOT / "yt_downloader/assets/logo.png"), "--out", str(iconset / f"icon_{size}x{size}{suffix}.png"))
    icon = scratch / "YouTubeDownloader.icns"
    run("/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icon))
    return icon


def write_spec(scratch: Path, arch: str, tools: dict[str, Path], versions: dict) -> Path:
    launcher = ROOT / "vod_downloader.py"
    short_version, build_version = macos_versions(__version__)
    info = {"CFBundleShortVersionString": short_version, "CFBundleVersion": build_version,
            "CFBundleGetInfoString": f"{APP_NAME} {__version__} by Xefande", "AppVersion": __version__,
            "NSHighResolutionCapable": True, "NSPrincipalClass": "NSApplication"}
    icon = make_icon(scratch)
    release_info = scratch / "release-info.json"
    release_info.write_text(json.dumps({"version": __version__, "platform": "macos", "arch": arch,
                                       "dependencies": versions}, indent=2) + "\n", encoding="utf-8")
    datas = [(str(ROOT / "yt_downloader/assets"), "yt_downloader/assets"), (str(release_info), ".")]
    spec = scratch / "YouTubeDownloader.spec"
    spec.write_text(
        "from PyInstaller.utils.hooks import collect_data_files, copy_metadata\n"
        f"datas = {datas!r} + collect_data_files('yt_dlp_ejs')\n"
        "for package in ('yt-dlp', 'yt-dlp-ejs'):\n"
        "    datas += copy_metadata(package, recursive=True)\n"
        f"a = Analysis([{str(launcher)!r}], pathex={[str(ROOT)]!r}, "
        f"binaries={[(str(path), 'tools') for path in tools.values()]!r}, datas=datas, "
        "hiddenimports=['yt_dlp_ejs'], hookspath=[], runtime_hooks=[], excludes=[])\n"
        "pyz = PYZ(a.pure)\n"
        f"exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name={APP_NAME!r}, "
        f"console=False, target_arch={arch!r}, codesign_identity='-', entitlements_file=None)\n"
        f"coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name={APP_NAME!r})\n"
        f"app = BUNDLE(coll, name={APP_NAME + '.app'!r}, icon={str(icon)!r}, "
        f"bundle_identifier='com.xefande.youtubedownloader', info_plist={info!r})\n", encoding="utf-8")
    return spec


def external_absolute_dependencies(otool_output: str) -> list[str]:
    dependencies = []
    for line in otool_output.splitlines()[1:]:
        value = line.strip().split(" (", 1)[0]
        if value.startswith("/") and not value.startswith(("/usr/lib/", "/System/Library/")):
            dependencies.append(value)
    return dependencies


def audit_bundle(app: Path, arch: str) -> dict:
    """Reject missing architectures and links back to Homebrew or the build Python."""
    count = 0
    minimum = (11, 0, 0) if arch == "arm64" else (10, 15, 0)
    for path in sorted(app.rglob("*")):
        if path.is_symlink():
            if not path.resolve().is_relative_to(app.resolve()) or not path.exists():
                raise ValueError(f"Broken or escaping bundle symlink: {path}")
            continue
        if not path.is_file() or "Mach-O" not in run("/usr/bin/file", "-b", str(path)):
            continue
        count += 1
        if arch not in run("/usr/bin/lipo", "-archs", str(path)).split():
            raise ValueError(f"Bundled binary has the wrong architecture: {path}")
        dependencies = run("/usr/bin/otool", "-L", str(path))
        external = external_absolute_dependencies(dependencies)
        if external:
            raise ValueError(f"Bundled binary depends on external build-machine libraries: {path}: {external}")
        commands = run("/usr/bin/otool", "-l", str(path))
        for command in re.split(r"Load command \d+", commands):
            if "LC_RPATH" in command:
                rpath = re.search(r"\bpath (.+) \(offset", command)
                if rpath and rpath[1].startswith("/") and not rpath[1].startswith(("/usr/lib/", "/System/Library/")):
                    raise ValueError(f"Bundled binary retains an external runtime search path: {path}: {rpath[1]}")
            pattern = (r"\bminos ([\d.]+)" if "LC_BUILD_VERSION" in command else
                       r"\bversion ([\d.]+)" if "LC_VERSION_MIN_MACOSX" in command else None)
            match = re.search(pattern, command) if pattern else None
            if match:
                parts = tuple(map(int, match[1].split(".")))
                minimum = max(minimum, (parts + (0, 0, 0))[:3])
    if not count:
        raise ValueError("The application bundle contains no Mach-O binaries.")
    return {"mach_o_files": count, "minimum_macos": ".".join(map(str, minimum)),
            "external_absolute_dependencies": []}


def packaged_smoke(app: Path, scratch: Path) -> dict:
    home = scratch / "smoke-home"
    home.mkdir(exist_ok=True)
    report_path = scratch / "smoke.json"
    report_path.unlink(missing_ok=True)
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("PYTHON", "DYLD_", "DENO_")) and key not in {"VIRTUAL_ENV", "CONDA_PREFIX"}}
    environment.update({"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
    environment["DENO_NO_UPDATE_CHECK"] = "1"
    executable = app / "Contents/MacOS" / APP_NAME
    result = subprocess.run([str(executable), "--smoke-test", str(report_path)], env=environment,
                            cwd=home, capture_output=True, text=True, timeout=180)
    if not report_path.is_file():
        raise ValueError(f"Packaged smoke check produced no report: {result.stderr[-4000:]}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if result.returncode or report.get("ok") is not True:
        raise ValueError(f"Packaged smoke check failed: {report}")
    return report


def build(args: argparse.Namespace) -> Path:
    require_native(args.arch)
    if sys.version_info[:2] != (3, 12):
        raise ValueError("The macOS release build requires Python 3.12 with Tkinter.")
    state = source_state()
    versions = dependency_versions()
    tools = {}
    tool_info = {}
    for name in TOOLS:
        path = getattr(args, name) or (args.tools_dir / name if args.tools_dir else None)
        if path is None or not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"Supply an executable {name} with --tools-dir or --{name}.")
        path = path.resolve()
        if args.arch not in run("/usr/bin/lipo", "-archs", str(path)).split():
            raise ValueError(f"{name} does not contain native {args.arch} code.")
        tools[name] = path
        tool_info[name] = {"version": run(str(path), "--version" if name == "deno" else "-version").splitlines()[0],
                           "input_sha256": sha256(path)}
    provenance = None
    if args.tools_dir and (args.tools_dir / "tools.json").is_file():
        provenance = json.loads((args.tools_dir / "tools.json").read_text(encoding="utf-8"))
        recorded = {item["name"]: item["sha256"] for item in provenance["binaries"]}
        if recorded != {name: item["input_sha256"] for name, item in tool_info.items()}:
            raise ValueError("Tool input hashes differ from tools.json; prepare the tools again.")
    package_name = f"YouTube-Downloader-v{__version__}-macos-{args.arch}"
    output = args.output.resolve()
    archive = output / f"{package_name}.zip"
    final_files = [archive, archive.with_suffix(".zip.sha256"), output / f"{package_name}.json"]
    if any(path.exists() for path in final_files):
        raise FileExistsError(f"Release already exists; choose a different --output directory: {archive}")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="yt-macos-build-") as temporary:
        scratch = Path(temporary)
        spec = write_spec(scratch, args.arch, tools, versions)
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath",
                        str(scratch / "dist"), "--workpath", str(scratch / "work"), str(spec)],
                       check=True, cwd=ROOT, timeout=1800)
        package = scratch / package_name
        package.mkdir()
        app = package / f"{APP_NAME}.app"
        shutil.copytree(scratch / "dist" / app.name, app, symlinks=True)
        audit = audit_bundle(app, args.arch)
        plist = app / "Contents/Info.plist"
        info = plistlib.loads(plist.read_bytes())
        info["LSMinimumSystemVersion"] = audit["minimum_macos"]
        plist.write_bytes(plistlib.dumps(info))
        run("/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(app), timeout=180)
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", str(app), timeout=180)
        smoke = packaged_smoke(app, scratch)
        if source_state() != state:
            raise ValueError("Source checkout changed during the build.")
        (package / "README.txt").write_text(
            f"{APP_NAME} {__version__} — macOS {args.arch}\n\n"
            f"Requires macOS {audit['minimum_macos']} or newer.\n"
            "Drag YouTube Downloader.app to Applications and open it.\n"
            "Settings are stored in ~/Library/Application Support/YouTube Downloader.\n"
            "Python, yt-dlp, Deno, FFmpeg and FFprobe are included.\n"
            "This build is ad-hoc signed and is not Apple-notarized.\n"
            "Deno source/license: https://github.com/denoland/deno\n"
            "FFmpeg source/license: https://ffmpeg.org/legal.html\n", encoding="utf-8")
        if args.tools_dir and (args.tools_dir / "licenses").is_dir():
            shutil.copytree(args.tools_dir / "licenses", package / "ThirdPartyLicenses")
        if provenance is not None:
            (package / "tools.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
        manifest = {"schema_version": 1, "name": APP_NAME, "version": __version__, "target": f"macos-{args.arch}",
                    **state, "built_at_utc": datetime.now(timezone.utc).isoformat(),
                    "python": platform.python_version(), "dependencies": versions, "tools": tool_info,
                    "tool_provenance": "tools.json" if provenance is not None else None,
                    "signing": "ad-hoc", "notarized": False, "bundle_audit": audit, "smoke": smoke}
        (package / "release.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        staged_zip = scratch / archive.name
        run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(package), str(staged_zip), timeout=600)
        unpacked = scratch / "unpacked"
        run("/usr/bin/ditto", "-x", "-k", str(staged_zip), str(unpacked), timeout=600)
        restored = unpacked / package_name / app.name
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", str(restored), timeout=180)
        packaged_smoke(restored, scratch)
        shutil.copy2(staged_zip, archive)
        digest = sha256(archive)
        archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
        manifest["archive"] = {"name": archive.name, "size": archive.stat().st_size, "sha256": digest}
        final_files[2].write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"macOS release verified: {archive}\nSHA256: {digest}")
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", required=True, choices=("arm64", "x86_64"))
    parser.add_argument("--tools-dir", type=Path)
    for name in TOOLS:
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "_release" / f"v{__version__}")
    args = parser.parse_args()
    try:
        build(args)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, importlib.metadata.PackageNotFoundError) as error:
        print(f"macOS build failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
