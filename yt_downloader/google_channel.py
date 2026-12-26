"""Google desktop OAuth for a profile's YouTube channel. Separate from media access."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import queue
import re
import secrets
import socket
import ssl
import stat
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from .consent import Consent
from .contracts import AppError, loads
from .session_vault import _local

_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
_CHANNEL = "/youtube/v3/channels?" + urlencode({
    "part": "snippet", "mine": "true", "maxResults": 2,
    "fields": "nextPageToken,pageInfo/totalResults,items(id,snippet/title)",
})
_LIMIT = 65536
EXCHANGE_SECONDS = 30


class SignInConsent(Consent):
    """Wait for the user's decision until they cancel or close the panel."""

    def __init__(self):
        super().__init__(None)
        self.exchanging = threading.Event()


@dataclass(frozen=True, repr=False)
class _Client:
    client_id: str
    secret: str


@dataclass(frozen=True, repr=False)
class Connection:
    """Worker/vault boundary only. Never return credentials to the UI or automation."""
    channel: dict
    client_id: str
    refresh_token: str

    def __post_init__(self):
        if (not isinstance(self.refresh_token, str)
                or not re.fullmatch(r"[!-~]{1,8192}", self.refresh_token)):
            raise AppError("AUTH_REQUIRED", "Google did not authorize a lasting connection. Sign in again.")


class _ClientFields(dict):
    def __repr__(self):
        return "<Google desktop client>"

    __str__ = __repr__


def serialize_client(client) -> dict:
    """Return only the two fields needed for protected storage. Never log the JSON."""
    if not isinstance(client, _Client):
        raise AppError("INVALID_REQUEST", "Choose a Google OAuth Desktop app client.")
    return _ClientFields(client_id=client.client_id, client_secret=client.secret)


def restore_client(data: dict) -> _Client:
    """Reject invalid or extra stored fields with INVALID_REQUEST."""
    if (not isinstance(data, dict) or set(data) != {"client_id", "client_secret"}
            or not isinstance(data["client_id"], str) or not isinstance(data["client_secret"], str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}\.apps\.googleusercontent\.com", data["client_id"])
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", data["client_secret"])):
        raise AppError("INVALID_REQUEST", "Choose a valid Google OAuth Desktop app client.")
    return _Client(data["client_id"], data["client_secret"])


def parse_publisher_settings(raw):
    """Same strict format for the build verifier and the installed one-file app."""
    try:
        if not isinstance(raw, bytes) or len(raw) > _LIMIT:
            raise ValueError
        data = loads(raw.decode("utf-8"))
        if (not isinstance(data, dict) or set(data) != {"client_id", "client_secret", "audience"}
                or data["audience"] not in ("testing", "production")):
            raise ValueError
        audience = data.pop("audience")
        client = restore_client(data)
        if client.secret.startswith(("AIza", "ya29")):
            raise ValueError
        return client, audience
    except (ValueError, TypeError, AppError):
        raise AppError("CONFIG_ERROR", "The publisher's sign-in settings are invalid.") from None


def _publisher_settings():
    """Read only the native client embedded in the running executable."""
    if not getattr(sys, 'frozen', False):
        return None, None
    path = Path(__file__).with_name('google_desktop_public.json')
    if not path.exists():
        return None, None
    try:
        expected = Path(sys._MEIPASS).resolve() / "yt_downloader" / path.name
        if path.resolve() != expected or path.stat().st_size > _LIMIT:
            raise ValueError
        return parse_publisher_settings(path.read_bytes())
    except (OSError, ValueError, AppError):
        raise AppError("CONFIG_ERROR", "The publisher's sign-in settings are invalid.") from None


def publisher_client():
    return _publisher_settings()[0]


def publisher_audience():
    """Publisher declaration, not a live check of Google's consent screen."""
    return _publisher_settings()[1]


def source_client():
    """Optional Windows publisher preview. Never look in a checkout or another profile."""
    if sys.platform != "win32" or getattr(sys, "frozen", False):
        return None
    root = Path(os.environ.get("LOCALAPPDATA", ""))
    if not root.is_absolute() or len(root.drive) != 2 or ".." in root.parts:
        return None
    path = root / "Xefande" / "YTDownloader-Publisher" / "desktop.json"
    try:
        _local(path)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise AppError("CONFIG_ERROR", "Check the publisher's local desktop client.") from None
    try:
        return read_client(path)
    except AppError:
        raise AppError("CONFIG_ERROR", "Check the publisher's local desktop client.") from None


def read_client(path: Path) -> _Client:
    """Accept only a local Google Desktop app JSON. Never use endpoints from the file."""
    try:
        path = Path(path)
        info = _local(path) if os.name == "nt" else path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _LIMIT:
            raise ValueError
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError
            raw = stream.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError
        data = loads(raw.decode("utf-8-sig"))
        if not isinstance(data, dict) or set(data) != {"installed"}:
            raise ValueError
        app = data["installed"]
        if (not isinstance(app, dict)
                or app.get("auth_uri") not in (_AUTH, "https://accounts.google.com/o/oauth2/auth")
                or app.get("token_uri") != _TOKEN):
            raise ValueError
        return restore_client({"client_id": app["client_id"], "client_secret": app["client_secret"]})
    except (OSError, ValueError, TypeError, KeyError, AppError):
        raise AppError("INVALID_REQUEST", "Choose the original Google OAuth Desktop app JSON file.") from None


def _check_cancelled(cancellation):
    if cancellation.is_set():
        raise AppError("CANCELLED", "Google sign-in cancelled.")


def _remaining(cancellation, deadline):
    _check_cancelled(cancellation)
    left = deadline - time.monotonic()
    if left <= 0:
        raise AppError("TIMEOUT", "Google did not respond. Check your connection and try again.")
    return left


def _bounded(action, cancellation, deadline):
    # DNS lookup or a slow response may exceed a socket timeout.
    # An abandoned worker has no continuation and cannot change profile state.
    _remaining(cancellation, deadline)
    results = queue.SimpleQueue()

    def run():
        try:
            results.put((action(), None))
        except AppError as exc:
            results.put((None, (exc.code, exc.message)))
        except Exception:
            results.put((None, ("NETWORK", "Could not contact Google. Check your connection.")))

    threading.Thread(target=run, daemon=True).start()
    while True:
        try:
            value, error = results.get(timeout=min(.1, _remaining(cancellation, deadline)))
        except queue.Empty:
            continue
        _remaining(cancellation, deadline)
        if error:
            raise AppError(*error)
        return value


def _browser_response(denied, *, private=False):
    """Fixed local page. Never reflect provider text, the code, or the user's identity."""
    title = "Sign-in cancelled" if denied else "Checking your channel"
    detail = ("Your saved connection has not changed." if denied else
              "Your channel will appear in Settings once YouTube confirms it.")
    if private and not denied:
        title = "Checking private upload access"
        detail = "Return to Settings to see whether Google approved the request."
    elif private:
        title = "Private export not approved"
        detail = "Your YouTube channel is still linked. No new export permission was saved."
    nonce = secrets.token_hex(16)
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} - YouTube Downloader</title><link rel="icon" href="data:,">
<style nonce="{nonce}">
body{{margin:0;display:grid;place-items:center;min-height:100vh;background:#0b1119;
color:#c6d3e2;font:17px/1.5 "Segoe UI",sans-serif}}
main{{max-width:28em;margin:1em;padding:2em;background:#151f2c;border-top:4px solid #45deca}}
strong{{color:#45deca}}h1{{font-size:1.55em;color:white;margin:.6em 0 .4em}}p{{margin:.5em 0}}
</style><script nonce="{nonce}">history.replaceState(null,"","/")</script>
<main><strong>YouTube Downloader</strong><h1>{title}</h1>
<p>{detail}</p><p>Return to YouTube Downloader. You can close this tab.</p></main></html>""".encode()
    headers = ("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
               "Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\n"
               "Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
               f"img-src data:; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'\r\n"
               f"Content-Length: {len(html)}\r\nConnection: close\r\n\r\n")
    return headers.encode("ascii") + html


def _callback(listener, state, cancellation, launch_failed, *, private=False):
    expected_host = f"127.0.0.1:{listener.getsockname()[1]}"
    # Wake periodically to handle Cancel. A slow decision in Chrome has no deadline.
    listener.settimeout(.1)
    while True:
        _check_cancelled(cancellation)
        if launch_failed.is_set():
            raise AppError("UNAVAILABLE", "Could not open Chrome. Activate a regular Chrome window and retry.")
        try:
            conn, _ = listener.accept()
        except TimeoutError:
            continue
        with conn:
            # Browser preconnects may be idle. Bound the total read, including trickle traffic.
            limit = time.monotonic() + 1
            raw = bytearray()
            try:
                while b"\r\n\r\n" not in raw and len(raw) < 16384:
                    conn.settimeout(min(.5, _remaining(cancellation, limit)))
                    chunk = conn.recv(16384 - len(raw))
                    if not chunk:
                        break
                    raw.extend(chunk)
                head, end, _ = raw.partition(b"\r\n\r\n")
                if not end:
                    continue
                request, *headers = head.decode("latin1").split("\r\n")
                method, target, version = request.split()
                hosts = [h[5:].strip() for h in headers if h.lower().startswith("host:")]
                if (method != "GET" or not target.startswith("/?") or version != "HTTP/1.1"
                        or hosts != [expected_host]):
                    continue
                query = parse_qs(target[2:], keep_blank_values=True, max_num_fields=24)
                if len(query.get("state", [])) != 1 or not secrets.compare_digest(query["state"][0], state):
                    continue
            except (ValueError, TypeError, OSError):
                continue
            except AppError:
                _check_cancelled(cancellation)
                continue
            codes = query.get("code", [])
            denied = "error" in query or len(codes) != 1 or not re.fullmatch(r"[!-~]{1,4096}", codes[0])
            try:
                conn.sendall(_browser_response(denied, private=private))
            except OSError:
                pass
            if denied:
                # Never echo provider text, the account, or the redirect query into the UI.
                if private:
                    raise AppError("POLICY_DENIED", "Google did not approve private export. "
                                   "Your channel is still linked. Retry with the account that uploaded the video.")
                raise AppError("POLICY_DENIED", "Google did not approve channel access. "
                               "Select the account that owns your channel and allow read access.")
            return codes[0]


def _google(host, path, *, body=None, token=None, json_body=False):
    """Single TLS request with no redirect handler, environment proxy or cookie store."""
    import certifi

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=certifi.where())
    conn = http.client.HTTPSConnection(host, timeout=10, context=context)
    try:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if json_body:
            if host != "dataportability.googleapis.com" or not isinstance(body, dict):
                raise AppError("INVALID_REQUEST")
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode("utf-8")
        elif body:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request("POST" if body else "GET", path, body=body, headers=headers)
        with conn.getresponse() as response:
            if response.status != 200:
                if response.status == 429 or response.status >= 500:
                    raise AppError("UNAVAILABLE", "Google is temporarily unavailable. Try again later.")
                if host == "dataportability.googleapis.com":
                    if response.status == 404:
                        raise AppError("JOB_NOT_FOUND")
                    if response.status == 403:
                        raise AppError("POLICY_DENIED", "Private upload export is unavailable for this account.")
                    if response.status != 401:
                        raise AppError("UNAVAILABLE", "Google cannot prepare this export right now.")
                if body or response.status == 401:
                    raise AppError("AUTH_REQUIRED", "Google declined access. Please sign in again.")
                raise AppError("UNAVAILABLE", "Could not read the YouTube channel. Check access and try again.")
            limit = 4 * 1024 * 1024 if host == "dataportability.googleapis.com" else _LIMIT
            raw = response.read(limit + 1)
            if len(raw) <= limit:
                try:
                    data = loads(raw.decode("utf-8"))
                    if isinstance(data, dict):
                        return data
                except (AppError, UnicodeError):
                    pass
            raise AppError("UNAVAILABLE", "Google returned an invalid response.")
    finally:
        conn.close()


def valid_title(title):
    """Keep legitimate joined emoji and spaces, reject controls and bidi overrides."""
    return (isinstance(title, str) and len(title) <= 200 and bool(title.strip())
            and all(unicodedata.category(c) not in ("Cc", "Cs", "Zl", "Zp")
                    and unicodedata.bidirectional(c) not in
                    ("RLO", "LRO", "RLE", "LRE", "PDF", "LRI", "RLI", "FSI", "PDI") for c in title))


def _check_upload(token, video_id, channel_id):
    # Request only the one video's identity and its owner. No title, playlist or media URLs.
    path = "/youtube/v3/videos?" + urlencode({
        "id": video_id, "part": "snippet", "fields": "items(id,snippet/channelId)",
    })
    items = _google("www.googleapis.com", path, token=token).get("items")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise AppError("UNAVAILABLE", "This channel cannot see the video. Check the link and selected channel.")
    snippet = items[0].get("snippet")
    if items[0].get("id") != video_id or not isinstance(snippet, dict) or not snippet.get("channelId"):
        raise AppError("UNAVAILABLE", "YouTube could not confirm the uploader.")
    if snippet["channelId"] != channel_id:
        raise AppError("POLICY_DENIED", "This video belongs to another channel. Select the uploader's profile.")


def _channel(client, fields, cancellation, deadline, *, previous=None, upload_id=None, inspect_upload=None):
    body = urlencode(dict(client_id=client.client_id, client_secret=client.secret, **fields))
    reply = _google("oauth2.googleapis.com", "/token", body=body)
    token = reply.get("access_token")
    scope = reply.get("scope", _SCOPE if previous else None)
    if (reply.get("token_type") != "Bearer" or not isinstance(scope, str) or scope.split() != [_SCOPE]
            or not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token)):
        raise AppError("AUTH_REQUIRED", "Google did not grant YouTube read access.")
    _remaining(cancellation, deadline)
    data = _google("www.googleapis.com", _CHANNEL, token=token)
    items = data.get("items")
    page = data.get("pageInfo", {})
    if (not isinstance(items, list) or len(items) != 1 or data.get("nextPageToken")
            or not isinstance(page, dict) or page.get("totalResults", 1) != 1):
        raise AppError("UNAVAILABLE", "Select a Google account with exactly one accessible YouTube channel.")
    item = items[0]
    channel_id = item.get("id") if isinstance(item, dict) else None
    snippet = item.get("snippet") if isinstance(item, dict) else None
    title = snippet.get("title") if isinstance(snippet, dict) else None
    if (not isinstance(channel_id, str) or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id)
            or not valid_title(title)):
        raise AppError("UNAVAILABLE", "YouTube returned incomplete channel details.")
    if previous and channel_id != previous.channel["id"]:
        raise AppError("CONFLICT", "The channel has changed. Unlink it before choosing a different account.")
    if inspect_upload is not None:
        _remaining(cancellation, deadline)
        video = inspect_upload(token, channel_id)
        _remaining(cancellation, deadline)
    elif upload_id is not None:
        _remaining(cancellation, deadline)
        _check_upload(token, upload_id, channel_id)
        _remaining(cancellation, deadline)
    refresh = reply.get("refresh_token", previous.refresh_token if previous else None)
    connection = Connection({"id": channel_id, "title": title.strip()}, client.client_id, refresh)
    return (connection, video) if inspect_upload is not None else connection


def recheck(client, connection, cancellation, *, upload_id=None, inspect_upload=None):
    """Refresh only on user request. No browser, profile writes or download permissions here."""
    if (not isinstance(client, _Client) or not isinstance(connection, Connection)
            or client.client_id != connection.client_id):
        raise AppError("AUTH_REQUIRED", "The sign-in configuration changed. Reconnect your channel.")
    if upload_id is not None and (not isinstance(upload_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", upload_id)):
        raise AppError("INVALID_REQUEST")
    deadline = time.monotonic() + (35 if upload_id or inspect_upload else 25)
    fields = dict(grant_type="refresh_token", refresh_token=connection.refresh_token)
    return _bounded(lambda: _channel(client, fields, cancellation, deadline, previous=connection,
                                     upload_id=upload_id, inspect_upload=inspect_upload),
                    cancellation, deadline)


def connect(client, open_url, cancellation) -> Connection:
    """Call from a worker. open_url is invoked on a helper thread.

    AppError codes: INVALID_REQUEST for a bad client, CANCELLED or TIMEOUT for a
    stopped attempt, POLICY_DENIED for declined consent, AUTH_REQUIRED for token
    failure, NETWORK for transport errors, UNAVAILABLE for browser or API issues.
    """
    return authorize(client, open_url, cancellation, _SCOPE, _channel)


def authorize(client, open_url, cancellation, scope, exchange):
    """Run one local PKCE flow. Never combine portability with other scopes."""
    if scope not in (_SCOPE, "https://www.googleapis.com/auth/dataportability.youtube.private_videos"):
        raise AppError("INVALID_REQUEST")
    if not isinstance(client, _Client):
        raise AppError("INVALID_REQUEST", "Choose a Google OAuth Desktop app client.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    try:
        _check_cancelled(cancellation)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(4)
            redirect = f"http://127.0.0.1:{listener.getsockname()[1]}/"
            url = _AUTH + "?" + urlencode(dict(client_id=client.client_id, response_type="code",
                                              prompt="select_account consent",
                                              redirect_uri=redirect, scope=scope, access_type="offline",
                                              state=state, code_challenge=challenge, code_challenge_method="S256"))
            launch_failed = threading.Event()

            def launch():
                try:
                    if not cancellation.is_set() and open_url(url) is False:
                        launch_failed.set()
                except Exception:
                    launch_failed.set()

            threading.Thread(target=launch, daemon=True).start()
            if scope == _SCOPE:
                code = _callback(listener, state, cancellation, launch_failed)
            else:
                code = _callback(listener, state, cancellation, launch_failed, private=True)
        if isinstance(cancellation, SignInConsent):
            cancellation.exchanging.set()
        deadline = time.monotonic() + EXCHANGE_SECONDS
        fields = dict(code=code, redirect_uri=redirect, grant_type="authorization_code", code_verifier=verifier)
        return _bounded(lambda: exchange(client, fields, cancellation, deadline),
                        cancellation, deadline)
    except AppError:
        raise
    except Exception:
        raise AppError("UNAVAILABLE", "Unable to complete local Google sign-in. Try again.") from None
