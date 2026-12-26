"""Plan and publish a single local original from the verified owner's archive."""
from contextlib import nullcontext
import json
import math
from pathlib import Path
import tempfile

from . import media_export as media
from .contracts import AppError
from .media_pipeline import describe, preview
from .media_select import LADDER, catalog, digest, make_plan


def _probe(source, video, check):
    if (str(source).startswith(("\\\\", "//")) or not source.is_absolute()
            or source.resolve() != source or not source.is_file() or source.is_symlink()):
        raise AppError("POLICY_DENIED", "Use a local original video file.")
    if video.get("size") is not None and source.stat().st_size != video["size"]:
        raise AppError("VERIFICATION_FAILED", "Original video size mismatch.")
    raw = media.run("ffprobe", ["-v", "error", "-protocol_whitelist", "file",
                               "-format_whitelist", "mov,matroska,webm,avi,flv,mpeg,mpegts,ogg,asf",
                               "-count_packets", "-show_streams", "-show_format", "-of", "json",
                               str(source)], check)
    try:
        data = json.loads(raw)
        streams = data["streams"]
        pictures = [s for s in streams if s["codec_type"] == "video"
                    and not s.get("disposition", {}).get("attached_pic")]
        sounds = [s for s in streams if s["codec_type"] == "audio"]
        if len(pictures) != 1 or len(sounds) > 1:
            raise AppError("FORMAT_UNAVAILABLE", "The original must contain one video and at most one audio track.")
        picture = pictures[0]
        sound = sounds[0] if sounds else {}
        if any(int(s.get("nb_read_packets") or 0) <= 0 for s in [picture, *sounds]):
            raise ValueError
        duration = float(data["format"]["duration"])
        expected = video.get("duration")
        if not math.isfinite(duration) or duration <= 0 or (
                expected is not None and abs(duration - expected) > 1.0):
            raise ValueError
        width, height = media.dimensions(picture)
        if min(width, height) <= 0 or any(
                video.get(key) is not None and video[key] != side
                for key, side in (("width", width), ("height", height))):
            raise ValueError
        rate, divisor = picture["avg_frame_rate"].split("/")
        transfer = picture.get("color_transfer")
        dynamic_range = {"smpte2084": "HDR", "arib-std-b67": "HLG", "bt709": "SDR",
                         "smpte170m": "SDR", "iec61966-2-1": "SDR"}.get(transfer)
        return dict(width=width, height=height, dynamic_range=dynamic_range, vcodec=picture["codec_name"], acodec=sound["codec_name"] if sounds else "none",
                    audio_channels=sound.get("channels"), language=sound.get("tags", {}).get("language"),
                    fps=float(rate) / float(divisor) if float(divisor) else None,
                    vbr=float(picture.get("bit_rate") or 0) / 1000, filesize=source.stat().st_size)
    except (ValueError, KeyError, TypeError, IndexError):
        raise AppError("VERIFICATION_FAILED", "The original video does not match the archive metadata.") from None


def _plan(video, options, fmt, scope):
    if (options.get("mode", "video") not in ("video", "video_only") or options.get("audio_layout", "mux") != "mux"
            or options.get("container", "auto") not in ("auto", "mp4", "mkv")
            or any(options.get(k) for k in ("video_track_id", "audio_track_ids", "subtitle_track_ids",
                                            "channels", "sample_rate_hz", "audio_bitrate_kbps"))):
        raise AppError("FORMAT_UNAVAILABLE", "Choose video with default tracks and MP4 or MKV.")
    silent = fmt.get("acodec") == "none"
    if silent or options.get("mode") == "video_only":
        if (options.get("audio_lang", "default") != "default" or options.get("audio_languages")
                or options.get("audio_kind", "any") != "any" or options.get("all_audio")
                or options.get("strict_language")):
            raise AppError("FORMAT_UNAVAILABLE", "The requested audio is unavailable for this video.")
        options = dict(options, mode="video_only")
    requested = options.get("quality", "best")
    native = min(fmt["width"], fmt["height"])
    scale = requested != "best" and native > int(requested[:-1])
    if scale:
        if fmt.get("dynamic_range") in ("HDR", "HLG"):
            raise AppError("FORMAT_UNAVAILABLE", "Choose native resolution to preserve the HDR original.")
        target = int(requested[:-1])
        def fit(side):
            return max(2, round(side * target / native / 2) * 2)
        fmt.update(width=fit(fmt["width"]), height=fit(fmt["height"]), vcodec="h264",
                   filesize=None, vbr=None)
    tier = f"{min(fmt['width'], fmt['height'])}p"
    if tier not in LADDER and requested != "best":
        if options.get("fallback") == "exact":
            raise AppError("FORMAT_UNAVAILABLE", "The original does not match the exact resolution.")
        # An atypical native size has no public tier. Preserve its measured dimensions.
        selection = dict(options, quality="best")
    else:
        selection = options
    fmt.update(format_id=digest(scope, fmt), audio_role="original", audio_is_default=True)
    info = dict(id=video["id"], title=video["title"], upload_date=video.get("upload_date"), formats=[fmt])
    plan = make_plan(catalog(info, scope), selection)
    if silent:
        plan.warnings.append("The verified original has no audio track. Saved video will be silent.")
    if selection is not options:
        plan.requested = requested
        plan.tried = list(LADDER[LADDER.index(requested):])
        plan.reason = "QUALITY_UNAVAILABLE"
    if scale:
        plan.warnings.append(f"Original scaled to {tier} to respect the selected resolution.")
    return info, plan, scale


def _publish(source, info, plan, options, scope, scale, check, progress):
    out = plan.outputs[0]
    naming = dict(options, quality=plan.selected or "native")
    target = media.destination(info, naming, out, 0)
    cache = Path(options.get("_cache_dir") or Path(options["output"]) / ".yt-export-151")
    if cache.resolve() != cache or str(cache).startswith(("\\\\", "//")):
        raise AppError("POLICY_DENIED")
    policy = options.get("on_exists", "reuse")
    key = media.export_key(target, scope, out, options)
    if policy == "reuse":
        row = media.find_export(cache, key, target, out, check)
        if row:
            return row, "reused"
    if policy == "fail" and target.exists():
        raise AppError("OUTPUT_ERROR", "Output already exists.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.parent.resolve() != target.parent:
        raise AppError("POLICY_DENIED")
    with tempfile.TemporaryDirectory(prefix=".ytd-", dir=target.parent, ignore_cleanup_errors=True) as scratch:
        progress(dict(phase="converting"))
        if scale:
            fmt = out.tracks[0].fmt
            scaled = Path(scratch) / "scaled.mkv"
            media.run("ffmpeg", ["-nostdin", "-v", "error", "-n", "-xerror", "-protocol_whitelist",
                                 "file", "-i", str(source), "-map", "0:V:0", "-map", "0:a:0?",
                                 "-map_metadata", "-1", "-map_chapters", "-1",
                                 "-vf", f"scale={fmt['width']}:{fmt['height']}:flags=lanczos",
                                 "-c:v", "libx264", "-crf", "17", "-c:a", "copy", str(scaled)], check)
            source = scaled
        tmp = Path(scratch) / f"export.{out.ext}"
        measured = media.export(out, [source] * len(out.tracks), tmp, options, check, progress)
        progress(dict(phase="publishing"))
        row = media.publish(cache, key, tmp, target, out, measured, policy,
                            options.get("_guard", nullcontext), check)
        return row, "completed"


def save(video, options, path, check, progress, item):
    """The caller owns the source lifetime and supplies the authorized job guard."""
    check()
    item.update(video_id=video["id"], error=None)
    if options.get("after") and (video.get("upload_date") or "") < options["after"].replace("-", ""):
        item.update(status="skipped", warnings=["BEFORE_DATE" if video.get("upload_date") else "UNKNOWN_DATE"])
        return item
    progress(dict(phase="planning"))
    try:
        source = Path(path) if path is not None else None
        if source is None:
            if not options.get("dry_run") or not video.get("width") or not video.get("height"):
                raise AppError("FORMAT_UNAVAILABLE", "Original dimensions are unavailable for planning.")
            fmt = dict(width=video["width"], height=video["height"], vcodec="h264", acodec="aac",
                       filesize=video.get("size"))
        else:
            fmt = _probe(source, video, check)
        scope = digest("owner", video["channel_id"], video["id"], options.get("_scope"), options.get("_cache_dir"),
                       media.fingerprint(source) if source else None)
        info, plan, scale = _plan(video, options, fmt, scope)
        item.update(requested_quality=plan.requested, selected_quality=plan.selected,
                    tried_qualities=plan.tried, fallback_reason=plan.reason, warnings=plan.warnings)
        media.preflight(plan, options, check)
        if options.get("dry_run"):
            if source is None:
                plan.warnings.append("Archive metadata only. Audio and container require file verification.")
            item.update(status="planned", plan=preview(plan))
            return item
        row, status = _publish(source, info, plan, options, scope, scale, check, progress)
        check()
        describe(item, [row])
        if row.get("journal_pending"):
            plan.warnings.append("Publication journal requires reconciliation.")
        if plan.missing or row.get("journal_pending"):
            item.update(status="partial", error=AppError("PARTIAL").as_dict())
            if plan.missing:
                item["missing_outputs"] = plan.missing
        else:
            item["status"] = status
        return item
    except OSError:
        raise AppError("OUTPUT_ERROR") from None
