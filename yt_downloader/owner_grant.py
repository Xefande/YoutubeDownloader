"""Private-upload portability grants. Only the protected profile store receives grants."""
from __future__ import annotations

import http.client
import re
import time
from urllib.parse import urlencode

from . import google_channel as google
from .contracts import AppError

SCOPE = "https://www.googleapis.com/auth/dataportability.youtube.private_videos"
_API = "dataportability.googleapis.com"
_TIME = "ACCESS_TYPE_TIME_BASED"
_ONCE = "ACCESS_TYPE_ONE_TIME"
# Google's signed links expire in six hours, but the same export is available for 14 days.
# https://developers.google.com/data-portability/user-guide/methods
_RETENTION = 14 * 86400
_FIELDS = {"client_id", "scope", "access_token", "expires_at", "refresh_token",
           "refresh_expires_at", "archiveJobId", "accessType", "completed_at"}


def _expired():
    return AppError("AUTH_REQUIRED", "Private video export permission is missing or expired.",
                    "Reconnect private video export in Settings.")


def _token(value):
    return isinstance(value, str) and re.fullmatch(r"[!-~]{1,8192}", value)


def _job(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value)


def _request(host, path, **kwargs):
    try:
        result = google._google(host, path, **kwargs)
    except AppError as error:
        if error.code == "AUTH_REQUIRED":
            raise _expired() from None
        if error.code == "POLICY_DENIED":
            raise AppError("POLICY_DENIED", "Google denied private video export for this account.",
                           "Check export access in Settings > YouTube and use the account that uploaded the video.") from None
        if error.code in ("NETWORK", "JOB_NOT_FOUND", "TIMEOUT"):
            raise AppError(error.code) from None
        raise AppError("UNAVAILABLE", "Google could not provide the export. Try again later.") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise AppError("NETWORK", "The connection to Google was interrupted.") from None
    if not isinstance(result, dict):
        raise AppError("UNAVAILABLE", "Google returned an invalid response.")
    return result


def _exchange(client, fields, stop=None, deadline=None):
    now = int(time.time())
    body = urlencode(dict(client_id=client.client_id, client_secret=client.secret, **fields))
    data = _request("oauth2.googleapis.com", "/token", body=body)
    if stop is not None:
        google._remaining(stop, deadline)
    scope = data.get("scope", SCOPE if "refresh_token" in fields else None)
    ttl = data.get("expires_in")
    refresh = data.get("refresh_token", fields.get("refresh_token"))
    if (scope != SCOPE or data.get("token_type") != "Bearer" or not _token(data.get("access_token"))
            or type(ttl) is not int or ttl <= 45 or (refresh is not None and not _token(refresh))):
        raise _expired()
    grant = dict(client_id=client.client_id, scope=SCOPE, access_token=data["access_token"],
                 expires_at=now + ttl - 45)
    if refresh:
        grant["refresh_token"] = refresh
        if "refresh_token_expires_in" in data:
            lifetime = data["refresh_token_expires_in"]
            if type(lifetime) is not int or lifetime <= 45:
                raise _expired()
            grant["refresh_expires_at"] = now + lifetime - 45
    return grant


def connect(client, open_url, cancellation) -> dict:
    return google.authorize(client, open_url, cancellation, SCOPE, _exchange)


def _storage_url(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,16384}", value)
            or "\\" in value or "#" in value
            or not re.fullmatch(r"https://(?:[a-z0-9][a-z0-9.-]*\.)?storage\.googleapis\.com/[^?]+\?.+", value)):
        raise AppError("POLICY_DENIED", "Google returned an unsupported archive address.")
    return value


def urls(client, grant: dict, check, progress, persist) -> list[str]:
    """Caller serializes profile read/update. Signed URLs stay in the reader's memory."""
    check()
    if (not isinstance(grant, dict) or set(grant) - _FIELDS or grant.get("scope") != SCOPE
            or grant.get("client_id") != client.client_id or not _token(grant.get("access_token"))
            or any(type(grant[key]) is not int for key in ("expires_at", "refresh_expires_at", "completed_at")
                   if key in grant)
            or "expires_at" not in grant or ("refresh_token" in grant and not _token(grant["refresh_token"]))
            or ("archiveJobId" in grant and not _job(grant["archiveJobId"]))
            or grant.get("accessType", _ONCE) not in (_TIME, _ONCE)):
        raise _expired()

    def save(**fields):
        grant.update(fields)
        persist(grant.copy())
        check()

    progress(dict(phase="probing"))
    delay = 5
    started = time.monotonic()
    job = grant.get("archiveJobId")
    retried_auth = False
    while True:
        check()
        now = int(time.time())
        if now >= grant.get("refresh_expires_at", now + 1):
            raise _expired()
        if now >= grant["expires_at"] or retried_auth:
            if not grant.get("refresh_token"):
                raise _expired()
            save(**_exchange(client, dict(grant_type="refresh_token", refresh_token=grant["refresh_token"])))
        if not job:
            result = _request(_API, "/v1/portabilityArchive:initiate",
                              token=grant["access_token"], body={"resources": ["youtube.private_videos"]},
                              json_body=True)
            job = result.get("archiveJobId")
            access = result.get("accessType", _ONCE)
            if not _job(job) or access not in (_TIME, _ONCE):
                raise AppError("UNAVAILABLE", "Google did not confirm the private video export.")
            # Save before checking cancellation so the next request can resume this export.
            grant.pop("completed_at", None)
            save(archiveJobId=job, accessType=access)
        try:
            state = _request(_API, f"/v1/archiveJobs/{job}/portabilityArchiveState",
                             token=grant["access_token"])
        except AppError as error:
            # Retry a read once if the server expired our token ahead of the local clock.
            if error.code == "AUTH_REQUIRED" and grant.get("refresh_token") and not retried_auth:
                retried_auth = True
                continue
            if error.code != "JOB_NOT_FOUND":
                raise
            if grant.get("accessType") != _TIME or "completed_at" not in grant:
                raise _expired() from None
            if now < grant["completed_at"] + _RETENTION:
                raise AppError("UNAVAILABLE", "The existing Google export is temporarily unavailable.",
                               "Try the same export again later.", retryable=True) from None
            job = None
            continue
        retried_auth = False
        check()
        if state.get("state") == "COMPLETE":
            links = state.get("urls")
            if not isinstance(links, list) or not links:
                raise AppError("UNAVAILABLE", "Google returned no private video archives.")
            result = [_storage_url(link) for link in links]
            if "completed_at" not in grant:
                save(completed_at=int(time.time()))
            return result
        if state.get("state") != "IN_PROGRESS":
            raise AppError("UNAVAILABLE", "Google could not complete the private video export.")
        if time.monotonic() - started >= 7 * 86400:
            raise AppError("TIMEOUT", "Google is still preparing the export. Resume later.")
        for _ in range(delay * 5):
            check()
            time.sleep(.2)
        delay = min(60, delay * 2)
