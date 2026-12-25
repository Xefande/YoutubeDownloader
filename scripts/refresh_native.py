
'''Verify or refresh the Windows x64 release inputs. No application installation or profile access.'''
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from yt_downloader import app_paths, maintenance, update_sources
from yt_downloader.tool_access import tool_access

APP = ROOT / "buildcore" / "app"
ORIGIN = ROOT / "buildcore" / "provenance"
REPORT = ROOT / "_release" / "qa151" / "native"
MANIFEST = ORIGIN / "tools.json"
SOURCES = ORIGIN / "vendor" / "sources.json"
NAMES = {"deno": "Deno", "ffmpeg": "FFmpeg"}
FILES = app_paths.FAMILIES["deno"] + app_paths.FAMILIES["ffmpeg"]
LICENSE_URL = "https://raw.githubusercontent.com/denoland/deno/v{}/LICENSE.md"


def read(path):
    return json.loads(path.read_bytes())


def encode(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode()


def fetch(url, allowed, limit):
    update_sources.verify_source(url, allowed)
    req = urllib.request.Request(url, headers={"User-Agent": "YTDownloader-build"})
    with urllib.request.urlopen(req, timeout=60) as response:
        update_sources.verify_source(response.geturl(), allowed)
        body = response.read(limit + 1)
    if not body or len(body) > limit:
        raise ValueError("Invalid publisher document size.")
    return body


def releases():
    # The runtime and build must agree on URL, upstream channel and digest.
    return {family: update_sources.published_component(family) for family in NAMES}


def compare(current, proposed):
    offer = {a["tool"]: a for a in current["artifacts"]}
    for family, label in NAMES.items():
        before = offer[label]
        v = proposed[family]["version"]
        artifact, = proposed[family]["files"]
        if Version(v) < Version(before["version"]):
            raise ValueError(f"{label} would go backwards. Inspect publisher metadata.")
        if Version(v) == Version(before["version"]) and artifact["sha256"] != before["sha256"]:
            raise ValueError(f"{label} archive was republished under the same version. Review required.")


def binaries(app, manifest):
    expected = {b["name"]: b["sha256"] for b in manifest["binaries"]}
    if set(expected) != set(FILES) or len(manifest["binaries"]) != len(FILES):
        raise ValueError("Incomplete native tool inventory.")
    for name in FILES:
        path = app / name
        if not path.is_file() or path.resolve() != path or app_paths.sha256(path) != expected[name]:
            raise ValueError(f"Unrecognized current input: {name}. Preserved.")
    return expected


def current(app, manifest, candidates):
    binaries(app, manifest)
    pinned = {a["tool"]: a for a in manifest["artifacts"]}
    return all(Version(pinned[label]["version"]) == Version(candidates[family]["version"])
               and pinned[label]["sha256"] == candidates[family]["files"][0]["sha256"]
               for family, label in NAMES.items())


def source_files(stage, offers, cache):
    # Reuse an existing ZIP only after checking the new publisher digest again.
    for family in NAMES:
        artifact, = offers[family]["files"]
        hashed = cache / (artifact["sha256"] + ".zip")
        archive = hashed if hashed.is_file() else cache / artifact["filename"]
        if (archive.parent != cache or archive.resolve() != archive or
                not re.fullmatch(r"[a-zA-Z0-9._+-]+\.zip", archive.name)):
            raise ValueError("Invalid archive cache destination.")
        if not archive.is_file() or archive.is_symlink() or app_paths.sha256(archive) != artifact["sha256"]:
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                archive = maintenance.download(family, artifact, Path(tmp), lambda: None)
                if not hashed.exists():
                    os.rename(archive, hashed)
                archive = hashed
        if archive.resolve() != archive or app_paths.sha256(archive) != artifact["sha256"]:
            raise ValueError("Unexpected local archive.")
        maintenance.stage_native(family, archive, stage)
        if family == "ffmpeg":
            with zipfile.ZipFile(archive) as z:
                for dest, key in [("FFmpeg-README.txt", "README.txt"), ("FFmpeg-LICENSE.txt", "LICENSE")]:
                    entry, = [e for e in z.infolist() if PurePosixPath(e.filename).name == key]
                    if not 0 < entry.file_size <= 1024 * 1024:
                        raise ValueError("Unexpected vendor notice.")
                    (stage / dest).write_bytes(z.read(entry))
    lic = fetch(LICENSE_URL.format(offers["deno"]["version"]), {"raw.githubusercontent.com"}, 64 * 1024)
    if not lic.startswith(b"MIT License") or b"the Deno authors" not in lic:
        raise ValueError("Unrecognized Deno license.")
    (stage / "Deno-LICENSE.md").write_bytes(lic)


def notices(manifest, sources, stage, offers, checked):
    data = json.loads(json.dumps(manifest))
    origins = json.loads(json.dumps(sources))
    header = (stage / "FFmpeg-README.txt").read_text("utf8")
    version = offers["ffmpeg"]["version"]
    if not re.search(rf"(?m)^Version: {re.escape(version)}-essentials_build-www\.gyan\.dev\s*$", header):
        raise ValueError("FFmpeg archive is not the selected Gyan Essentials build.")
    rev = re.search(r"(?m)^Source Code: (https://github\.com/FFmpeg/FFmpeg/commit/[0-9a-f]{10,40})\s*$", header)
    if not rev:
        raise ValueError("FFmpeg source revision missing.")
    origins["FFmpeg"].update(version=version, source_revision=rev[1],
                              official_source_tarball=f"https://ffmpeg.org/releases/ffmpeg-{version}.tar.xz")
    tag = "v" + offers["deno"]["version"]
    origins["Deno"].update(version=tag[1:], release=f"https://github.com/denoland/deno/releases/tag/{tag}",
                           source=f"https://github.com/denoland/deno/tree/{tag}")
    for family, label in NAMES.items():
        old, = [a for a in data["artifacts"] if a["tool"] == label]
        artifact, = offers[family]["files"]
        old.update(version=tag if family == "deno" else version, verified_on=checked, **artifact)
    for entry in data["binaries"]:
        file = stage / entry["name"]
        output = maintenance.native_call(file, "--version" if file.stem == "deno" else "-version").splitlines()[0]
        new = app_paths.sha256(file)
        if new != entry["sha256"]:
            entry["old_sha256"] = entry["sha256"]
        entry.update(sha256=new, version_output=output)
    data["verified_on"] = checked
    data["smoke_checks"] = ["Deno eval and all four version checks passed.",
                            "FFmpeg-generated local H.264 sample verified by FFprobe, 64x48 pixels."]
    return data, origins


def copy_checked(source, dest):
    with source.open("rb") as src, dest.open("xb") as dst:
        shutil.copyfileobj(src, dst)
        dst.flush()
        os.fsync(dst.fileno())
    if app_paths.sha256(dest) != app_paths.sha256(source):
        raise ValueError("File copy did not preserve content.")


def commit(changes, backup):
    # Source inputs only. Preserve the previous complete set and fail safely if a file is locked.
    backup.mkdir()
    for dest in changes:
        if dest.resolve() != dest or not dest.is_file():
            raise ValueError("Unexpected destination.")
        copy_checked(dest, backup / dest.name)
    applied = []
    try:
        for dest, src in changes.items():
            saved = backup / dest.name
            if app_paths.sha256(dest) != app_paths.sha256(saved):
                raise ValueError("Release inputs changed during refresh.")
            expected = app_paths.sha256(src)
            if expected == app_paths.sha256(saved):
                continue
            os.replace(src, dest)
            applied.append(dest)
            if app_paths.sha256(dest) != expected:
                raise ValueError("Publication failed.")
    except BaseException:
        for dest in reversed(applied):
            undo = changes[dest].with_suffix(".rollback")
            copy_checked(backup / dest.name, undo)
            os.replace(undo, dest)
        raise


def apply(offers):
    if REPORT.resolve() != REPORT or APP.resolve() != APP or ORIGIN.resolve() != ORIGIN:
        raise ValueError("Release directories must not be links.")
    REPORT.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=REPORT) as temp:
        stage = Path(temp).resolve()
        source_files(stage, offers, REPORT)
        for family in NAMES:
            maintenance.native_smoke(stage, family, offers[family]["version"])
        with tool_access(APP, exclusive=True):
            # Re-read immediately before publication so a separately refreshed yt-dlp pin survives.
            before = read(MANIFEST)
            compare(before, offers)
            binaries(APP, before)
            data, origins = notices(before, read(SOURCES), stage, offers, now.date().isoformat())
            changes = {APP / name: stage / name for name in FILES}
            for name in ("FFmpeg-README.txt", "FFmpeg-LICENSE.txt", "Deno-LICENSE.md"):
                changes[ORIGIN / "vendor" / name] = stage / name
            for path, obj in ((SOURCES, origins), (MANIFEST, data)):
                changes[path] = stage / path.name
                changes[path].write_bytes(encode(obj))
            backup = REPORT / now.strftime("before-%Y%m%dT%H%M%S-%fZ")
            commit(changes, backup)
            binaries(APP, read(MANIFEST))
            print("Verified backup:", backup.relative_to(ROOT))
            for binary in data["binaries"]:
                print(binary["name"], binary["sha256"], binary["version_output"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="Compare local inputs to both publishers (default).")
    group.add_argument("--apply", action="store_true", help="Prepare, test, back up and replace native release inputs.")
    args = parser.parse_args()
    offers = releases()
    print(json.dumps(offers, indent=2), flush=True)
    installed = read(MANIFEST)
    compare(installed, offers)
    if current(APP, installed, offers):
        print("Native inputs match publisher versions and SHA-256.")
        return 0
    if not args.apply:
        print("Native update available. Use --apply to refresh the build inputs.")
        return 1
    apply(offers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
