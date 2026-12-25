
'''Network operations for a single child worker. No URL, headers or engine text in errors.'''
from __future__ import annotations

import io
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from . import app_paths
from .contracts import AppError, source
from .media_select import catalog


class Quiet:
    def debug(self, *_args, **_kwargs):
        pass

    warning = error = info = debug


_SESSION_HOSTS = ("youtube.com", "youtube-nocookie.com", "googlevideo.com", "ytimg.com",
                  "youtubei.googleapis.com", "ggpht.com", "googleusercontent.com")


def _session_host(url):
    try:
        dest = urlsplit(url)
        host = dest.hostname or ""
        if (dest.scheme == "https" and dest.username is None and dest.port in (None, 443)
                and any(host == name or host.endswith("." + name) for name in _SESSION_HOSTS)):
            return host
    except ValueError:
        pass
    raise AppError("POLICY_DENIED", "The linked session is limited to YouTube.")


def _linked_handler(handlers, check):
    # A transport can follow redirects internally, without returning to YoutubeDL.urlopen.
    # Use one per-engine handler, with no automatic fallback to an unguarded transport.
    base = next((h for h in handlers if h.RH_NAME == "requests"), None)
    if base is None or not callable(getattr(base, "_create_instance", None)):
        raise AppError("TOOL_MISSING", "The engine lacks a compatible session transport.")

    class LinkedRH(base):
        def _create_instance(self, *args, **kwargs):
            client = super()._create_instance(*args, **kwargs)
            send = client.send

            def guarded_send(request, **options):
                check()
                host = _session_host(request.url)
                if host != "youtube.com" and not host.endswith(".youtube.com"):
                    for header in ("Cookie", "Authorization", "X-Goog-AuthUser", "X-Goog-PageId"):
                        request.headers.pop(header, None)
                return send(request, **options)

            client.send = guarded_send
            return client

    return LinkedRH


def session_downloader(module, check):
    class Linked(module.YoutubeDL):
        def build_request_director(self, handlers, preferences=None):
            return super().build_request_director([_linked_handler(handlers, check)])

        def save_cookies(self):
            # Discard changes to the in-memory copy, including on exceptional exit.
            pass

    return Linked


def sanitized(exc):
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, OSError) and exc.errno in (13, 28, 30):
        return AppError("OUTPUT_ERROR")
    text = str(exc).casefold()
    if any(w in text for w in ("sign in", "login required", "private video", "members-only", "authentication required")):
        return AppError("AUTH_REQUIRED")
    if any(w in text for w in ("no space", "permission denied", "disk full")):
        return AppError("OUTPUT_ERROR")
    if "timed out" in text:
        return AppError("TIMEOUT", retryable=True)
    if any(w in text for w in ("429", "http error 5", "network", "connection", "dns", "transport", "reset by peer")):
        return AppError("NETWORK", retryable=True)
    if "requested format" in text:
        return AppError("FORMAT_UNAVAILABLE")
    return AppError("UNAVAILABLE")


@contextmanager
def engine(opts, session, check, progress, playlist=False):
    check()
    try:
        mod = app_paths.get_yt_dlp()
    except (ImportError, OSError):
        raise AppError("TOOL_MISSING", "yt-dlp is missing.") from None

    def hook(event):
        check()
        progress(dict(phase="fetching", finished=event.get("status") == "finished",
                      downloaded_bytes=event.get("downloaded_bytes"),
                      total_bytes=event.get("total_bytes") or event.get("total_bytes_estimate")))

    deno = app_paths.get_tool_path("deno")
    config = dict(quiet=True, no_warnings=True, logger=Quiet(), cachedir=False, noplaylist=not playlist,
                  progress_hooks=[hook], socket_timeout=15, retries=opts.get("retries", 2),
                  fragment_retries=opts.get("fragment_retries", 2),
                  concurrent_fragment_downloads=opts.get("concurrent_fragments", 1),
                  skip_unavailable_fragments=False, fixup="never", hls_prefer_native=True,
                  js_runtimes={"deno": {"path": str(deno)}} if deno.is_file() else {},
                  remote_components=set(), ffmpeg_location=str(app_paths.get_tool_path("ffmpeg")),
                  youtube_include_dash_manifest=True, allow_unplayable_formats=False,
                  noprogress=True, nocheckcertificate=False, proxy="", ignore_no_formats_error=True,
                  extractor_retries=0, extract_flat="in_playlist" if playlist else False)
    if playlist:
        config["playlistend"] = opts["playlist_limit"]
    if session is not None:
        config["cookiefile"] = io.StringIO(session.getvalue())
        # Native HLS may delegate a manifest and request headers to an external process.
        config["extractor_args"] = {"youtube": {"skip": ["hls"]}}

    base = session_downloader(mod, check) if session is not None else mod.YoutubeDL

    class Isolated(base):
        def urlopen(self, req):
            check()
            if session is not None:
                _session_host(req if isinstance(req, str) else req.url)
            return super().urlopen(req)

        def dl(self, name, info, *args, **kwargs):
            if session is not None and info.get("protocol", "https") not in ("https", "http_dash_segments"):
                raise AppError("FORMAT_UNAVAILABLE", "Choose a direct HTTPS or DASH track for this profile.")
            progress(dict(phase="fetching", total_bytes=info.get("filesize")))
            return super().dl(name, info, *args, **kwargs)

    try:
        with Isolated(config) as ydl:
            if session is not None and not len(ydl.cookiejar):
                raise AppError("AUTH_REQUIRED")
            yield ydl
    except AppError:
        raise
    except Exception as exc:
        raise sanitized(exc) from None


def metadata(ydl, url, check):
    ident, canonical = source(url)
    check()
    info = ydl.extract_info(canonical, download=False)
    if not info or info.get("id") != ident or info.get("_type") in ("playlist", "multi_video"):
        raise AppError("UNAVAILABLE")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise AppError("UNAVAILABLE", "Choose a finished video.")
    return info


def expand_urls(url, options, session, scope):
    if options.get("scope") != "playlist":
        return [source(url)[1]]
    _, canonical = source(url, playlist=True)
    check = options.get("_check", lambda: None)
    with engine(options, session, check, lambda event: None, True) as ydl:
        data = ydl.extract_info(canonical, download=False)
        if not data or data.get("_type") != "playlist":
            raise AppError("UNAVAILABLE")
        result = []
        for entry in data.get("entries") or []:
            check()
            ident = (entry or {}).get("id", "")
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", ident):
                result.append("https://www.youtube.com/watch?v=" + ident)
            else:
                raise AppError("UNAVAILABLE", "Unidentified playlist item.")
            if len(result) >= options["playlist_limit"]:
                break
        if not result:
            raise AppError("NO_MATCH")
        return result


def estimate(tracks):
    unique = {}
    for track in tracks:
        fmt = track.fmt
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if not size:
            return None
        unique[fmt.get("format_id") or track.ref] = int(size)
    return sum(unique.values()) or None


def probe(options, session, scope):
    check = options.get("_check", lambda: None)
    with engine(options, session, check, lambda event: None) as ydl:
        info = metadata(ydl, options["url"], check)
        tracks = catalog(info, scope)
        title = re.sub(r"[\x00-\x1f\x7f]", "", str(info.get("title", "")))[:500]
        return dict(video_id=info["id"], title=title or info["id"], tracks=[t.public() for t in tracks],
                    estimated_bytes=estimate(tracks), expires_in_seconds=900,
                    access_mode="linked" if session is not None else "guest")


def source_key(track):
    return track.ref if track.kind == "subtitle" else track.fmt["format_id"]


def fetch(ydl, info, track, work, sources, check):
    fmt = track.fmt
    key = source_key(track)
    if key in sources:
        return sources[key]
    check()
    ext = fmt.get("ext", "")
    if not re.fullmatch("[a-z0-9]{1,10}", ext):
        raise AppError("FORMAT_UNAVAILABLE")
    path = work / f"in-{track.ref}.{ext}"
    if path.exists() or path.resolve() != path:
        raise AppError("OUTPUT_ERROR")
    if not fmt.get("url") or urlsplit(fmt["url"]).scheme != "https":
        raise AppError("UNAVAILABLE", "No secure media source.")
    if fmt.get("protocol") not in (None, "https", "http_dash_segments", "m3u8_native"):
        raise AppError("FORMAT_UNAVAILABLE", "Unsupported media transport.")
    data = {k: info[k] for k in ("id", "title", "extractor", "extractor_key", "http_headers") if k in info}
    data.update(fmt)
    try:
        ok, _ = ydl.dl(str(path), data, subtitle=track.kind == "subtitle")
    except Exception as exc:
        raise sanitized(exc) from None
    if not ok or not path.is_file() or path.resolve() != path or path.stat().st_size <= 0:
        raise AppError("VERIFICATION_FAILED", "Engine failed to supply the selected source.")
    # Only a direct transfer has a byte-for-byte size contract. Fragmented
    # formats can be remuxed by the downloader, and filesize_approx is a hint.
    expected = fmt.get("filesize")
    if (track.kind != "subtitle" and fmt.get("protocol") in (None, "https") and
            not fmt.get("fragments") and isinstance(expected, int) and expected > 0 and
            path.stat().st_size != expected):
        raise AppError("VERIFICATION_FAILED", "Source length differs from the selected format.", retryable=True)
    sources[key] = path
    return path
