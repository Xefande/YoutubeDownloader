
'''One-item execution inside the job worker's tool lease and account context.'''
from __future__ import annotations

import tempfile
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from .contracts import AppError, failed_item
from .media_export import repair_source
from .media_export import (
    destination, export, export_key, find_export, preflight, publish, verify_artifacts,
)
from .media_probe import engine, estimate, expand_urls, fetch, metadata, probe
from .media_select import catalog, make_plan

__all__ = ["probe", "expand_urls", "download_one", "verify_artifacts"]


def preview(plan):
    outputs = [dict(kind=out.kind, extension=out.ext, track_ids=[t.ref for t in out.tracks])
               for out in plan.outputs]
    tracks = {t.ref: t for out in plan.outputs for t in out.tracks}
    return dict(selected_track_ids=list(tracks), container=plan.outputs[0].ext,
                estimated_bytes=estimate(tracks.values()), missing=plan.warnings if plan.missing else [],
                outputs=outputs)


def describe(item, rows):
    first = rows[0]
    primary = first["artifact"]
    streams = primary["streams"]
    audio = next((s for s in streams if s["type"] == "audio"), None)
    width, height = first["width"], first["height"]
    item.update(artifacts=[r["artifact"] for r in rows], file_path=primary["file_path"],
                size_bytes=primary["size_bytes"], width=width, height=height,
                resolution=f"{width}x{height}" if width else None, has_video=bool(width),
                has_audio=audio is not None, audio_language=audio["language"] if audio else None)
    for row in rows:
        artifact = row["artifact"]
        for stream in artifact["streams"]:
            if stream["type"] == "subtitle":
                item["subtitles"].append(dict(language=stream["language"], source=stream["role"],
                                               file_path=artifact["file_path"], track_id=stream["track_id"],
                                               embedded=artifact["kind"] == "video"))


def mark_missing(plan, track, err):
    plan.missing.append(dict(kind=track.kind, language=track.lang, track_id=track.ref,
                             reason=err.code, retryable=err.retryable))
    plan.warnings.append(f"{track.kind}: {err.code}")


def execute(ydl, info, plan, opts, scope, item, check):
    guard = opts.get("_guard", nullcontext)
    cache = Path(opts.get("_cache_dir") or Path(opts["output"]) / ".yt-export-151")
    policy = opts.get("on_exists", "reuse")
    rows = []
    errors = []
    sources = {}
    reused = 0
    check()
    root = Path(opts["output"])
    if root.resolve() != root or not root.is_absolute() or cache.resolve() != cache:
        raise AppError("POLICY_DENIED", "Use an approved local output directory.")
    targets = [destination(info, opts, out, n) for n, out in enumerate(plan.outputs)]
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ytd-", dir=root, ignore_cleanup_errors=True) as scratch:
        work = Path(scratch)
        for n, (out, target) in enumerate(zip(plan.outputs, targets)):
            check()
            current = out.tracks[0]
            key = export_key(target, scope, out, opts)
            try:
                if policy == "reuse":
                    row = find_export(cache, key, target, out, check)
                    if row:
                        rows.append(row)
                        reused += 1
                        continue
                if policy == "fail" and target.exists():
                    raise AppError("OUTPUT_ERROR", "Output already exists.")
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.parent.resolve() != target.parent:
                    raise AppError("POLICY_DENIED")
                restore = repair_source(cache, target, out, opts, scope, check) if policy == "reuse" else {}
                inputs = []
                available = []
                for current in out.tracks:
                    try:
                        if current.ref in restore:
                            source, channel = restore[current.ref]
                            current = replace(current, stream=channel)
                            inputs.append(source)
                        else:
                            inputs.append(fetch(ydl, info, current, work, sources, check))
                        available.append(current)
                    except AppError as err:
                        if out.kind != "video" or current.kind == "video" or err.code in (
                                "CANCELLED", "POLICY_DENIED", "CONFLICT", "AUTH_REQUIRED", "OUTPUT_ERROR"):
                            raise
                        errors.append(err)
                        mark_missing(plan, current, err)
                if restore or len(available) < len(out.tracks):
                    if any(t.kind == "audio" for t in out.tracks) and not any(t.kind == "audio" for t in available):
                        raise errors[0]
                    out = replace(out, tracks=available)
                    key = export_key(target, scope, out, opts)
                    if restore and len(restore) == len(available):
                        # Every missing track failed again. Return the existing
                        # verified partial without copying a second full video.
                        row = find_export(cache, key, target, out, check)
                        if row:
                            rows.append(row)
                            reused += 1
                            continue
                current = out.tracks[0]
                tmp = work / f"export-{n}.{out.ext}"
                measured = export(out, inputs, tmp, opts, check)
                row = publish(cache, key, tmp, target, out, measured, policy, guard, check)
                rows.append(row)
                if row.get("journal_pending"):
                    plan.warnings.append("Publication journal requires reconciliation.")
                    err = AppError("OUTPUT_ERROR", retryable=True)
                    mark_missing(plan, current, err)
                    errors.append(err)
            except (OSError, AppError) as exc:
                err = exc if isinstance(exc, AppError) else AppError("OUTPUT_ERROR")
                if err.code in ("CANCELLED", "POLICY_DENIED", "CONFLICT"):
                    raise err
                if out.kind == "video":
                    raise err
                errors.append(err)
                mark_missing(plan, current, err)
    if not rows or rows[0]["artifact"]["kind"] != plan.outputs[0].kind:
        raise errors[0] if errors else AppError("VERIFICATION_FAILED")
    check()
    describe(item, rows)
    if plan.missing or errors:
        item.update(status="partial", error=AppError("PARTIAL").as_dict())
        if plan.missing:
            item["missing_outputs"] = plan.missing
    else:
        item["status"] = "reused" if reused == len(rows) else "completed"
    return item


def download_one(url, index, options, session, scope, check, progress):
    check()
    with engine(options, session, check, progress) as ydl:
        info = metadata(ydl, url, check)
        item = failed_item(index, url, options, AppError("INTERNAL"))
        item.update(error=None, video_id=info["id"])
        if options.get("after"):
            day = info.get("upload_date") or ""
            if day < options["after"].replace("-", ""):
                item.update(status="skipped", warnings=["BEFORE_DATE" if day else "UNKNOWN_DATE"])
                return item
        plan = make_plan(catalog(info, scope), options)
        item.update(requested_quality=plan.requested, selected_quality=plan.selected, tried_qualities=plan.tried,
                    fallback_reason=plan.reason, warnings=plan.warnings)
        preflight(plan, options, check)
        if options.get("dry_run"):
            item.update(status="planned", plan=preview(plan))
            return item
        try:
            return execute(ydl, info, plan, options, scope, item, check)
        except OSError:
            raise AppError("OUTPUT_ERROR") from None
