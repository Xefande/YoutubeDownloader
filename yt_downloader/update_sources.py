"""Published metadata for the tool updater. No installed files are changed here."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass


DENO_WIN64_ZIP_URL = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
YTDLP_PYPI_JSON_URL = "https://pypi.org/pypi/yt-dlp/json"
FFMPEG_ESSENTIALS_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


@dataclass(frozen=True)
class WheelInfo:
    version: str
    url: str
    filename: str
    sha256: str


def native_archive_digest(archive_url: str) -> str:
    sidecars = {DENO_WIN64_ZIP_URL: ".sha256sum", FFMPEG_ESSENTIALS_ZIP_URL: ".sha256"}
    request = urllib.request.Request(archive_url + sidecars[archive_url], headers={"User-Agent": "YTDownloader"})
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read(4097)
    if len(raw) > 4096:
        raise ValueError("Publisher checksum document is too large.")
    content = raw.decode("utf-8-sig").strip()
    # Gyan publishes a bare digest. Deno also publishes Get-FileHash or sha256sum output.
    digest = r"([a-fA-F0-9]{64})"
    match = re.fullmatch(digest, content)
    if not match and archive_url == DENO_WIN64_ZIP_URL:
        filename = re.escape(archive_url.rsplit("/", 1)[1])
        match = (re.fullmatch(digest + r"[ \t]+\*?" + filename, content)
                 or re.fullmatch(r"Algorithm[ \t]*:[ \t]*SHA256\s+Hash[ \t]*:[ \t]*"
                                 + digest + r"\s+Path[ \t]*:[ \t]*[^\r\n]*[\\/]" + filename, content))
    if not match:
        raise ValueError("Publisher checksum document has no valid SHA-256 for the requested archive.")
    return match[1].lower()


def get_latest_ytdlp_wheel_info() -> WheelInfo:
    with urllib.request.urlopen(YTDLP_PYPI_JSON_URL, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("info"), dict):
        raise RuntimeError("Invalid yt-dlp release metadata from PyPI.")
    version = data["info"].get("version")
    if not isinstance(version, str) or not version:
        raise RuntimeError("Could not determine latest yt-dlp version from PyPI JSON.")
    releases = data.get("releases")
    candidates = (releases.get(version) if isinstance(releases, dict) else None) or data.get("urls") or []
    for item in candidates if isinstance(candidates, list) else []:
        if not isinstance(item, dict) or item.get("packagetype") != "bdist_wheel":
            continue
        filename = str(item.get("filename") or "")
        url = str(item.get("url") or "")
        digests = item.get("digests")
        digest = str(digests.get("sha256") or "") if isinstance(digests, dict) else ""
        parsed = urllib.parse.urlparse(url)
        if (filename.endswith("py3-none-any.whl") and "/" not in filename and "\\" not in filename
                and ":" not in filename and parsed.scheme == "https" and parsed.hostname == "files.pythonhosted.org"
                and len(digest) == 64 and all(c in "0123456789abcdefABCDEF" for c in digest)
                and not item.get("yanked")):
            return WheelInfo(version, url, filename, digest)
    raise RuntimeError(f"No supported yt-dlp wheel with a SHA-256 digest found for {version}.")


# Only these fixed publisher endpoints may contribute to a 1.5.1 plan.
def verify_source(url, hosts):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc not in hosts or "\\" in url
            or ".." in parsed.path.split("/") or parsed.fragment):
        raise ValueError("Unexpected publisher origin.")


def read_publisher(url, maximum=8_000_000):
    host = urllib.parse.urlsplit(url).hostname
    if host not in ("pypi.org", "api.github.com", "www.gyan.dev"):
        raise ValueError("Unknown metadata host.")
    verify_source(url, {host})
    request = urllib.request.Request(url, headers={"User-Agent": "YTDownloader"})
    with urllib.request.urlopen(request, timeout=20) as response:
        verify_source(response.geturl(), {host})
        body = response.read(maximum + 1)
    if not body or len(body) > maximum:
        raise ValueError("Invalid metadata length.")
    return body


def wheel_for(name, metadata):
    from packaging.utils import canonicalize_name, parse_wheel_filename
    from packaging.version import Version
    from packaging.specifiers import SpecifierSet
    import platform

    info = metadata["info"]
    v = Version(info["version"])
    if (v.is_prerelease or v.is_devrelease or canonicalize_name(info["name"]) != name or
            not SpecifierSet(info.get("requires_python") or "").contains(platform.python_version())):
        raise ValueError("Unsupported package version.")
    for item in metadata["urls"]:
        if item.get("yanked") or item.get("packagetype") != "bdist_wheel":
            continue
        filename = item.get("filename") or ""
        if not re.fullmatch(r"[a-zA-Z0-9._+-]+-py3-none-any\.whl", filename):
            continue
        dist, version, _, _ = parse_wheel_filename(filename)
        if canonicalize_name(dist) != name or version != v:
            continue
        url = item["url"]
        verify_source(url, {"files.pythonhosted.org"})
        digest = item["digests"]["sha256"]
        if not url.endswith("/" + filename) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Invalid wheel source.")
        return dict(version=str(v), filename=filename, url=url, sha256=digest, package=name)
    raise ValueError("No compatible pure Python wheel.")


def engine_sources():
    from packaging.requirements import Requirement

    metadata = json.loads(read_publisher(YTDLP_PYPI_JSON_URL))
    engine = wheel_for("yt-dlp", metadata)
    requires = [Requirement(r) for r in metadata["info"]["requires_dist"]]
    ejs = next(r for r in requires if r.name == "yt-dlp-ejs"
               and (not r.marker or r.marker.evaluate({"extra": "default"})))
    pin, = list(ejs.specifier)
    if pin.operator != "==" or not re.fullmatch(r"\d+(?:\.\d+){1,4}", pin.version):
        raise ValueError("Engine has no exact EJS pin.")
    dep = wheel_for("yt-dlp-ejs", json.loads(read_publisher(
        f"https://pypi.org/pypi/yt-dlp-ejs/{pin.version}/json")))
    if dep["version"] != pin.version:
        raise ValueError("EJS metadata mismatch.")
    return dict(version=engine["version"], ejs=dep["version"], files=[engine, dep])


def published_component(name):
    if name == "engine":
        return engine_sources()
    if name == "deno":
        data = json.loads(read_publisher("https://api.github.com/repos/denoland/deno/releases/latest"))
        tag = data["tag_name"]
        if not re.fullmatch(r"v\d+\.\d+\.\d+", tag) or data["draft"] or data["prerelease"]:
            raise ValueError("Invalid Deno release metadata.")
        filename = DENO_WIN64_ZIP_URL.rsplit("/", 1)[-1]
        entry, = [a for a in data["assets"] if a["name"] == filename]
        url = DENO_WIN64_ZIP_URL.replace("latest/download", f"download/{tag}")
        if entry["browser_download_url"] != url or not re.fullmatch("sha256:[0-9a-f]{64}", entry["digest"]):
            raise ValueError("Unverified Deno release.")
        checksum = native_archive_digest(DENO_WIN64_ZIP_URL)
        if checksum != entry["digest"].split(":")[1]:
            raise ValueError("Deno publisher digests disagree.")
        return dict(version=tag[1:], files=[dict(url=url, filename=filename, sha256=checksum)])
    if name != "ffmpeg":
        raise ValueError("Unsupported component.")
    url = FFMPEG_ESSENTIALS_ZIP_URL
    version = read_publisher(url.rsplit("/", 1)[0] + "/release-version", 512).decode("ascii").strip()
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        raise ValueError("Unexpected FFmpeg release version.")
    return dict(version=version, files=[dict(url=url, filename=url.rsplit("/", 1)[-1],
                                              sha256=native_archive_digest(url))])
