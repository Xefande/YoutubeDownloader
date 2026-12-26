
'''Network operations for a single child worker. No URL, headers or engine text in errors.'''
from __future__ import annotations

import io
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from . import app_paths, linked_vod
from .contracts import AGE_CHECK_URL, CONTENT_CONFIRMATION_MESSAGE, PRIVATE_VIDEO_MESSAGE, AppError, source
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


def _linked_handler(handlers, check, media_only):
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
                if media_only():
                    # Check every redirect before sending, including redirects
                    # back to a host that normally accepts account credentials.
                    linked_vod.media_url(request.url)
                if host != "youtube.com" and not host.endswith(".youtube.com"):
                    for header in ("Cookie", "Authorization", "X-Goog-AuthUser", "X-Goog-PageId"):
                        request.headers.pop(header, None)
                return send(request, **options)

            client.send = guarded_send
            return client

    return LinkedRH


def session_downloader(module, check):
    class Linked(module.YoutubeDL):
        _reading_vod = False

        def build_request_director(self, handlers, preferences=None):
            handler = _linked_handler(handlers, check, lambda: self._reading_vod)
            return super().build_request_director([handler])

        def save_cookies(self):
            # Discard changes to the in-memory copy, including on exceptional exit.
            pass

    return Linked


def _private_required():
    return AppError(
        "AUTH_REQUIRED",
        PRIVATE_VIDEO_MESSAGE,
        "Use an approved profile with download access. For your own upload, select Settings → YouTube "
        "→ Enable private originals. Allow CLI or MCP there if needed.",
    )


def _private_notice(value):
    return any(marker in str(value).casefold() for marker in
               ("private video", "video is private", "video has been made private"))


def _age_required():
    return AppError(
        "AUTH_REQUIRED",
        "YouTube restricted this request by age.",
        "Use an approved personal profile with viewer download access. Channel ownership is not required. "
        "Retry with Use YouTube account enabled. For automation, use --require-account (CLI) or require_account (MCP). "
        f"If you are an adult, verify your age at {AGE_CHECK_URL} with the same Google account if required.",
    )


def _age_notice(text):
    return any(marker in text.casefold() for marker in (
        "confirm your age", "verify your age", "age verification", "age-verification",
        "age-restricted", "age restricted", "age_restricted", "age_check_required",
        "age_verification_required",
    ))


def _confirmation_required():
    return AppError("AUTH_REQUIRED", CONTENT_CONFIRMATION_MESSAGE,
                    "Review the content notice on YouTube. Retry only if YouTube grants this "
                    "download session access to the video.")


def _confirmation_notice(value):
    text = str(value).casefold()
    return "content_check_required" in text or "inappropriate for some users" in text


def sanitized(exc):
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, OSError) and exc.errno in (13, 28, 30):
        return AppError("OUTPUT_ERROR")
    text = str(exc).casefold()
    if _private_notice(text):
        return _private_required()
    if _age_notice(text):
        return _age_required()
    if _confirmation_notice(text):
        return _confirmation_required()
    if "login_required" in text:
        return AppError("AUTH_REQUIRED")
    if any(w in text for w in ("sign in", "login required", "members-only", "authentication required")):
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
                  # Suppressing extractor failures turns private videos into empty track lists.
                  noprogress=True, nocheckcertificate=False, proxy="", ignore_no_formats_error=False,
                  extractor_retries=0, extract_flat="in_playlist" if playlist else False)
    if playlist:
        config["playlistend"] = opts["playlist_limit"]
    if session is not None:
        config["cookiefile"] = io.StringIO(session.getvalue())

    base = session_downloader(mod, check) if session is not None else mod.YoutubeDL

    class Isolated(base):
        def urlopen(self, req):
            check()
            if session is not None:
                _session_host(req if isinstance(req, str) else req.url)
            return super().urlopen(req)

        def dl(self, name, info, *args, **kwargs):
            if session is not None and info.get("protocol") == "m3u8_native" and not kwargs.get("subtitle"):
                # Never dispatch a linked playlist to the engine's HLS downloader,
                # which can pass a remote URL and headers to an external process.
                self._reading_vod = True
                try:
                    linked_vod.download(Path(name), info, self.urlopen, check, progress)
                    return True, True
                finally:
                    self._reading_vod = False
            if session is not None and info.get("protocol", "https") not in ("https", "http_dash_segments"):
                raise AppError("FORMAT_UNAVAILABLE", "Choose a direct HTTPS or DASH track for this profile.")
            progress(dict(phase="fetching", total_bytes=info.get("filesize")))
            return super().dl(name, info, *args, **kwargs)

    try:
        with Isolated(config) as ydl:
            # A legacy session or a partially expired one can still have preferences.
            # Verify local authentication before allowing any linked operation.
            if session is not None and not ydl.get_info_extractor("Youtube").is_authenticated:
                raise AppError("AUTH_REQUIRED")
            yield ydl
    except AppError:
        raise
    except Exception as exc:
        raise sanitized(exc) from None


def _linked_formats(formats):
    """Keep distinct approved renditions, preferring HTTPS/DASH for equivalent tracks."""
    def key(fmt):
        return tuple(fmt.get(field) for field in (
            "width", "height", "fps", "vcodec", "acodec", "dynamic_range", "language",
            "language_preference", "audio_track_id", "audio_channels", "audio_role",
            "role", "audio_is_default", "is_default", "vbr", "abr", "format_note",
        ))

    def direct(fmt):
        return (fmt.get("protocol") in (None, "https", "http_dash_segments")
                and fmt.get("url") and not fmt.get("has_drm") and not fmt.get("audio_streams")
                and fmt.get("availability") != "unavailable")

    # A single combined MP4 (often 360p) must not hide a higher quality video
    # or a different audio language in an authorized, completed HLS rendition.
    offered = [f for f in formats if isinstance(f, dict)]
    preferred = [key(f) for f in offered if direct(f)]
    return [f for f in offered if f.get("protocol") != "m3u8_native" or (
        not any(f.get(field) for field in ("has_drm", "hls_aes", "is_live", "fragments"))
        and (f.get("audio_streams") or key(f) not in preferred))]


def metadata(ydl, url, check, linked=False):
    ident, canonical = source(url)
    check()
    info = ydl.extract_info(canonical, download=False)
    if not info or info.get("id") != ident or info.get("_type") in ("playlist", "multi_video"):
        raise AppError("UNAVAILABLE")
    status = info.get("playabilityStatus")
    if not isinstance(status, dict):
        status = {}
    availability = info.get("availability")
    notices = (status.get("status"), status.get("reason"), status.get("messages"),
               info.get("reason"), availability)
    playable = ("formats" not in info and info.get("url")) or any(
        fmt.get("ext") != "mhtml" and fmt.get("protocol") != "mhtml"
        and (fmt.get("vcodec") not in (None, "none", "images") or fmt.get("acodec") not in (None, "none")
             or (fmt.get("url") and not fmt.get("vcodec") and not fmt.get("acodec")))
        for fmt in info.get("formats") or () if isinstance(fmt, dict))
    # YouTube may list tracks alongside an explicit sign-in requirement.
    # A linked account can receive playable private media with that same label.
    state = status.get("status")
    denied = state in ("LOGIN_REQUIRED", "AGE_CHECK_REQUIRED", "AGE_VERIFICATION_REQUIRED",
                       "CONTENT_CHECK_REQUIRED")
    unavailable = bool(state and state != "OK" and not denied)
    if denied or unavailable or not playable or not linked:
        if availability == "private" or any(map(_private_notice, notices)):
            raise _private_required()
        if state == "CONTENT_CHECK_REQUIRED":
            raise _confirmation_required()
        if any(_age_notice(str(value)) for value in notices):
            raise _age_required()
        if any(map(_confirmation_notice, notices)):
            raise _confirmation_required()
        if unavailable:
            raise AppError("UNAVAILABLE")
        if info.get("age_limit") == 18 and (denied or not playable or availability == "needs_auth"):
            raise _age_required()
        if denied or availability == "needs_auth":
            raise AppError("AUTH_REQUIRED")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise AppError("UNAVAILABLE", "Choose a finished video.")
    if not playable and not (info.get("subtitles") or info.get("automatic_captions")):
        raise AppError("UNAVAILABLE", "YouTube returned no playable tracks for this video.")
    if linked and info.get("formats") and any(isinstance(f, dict) and f.get("protocol") == "m3u8_native"
                                              for f in info["formats"]):
        info = dict(info, formats=_linked_formats(info["formats"]))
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
        info = metadata(ydl, options["url"], check, session is not None)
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
    data = {k: info[k] for k in ("id", "title", "extractor", "extractor_key", "http_headers",
                                  "duration", "is_live") if k in info}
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
