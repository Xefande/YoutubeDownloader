"""Resolve stable Windows wheels. Write reviewed pins with --apply, fail closed by default."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PROVENANCE = ROOT / "buildcore/provenance"
EMBEDDED = ROOT / "yt_downloader/api_v1"
FILES = (ROOT / "requirements.txt", ROOT / "requirements-build.txt")


def canonical(name):
    return re.sub(r"[-_.]+", "-", name.split("[")[0].lower())


def pins(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("==") for line in lines if line and not line.startswith(("#", "-")))


def resolve(names):
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "wheels.json"
        subprocess.run([sys.executable, "-m", "pip", "--isolated", "install", "--quiet",
                        "--disable-pip-version-check", "--ignore-installed", "--only-binary=:all:",
                        "--no-cache-dir", "--index-url", "https://pypi.org/simple", "--dry-run",
                        "--report", str(report), *names], check=True, timeout=240)
        return read_report(json.loads(report.read_bytes()), names)


def read_report(report, names):
    wheels = {}
    for item in report["install"]:
        meta, source = item["metadata"], item["download_info"]
        url = urlsplit(source["url"])
        digest = source["archive_info"]["hashes"]["sha256"]
        if (item.get("is_yanked") or url.scheme != "https" or url.netloc != "files.pythonhosted.org"
                or not url.path.endswith(".whl") or not re.fullmatch("[a-f0-9]{64}", digest)):
            raise ValueError(f"Unverified or withdrawn wheel: {meta['name']}")
        key = canonical(meta["name"])
        if key in wheels:
            raise ValueError("Duplicate wheel: " + key)
        wheels[key] = dict(name=key, version=meta["version"], url=source["url"], sha256=digest,
                           requires_python=meta.get("requires_python"))
    changed = set(wheels) ^ {canonical(n) for n in names}
    if changed:
        raise ValueError(f"Review changes to the dependency list: {sorted(changed)}")
    return wheels


def lock(names, wheels):
    return "".join(f"{n}=={wheels[canonical(n)]['version']} --hash=sha256:{wheels[canonical(n)]['sha256']}\n"
                   for n in names)


def encode(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Refresh pins, lock and both embedded inventories")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or platform.machine().lower() not in ("amd64", "x86_64"):
        raise ValueError("Use the x64 Windows Python 3.12 release environment.")
    runtime, build = map(pins, FILES)
    names = {**runtime, **build}
    wheels = resolve(list(names))
    now = datetime.now(timezone.utc)
    latest = PROVENANCE / "latest-check.json"
    previous = json.loads(latest.read_bytes())
    stamp = now.isoformat() if args.apply else previous["checked_at_utc"]
    day = stamp[:10]
    generated = {}
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        for name, old in pins(path).items():
            new = wheels[canonical(name)]["version"]
            if old != new:
                print(f"{name}: {old} -> {new}")
                text = text.replace(f"{name}=={old}\n", f"{name}=={new}\n")
        generated[path] = text
    generated[PROVENANCE / "windows.lock"] = lock(names, wheels)
    packages = [wheels[canonical(name)] for name in runtime]
    data = dict(verified_on=day, python=platform.python_version(), platform="Windows x86_64",
                source="https://pypi.org/", packages=packages)
    generated[PROVENANCE / "runtime-dependencies.json"] = generated[EMBEDDED / "bundled-runtime.json"] = encode(data)
    tools = json.loads((PROVENANCE / "tools.json").read_bytes())
    engine = next(row for row in tools["artifacts"] if row["tool"] == "yt-dlp")
    package = wheels['yt-dlp']
    sources = PROVENANCE / "vendor/sources.json"
    origins = json.loads(sources.read_bytes())
    version = package["version"]
    tag = datetime.strptime(version, "%Y.%m.%d").strftime("%Y.%m.%d")
    origins["yt-dlp"] = dict(version=version, release=f"https://github.com/yt-dlp/yt-dlp/releases/tag/{tag}",
                             package=f"https://pypi.org/project/yt-dlp/{version}/")
    generated[sources] = encode(origins)
    engine.update(version=package["version"], sha256=package["sha256"], url=package["url"],
                  filename=package["url"].rsplit("/", 1)[1], verified_on=day)
    generated[PROVENANCE / "tools.json"] = generated[EMBEDDED / "bundled-tools.json"] = encode(tools)
    native = {i["tool"]:i for i in tools["artifacts"]}
    for row in previous["external_tools"]:
        origin = native[row["tool"]]
        row.update(version=origin["version"], archive_sha256=origin["sha256"])
    previous.update(checked_at_utc=stamp, policy="Latest compatible stable Windows x64 wheels and native releases.",
                    runtime_packages=packages, build_packages=[wheels[canonical(name)] for name in build])
    generated[latest] = encode(previous)
    stale = [p for p, text in generated.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.apply:
        for path in stale:
            path.write_text(generated[path], encoding="utf-8", newline="\n")
    elif stale:
        raise SystemExit("Stale dependencies. Run scripts/refresh_dependencies.py --apply, review and commit: "
                         + ", ".join(str(p.relative_to(ROOT)) for p in stale))
    print(f"Checked {len(runtime)} runtime and {len(build)} build wheels against PyPI.")


if __name__ == "__main__":
    main()
