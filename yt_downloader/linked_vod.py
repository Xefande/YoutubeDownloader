"""Transfer a completed, unencrypted HLS rendition over the approved media transport.

The extractor must supply a media playlist for the authorized viewer. Never pass
playlist URLs, HTTP headers or account data to FFmpeg. It only sees local media.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .contracts import AppError

_PLAYLIST_LIMIT = 8 * 1024 * 1024
_BLOCK = 256 * 1024


def _unsupported():
    return AppError("FORMAT_UNAVAILABLE", "Choose a complete, unencrypted video or audio track.")


def media_url(url):
    try:
        u = urlsplit(url)
        if (u.scheme == "https" and u.hostname and re.fullmatch(r"[a-z0-9._-]+\.googlevideo\.com", u.hostname)
                and u.username is None and u.port in (None, 443) and not u.fragment
                and "\\" not in url and not re.search(r"[\x00-\x20\x7f]", url)):
            return url
    except (ValueError, TypeError):
        pass
    raise AppError("POLICY_DENIED", "The video must come from a YouTube media server.")


def playlist(base, raw, duration=None):
    """Validate the entire segment list before issuing the first segment request."""
    media_url(base)
    if len(raw) > _PLAYLIST_LIMIT:
        raise _unsupported()
    try:
        lines = raw.decode("utf-8-sig").strip().splitlines()
    except UnicodeError:
        raise _unsupported() from None
    if not lines or lines[0] != "#EXTM3U" or lines[-1] != "#EXT-X-ENDLIST":
        raise _unsupported()
    init = None
    parts = []
    pending = False
    total = 0.0
    for line in lines[1:-1]:
        if not line or line.startswith("#") and not line.startswith("#EXT"):
            continue
        if line.startswith("#EXTINF:"):
            if pending or not (m := re.fullmatch(r"#EXTINF:(\d{1,8}(?:\.\d+)?),.*", line)):
                raise _unsupported()
            seconds = float(m[1])
            if seconds <= 0:
                raise _unsupported()
            total += seconds
            pending = True
        elif line.startswith("#EXT-X-MAP:"):
            m = re.fullmatch(r'#EXT-X-MAP:URI="([^"]+)"', line)
            if not m or init or pending or parts:
                raise _unsupported()
            init = media_url(urljoin(base, m[1]))
        elif line.startswith(("#EXT-X-TARGETDURATION:", "#EXT-X-VERSION:", "#EXT-X-MEDIA-SEQUENCE:",
                              "#EXT-X-PROGRAM-DATE-TIME:", "#EXT-X-ALLOW-CACHE:")) or line in (
                                  "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-INDEPENDENT-SEGMENTS"):
            continue
        elif line.startswith("#") or not pending:
            # Reject master or live playlists, key declarations, gaps, byte ranges
            # and discontinuities rather than silently skipping content.
            raise _unsupported()
        else:
            parts.append(media_url(urljoin(base, line)))
            pending = False
    if not parts or pending:
        raise _unsupported()
    if (isinstance(duration, (int, float)) and duration > 0
            and not math.isclose(total, duration, rel_tol=0.005, abs_tol=2)):
        raise AppError("VERIFICATION_FAILED", "Playlist length differs from the requested video.")
    return init, parts


def _response(response):
    media_url(response.url)
    if response.status != 200:
        raise AppError("NETWORK", "YouTube did not return a complete response.")


def download(path: Path, fmt, open_url, check, progress):
    if fmt.get("has_drm") or fmt.get("is_live") or fmt.get("hls_aes") or fmt.get("fragments"):
        raise _unsupported()
    check()
    with open_url(media_url(fmt["url"])) as response:
        _response(response)
        init, parts = playlist(response.url, response.read(_PLAYLIST_LIMIT + 1), fmt.get("duration"))
    check()
    created = False
    try:
        with path.open("xb") as out:
            created = True
            if init:
                parts.insert(0, init)
            for index, url in enumerate(parts):
                check()
                with open_url(url) as response:
                    _response(response)
                    start = out.tell()
                    while block := response.read(_BLOCK):
                        check()
                        if out.tell() == start:
                            if init:
                                boxes = (b"ftyp",) if index == 0 else (b"styp", b"moof", b"sidx", b"emsg")
                                if block[4:8] not in boxes:
                                    raise _unsupported()
                            elif len(block) < 188 or block[0] != 0x47:
                                raise _unsupported()
                        out.write(block)
                        progress(dict(phase="fetching", downloaded_bytes=out.tell()))
                    size = out.tell() - start
                    length = response.headers.get("Content-Length")
                    if (not size or (not init and size % 188)
                            or (length and not response.headers.get("Content-Encoding") and str(size) != length)):
                        raise AppError("VERIFICATION_FAILED", "Incomplete video segment.", retryable=True)
            check()
            progress(dict(phase="fetching", downloaded_bytes=out.tell(), total_bytes=out.tell(), finished=True))
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        raise
