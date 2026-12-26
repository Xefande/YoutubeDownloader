"""A profile's own private upload. Never start an export for another user's video."""
from __future__ import annotations

import re
import tempfile
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlencode

from . import google_channel, owner_archive, owner_grant, owner_media
from .contracts import AppError, failed_item, source
from .tool_access import ToolsBusy, tool_access


_OTHER_CHANNEL = "The private video does not belong to this channel."


def _number(value):
    if not isinstance(value, (str, int)) or not re.fullmatch(r"[1-9][0-9]{0,15}", str(value)):
        return None
    return int(value)


def _lookup(token, channel_id, ident):
    def one(part, fields):
        query = urlencode(dict(id=ident, part=part, fields=f"items(id,{fields})"))
        data = google_channel._google("www.googleapis.com", "/youtube/v3/videos?" + query, token=token)
        items = data.get("items")
        if (not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict)
                or items[0].get("id") != ident):
            raise AppError("UNAVAILABLE", "The linked channel cannot access this video.")
        return items[0]

    entry = one("snippet,status", "snippet(channelId,title,publishedAt),status/privacyStatus")
    status = entry.get("status")
    visibility = status.get("privacyStatus") if isinstance(status, dict) else None
    if visibility in ("public", "unlisted"):
        return None
    snippet = entry.get("snippet") or {}
    if visibility != "private" or not isinstance(snippet, dict) or snippet.get("channelId") != channel_id:
        raise AppError("POLICY_DENIED", _OTHER_CHANNEL)
    if not google_channel.valid_title(snippet.get("title")):
        raise AppError("UNAVAILABLE", "YouTube did not identify this upload.")

    # fileDetails is owner-only. Never ask for another channel's original file data.
    details = one("fileDetails", "fileDetails(fileName,fileSize,durationMs,videoStreams,audioStreams)").get("fileDetails")
    if not isinstance(details, dict):
        raise AppError("UNAVAILABLE", "YouTube did not provide the original upload details.")
    streams = details.get("videoStreams") or []
    stream = streams[0] if isinstance(streams, list) and len(streams) == 1 else None
    if not isinstance(stream, dict):
        raise AppError("FORMAT_UNAVAILABLE", "YouTube could not identify a single original video track.")
    width, height = _number(stream.get("widthPixels")), _number(stream.get("heightPixels"))
    if stream.get("rotation") in ("clockwise", "counterClockwise"):
        width, height = height, width
    duration = _number(details.get("durationMs"))
    day = str(snippet.get("publishedAt") or "")[:10].replace("-", "")
    filename = details.get("fileName")
    video = dict(id=ident, channel_id=channel_id, title=snippet["title"],
                 filename=filename if isinstance(filename, str) else None,
                 upload_date=day if re.fullmatch("[0-9]{8}", day) else "",
                 size=_number(details.get("fileSize")), duration=duration/1000 if duration else None,
                 width=width, height=height)
    audio = details.get("audioStreams")
    for kind, track in (("vcodec", stream),
                        ("acodec", audio[0] if isinstance(audio, list) and len(audio) == 1 else {})):
        codec = track.get("codec") if isinstance(track, dict) else None
        if isinstance(codec, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", codec):
            video[kind] = codec
    return video


def _inspect_channel(service, profile, instance, lock, revision, cancel, inspect):
    """Verify the same desktop channel before and after the read-only request."""
    if not revision or service.desktop_lock(profile, instance) != lock:
        raise AppError("CONFLICT")
    connection = service.saved_channel(profile, instance, revision)
    checked, result = google_channel.recheck(service.google_client(), connection, cancel, inspect_upload=inspect)
    cancel.check()
    if checked.channel["id"] != connection.channel["id"]:
        raise AppError("CONFLICT")
    with service._transaction(profile, {"channel": "gui"}, instance=instance, cancellation=cancel) as record:
        cancel.check()
        if (record.get("desktop_lock") != lock or revision != record.get("google_revision")
                or not record.get("google_grant") or connection.channel != record.get("google_channel")):
            raise AppError("CONFLICT")
        if checked.refresh_token != connection.refresh_token:
            record["google_grant"]["refresh_token"] = checked.refresh_token
    return checked.channel["id"], result


def inspect_link(service, profile, instance, lock, revision, url, cancel):
    """Local desktop only. Read one video's metadata before asking for any new access."""
    ident = source(url)[0]
    channel, video = _inspect_channel(service, profile, instance, lock, revision, cancel,
                                      lambda token, channel: _lookup(token, channel, ident))
    if not video or channel != video["channel_id"]:
        raise AppError("UNAVAILABLE", "Choose the channel that uploaded this private video.")
    return video


def inspect_batch(service, profile, instance, lock, revision, urls, cancel):
    """Count only owned private videos. Do not fetch file details or start an archive."""
    ids = list(dict.fromkeys(source(url)[0] for url in urls))

    def inspect(token, channel):
        owned = set()
        for start in range(0, len(ids), 50):
            cancel.check()
            group = ids[start:start + 50]
            query = urlencode(dict(id=",".join(group), part="snippet,status",
                                   fields="items(id,snippet/channelId,status/privacyStatus)"))
            data = google_channel._google("www.googleapis.com", "/youtube/v3/videos?" + query, token=token)
            for entry in data.get("items") or []:
                if (isinstance(entry, dict) and entry.get("id") in group
                        and (entry.get("status") or {}).get("privacyStatus") == "private"
                        and (entry.get("snippet") or {}).get("channelId") == channel):
                    owned.add(entry["id"])
        return len(owned)

    return _inspect_channel(service, profile, instance, lock, revision, cancel, inspect)[1]


def _tracks(video, scope):
    from .media_select import catalog
    fmt = dict(format_id="original", width=video["width"], height=video["height"],
               vcodec=video.get("vcodec", "unknown"), acodec=video.get("acodec", "none"),
               audio_role="original", audio_is_default=True)
    return catalog(dict(id=video["id"], formats=[fmt], extractor_key="PrivateOriginal"), scope)


def probe(video, scope):
    return dict(video_id=video["id"], title=video["title"], estimated_bytes=video["size"],
                expires_in_seconds=900, access_mode="linked",
                tracks=[t.public() for t in _tracks(video, scope)])


def _client(service, grant):
    client = service.google_client()
    if client is None:
        # A development worker may read the publisher's *local* client only after
        # the caller's existing export grant has passed the protected profile guard.
        client = google_channel.source_client()
    if not client or grant.get("client_id") != client.client_id:
        raise AppError("AUTH_REQUIRED", "Reconnect your channel and private uploads in Settings.")
    return client


def identify(service, profile, url, check):
    """Fetch metadata only. A preview must not initiate an export."""
    ident = source(url)[0]
    with service.guard(*profile) as record:
        if not record or not record.get("owner_grant") or not record.get("google_channel"):
            raise AppError("AUTH_REQUIRED", "Enable private uploads for this profile in Settings.")
        connection = google_channel.Connection(dict(record["google_channel"]), **record["google_grant"])
        revision = record["google_revision"]
        grant = dict(record["owner_grant"])
    client = _client(service, grant)

    class Cancel:
        def is_set(self):
            check()
            return False

    updated, video = google_channel.recheck(
        client, connection, Cancel(), inspect_upload=lambda token, channel: _lookup(token, channel, ident))
    check()
    if (updated.channel["id"] != connection.channel["id"] or video is not None
            and (video["id"] != ident or video["channel_id"] != connection.channel["id"])):
        raise AppError("CONFLICT", "The selected upload or channel changed.")
    if updated.refresh_token != connection.refresh_token:
        args, instance, context, access = profile
        from .account_policy import check_scope
        with service._transaction(args["profile"], context, instance=instance) as record:
            check_scope(record, context, access)
            if record.get("google_revision") != revision or not record.get("owner_grant"):
                raise AppError("CONFLICT")
            record["google_grant"]["refresh_token"] = updated.refresh_token
    else:
        with service.guard(*profile) as record:
            if record.get("google_revision") != revision or not record.get("owner_grant"):
                raise AppError("CONFLICT")
    return video


def _urls(service, profile, check, progress):
    from .account_policy import check_scope
    args, instance, context, access = profile
    with service.guard(*profile) as record:
        before = deepcopy(record.get("owner_grant"))
    if not before:
        raise AppError("AUTH_REQUIRED")
    client = _client(service, before)

    def persist(current):
        nonlocal before
        with service._transaction(args["profile"], context, instance=instance) as record:
            check_scope(record, context, access)
            if before != record.get("owner_grant"):
                raise AppError("CONFLICT")
            record["owner_grant"] = current
            record["deadline"] = (current.get("refresh_expires_at") if current.get("refresh_token")
                                  else current["expires_at"])
        before = dict(current)

    return owner_grant.urls(client, dict(before), check, progress, persist)


def download(service, profile, url, index, options, check, progress):
    """Return None only for a public/unlisted URL, which uses the regular media engine."""
    try:
        video = identify(service, profile, url, check)
    except AppError as exc:
        # A foreign upload is a per-link denial. All other policy failures,
        # including a revoked grant or a changed profile, still stop the worker.
        if exc.code != "POLICY_DENIED" or exc.message != _OTHER_CHANNEL:
            raise
        check()
        return failed_item(index, url, options, exc)
    if video is None:
        return None
    if options.get("video_track_id") or options.get("audio_track_ids"):
        from .media_select import exact
        tracks = _tracks(video, options["_scope"])
        options = dict(options)
        if options.get("video_track_id"):
            exact([t for t in tracks if t.kind == "video"], [options.pop("video_track_id")])
        if options.get("audio_track_ids"):
            exact([t for t in tracks if t.kind == "audio"], options.pop("audio_track_ids"))
            options.update(audio_lang="original", strict_language=True)
    item = failed_item(index, url, options, AppError("INTERNAL"))
    item.update(error=None, video_id=video["id"])
    if options.get("after") and video["upload_date"] < options["after"].replace("-", ""):
        item.update(status="skipped", warnings=["BEFORE_DATE" if video["upload_date"] else "UNKNOWN_DATE"])
        return item
    if options.get("dry_run"):
        return owner_media.save(video, options, None, check, progress, item)
    if options.get("mode", "video") not in ("video", "video_only"):
        raise AppError("FORMAT_UNAVAILABLE", "Choose Video + audio or Video only for a private original.")
    root = Path(options["output"])
    if not root.is_absolute() or root.resolve() != root:
        raise AppError("POLICY_DENIED")
    check()
    try:
        # Never hold the profile writer lock while Google prepares an archive.
        # A concurrent worker can retry when preparation has completed.
        with tool_access(Path(options["_cache_dir"]), exclusive=True):
            urls = _urls(service, profile, check, progress)
        check()
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".ytd-", dir=root) as folder:
            path = Path(folder) / "upload.media"
            owner_archive.fetch(urls, video, path, check, progress)
            check()
            return owner_media.save(video, options, path, check, progress, item)
    except ToolsBusy:
        raise AppError("TOOLS_BUSY", "Google is preparing another export for this profile.") from None
    except OSError:
        raise AppError("OUTPUT_ERROR", "Could not save this private upload.") from None
