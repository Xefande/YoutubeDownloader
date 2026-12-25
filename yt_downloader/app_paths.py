from __future__ import annotations

import sys
import importlib
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path


def get_app_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "YouTube Downloader"
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_default_output_dir() -> str:
    if sys.platform == "darwin":
        return str(Path.home() / "Downloads" / "YouTube Downloader")
    return "downloads"


APP_DIR = get_app_dir()
YTDLP_PYDEPS_DIR = APP_DIR / "_pydeps"
DEFAULT_CONFIG_PATH = APP_DIR / "vod_downloader.config.json"


TOOLS_DIR = ".yt-verified-151"
FAMILIES = {"engine": (), "deno": ("deno.exe",), "ffmpeg": ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")}


def published_tools():
    local = Path(__file__).with_name("api_v1") / "bundled-tools.json"
    if not local.exists() and not getattr(sys, "frozen", False):
        local = Path(__file__).resolve().parents[1] / "buildcore" / "provenance" / "tools.json"
    return json.loads(local.read_bytes())


@lru_cache(maxsize=4096)
def _file_hash(path, identity):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def sha256(path):
    stat = path.stat()
    return _file_hash(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns))


def safe_path(root, path):
    if not path.is_relative_to(root) or path.resolve() != path or path.is_symlink():
        raise ValueError("Unexpected tool path.")
    if path.exists() and not path.is_file() and not path.is_dir():
        raise ValueError("Invalid tool file type.")
    return path


def generation_files(root):
    # Check every path before loading Python code. A partial set cannot become an import source.
    safe_path(root, root)
    return {p.relative_to(root).as_posix(): sha256(p) for p in root.rglob("*")
            if safe_path(root, p).is_file()}


def state_at(app_dir):
    folder = safe_path(app_dir, app_dir / TOOLS_DIR)
    path = safe_path(app_dir, folder / "active.json")
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or set(data) - FAMILIES.keys():
        raise ValueError("Unknown tool component.")
    return data


def resolve_component(app_dir, family, *, activating=False):
    app_dir = Path(app_dir).resolve()
    journal = safe_path(app_dir, app_dir / TOOLS_DIR / "pending.json")
    if journal.exists() and not activating:
        # A writer died without completing its last post-switch check. Do not execute this family.
        if json.loads(journal.read_bytes())["family"] == family:
            raise ValueError("Interrupted tool activation requires recovery.")
    node = state_at(app_dir).get(family)
    manifest = published_tools()
    name = {"engine": "yt-dlp", "ffmpeg": "FFmpeg", "deno": "Deno"}[family]
    stamp = next(t["version"] for t in manifest["artifacts"] if t["tool"] == name).lstrip("v")
    if node is not None:
        if not isinstance(node, dict) or not re.fullmatch(r"[a-f0-9]{32}", node.get("generation", "")):
            raise ValueError("Malformed tool generation.")
        # A previous installation's updates survive repair and reinstall. Keep
        # their files for rollback, but never let them mask a newer package.
        from packaging.version import Version
        if Version(str(node["version"])) < Version(stamp):
            node = None
    if node is not None:
        directory = safe_path(app_dir, app_dir / TOOLS_DIR / node["generation"])
        if not directory.is_dir() or generation_files(directory) != node.get("files"):
            raise ValueError("The active component needs repair.")
        if family != "engine" and set(node["files"]) != set(FAMILIES[family]):
            raise ValueError("Incomplete native tool family.")
        return directory, node["version"], "verified"
    if family == "engine":
        return None, stamp, "bundled"
    directory = app_dir
    if not getattr(sys, "frozen", False) and app_dir == get_app_dir() and not any(
            (directory / f).exists() for f in FAMILIES[family]):
        directory = app_dir / "buildcore" / "app"
    hashes = {b["name"]: b["sha256"] for b in manifest["binaries"]}
    for filename in FAMILIES[family]:
        path = safe_path(app_dir, directory / filename)
        if not path.is_file() or sha256(path) != hashes[filename]:
            raise ValueError("Missing or unrecognized factory component.")
    return directory, stamp, "bundled"


def get_tool_path(name: str, app_dir: Path | None = None) -> Path:
    """Prefer user-installed tools without writing into a macOS application bundle."""
    directory = APP_DIR if app_dir is None else app_dir
    filename = f"{name}.exe" if sys.platform == "win32" else name
    local_tool = directory / filename
    if sys.platform == "win32" and (directory == APP_DIR or (directory / TOOLS_DIR).exists()):
        family = "deno" if name == "deno" else "ffmpeg"
        if filename in FAMILIES[family]:
            try:
                root, _, _ = resolve_component(directory, family)
                return root / filename
            except (OSError, ValueError, KeyError, TypeError):
                return directory / TOOLS_DIR / "disabled" / filename
    if sys.platform == "darwin" and not local_tool.is_file():
        resources = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        return resources / "tools" / filename
    return local_tool


DENO_EXE = get_tool_path("deno")
FFMPEG_EXE = get_tool_path("ffmpeg")
FFPROBE_EXE = get_tool_path("ffprobe")
FFPLAY_EXE = get_tool_path("ffplay")


def ensure_pydeps_first_on_syspath(pydeps_dir: Path = YTDLP_PYDEPS_DIR) -> None:
    if pydeps_dir.is_dir():
        p = str(pydeps_dir)
        sys.path[:] = [entry for entry in sys.path if entry != p]
        sys.path.insert(0, p)


_active_override: tuple[Path, int, int] | None = None


def _override_identity(directory: Path) -> tuple[Path, int, int] | None:
    try:
        info = (directory / "yt_dlp/__init__.py").stat()
    except FileNotFoundError:
        return None
    return (directory.resolve(), info.st_ino, info.st_mtime_ns)


def use_verified_engine(directory):
    """Choose one engine pair at worker startup. Never mix generations in a running job."""
    global _active_override
    os.environ["YTDLP_NO_PLUGINS"] = "1"
    identity = _override_identity(directory) if directory else None
    if identity != _active_override and ("yt_dlp" in sys.modules or "yt_dlp_ejs" in sys.modules):
        raise ImportError("A fresh worker is required for the selected engine.")
    if directory:
        if not identity or not (directory / "yt_dlp_ejs" / "__init__.py").is_file():
            raise ImportError("Incomplete engine generation.")
        # Install ahead of a frozen importer's bundled modules for this worker only.
        if identity != _active_override:
            class EngineFinder:
                @staticmethod
                def find_spec(fullname, path=None, target=None):
                    if fullname in ("yt_dlp", "yt_dlp_ejs"):
                        return importlib.machinery.PathFinder.find_spec(fullname, [str(directory)])
                    return None

            sys.meta_path.insert(0, EngineFinder)
            sys.dont_write_bytecode = True
            _active_override = identity
    import yt_dlp
    import yt_dlp_ejs
    if directory and any(not Path(m.__file__).resolve().is_relative_to(directory) for m in (yt_dlp, yt_dlp_ejs)):
        raise ImportError("Unexpected engine source.")
    return yt_dlp


def get_yt_dlp(pydeps_dir: Path = YTDLP_PYDEPS_DIR):
    if sys.platform == "win32" and pydeps_dir == YTDLP_PYDEPS_DIR:
        directory, _, _ = resolve_component(APP_DIR, "engine")
        return use_verified_engine(directory)
    if _override_identity(pydeps_dir) != _active_override:
        return reload_yt_dlp(pydeps_dir)
    ensure_pydeps_first_on_syspath(pydeps_dir)
    import yt_dlp  # type: ignore

    return yt_dlp


def reload_yt_dlp(pydeps_dir: Path = YTDLP_PYDEPS_DIR, *, expected_version: str | None = None):
    global _active_override
    previous_path = sys.path.copy()
    if _active_override and _active_override[0] != pydeps_dir.resolve():
        sys.path[:] = [entry for entry in sys.path if entry != str(_active_override[0])]
    ensure_pydeps_first_on_syspath(pydeps_dir)
    previous = {key: value for key, value in sys.modules.copy().items()
                if key == "yt_dlp" or key.startswith("yt_dlp.")}
    for key in previous:
        del sys.modules[key]
    importlib.invalidate_caches()
    try:
        active = importlib.import_module("yt_dlp")
        if expected_version is not None:
            version = active.version.__version__
            # PyPI normalizes leading zeros in yt-dlp's calendar versions.
            if (Path(active.__file__).resolve() != (pydeps_dir / "yt_dlp/__init__.py").resolve()
                    or tuple(map(int, version.split("."))) != tuple(map(int, expected_version.split(".")))
                    or not callable(getattr(active, "YoutubeDL", None))):
                raise ImportError(f"The installed engine does not match the requested yt-dlp {expected_version}.")
        _active_override = _override_identity(pydeps_dir)
        return active
    except Exception:
        # Keep the currently working engine usable if a replacement cannot load.
        for key in list(sys.modules):
            if key == "yt_dlp" or key.startswith("yt_dlp."):
                del sys.modules[key]
        sys.modules.update(previous)
        sys.path[:] = previous_path
        raise
