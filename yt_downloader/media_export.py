
'''Explicit stream mapping, measured output and no-replace publication.'''
from __future__ import annotations

import hashlib
from dataclasses import replace
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import app_paths
from .contracts import AppError
from .media_select import codec, digest

LANGS = dict(pair.split(":") for pair in (
    "hu:hun en:eng de:deu es:spa it:ita fr:fra cs:ces pl:pol sk:slk pt:por ja:jpn zh:zho ko:kor "
    "ru:rus nl:nld sr:srp sv:swe no:nor da:dan fi:fin ro:ron hr:hrv tr:tur uk:ukr ar:ara hi:hin "
    "id:ind th:tha vi:vie el:ell he:heb bg:bul ca:cat fa:fas sl:slv et:est lt:lit lv:lav").split())
ENCODERS = {"mp3": "libmp3lame", "aac": "aac", "m4a": "aac", "opus": "libopus",
            "wav": "pcm_s16le", "flac": "flac"}
SUBCODEC = {"mp4": "mov_text", "vtt": "webvtt", "srt": "subrip", "ass": "ass", "ssa": "ass"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tool(name):
    path = app_paths.get_tool_path(name)
    if not path.is_file():
        raise AppError("TOOL_MISSING", f"{name} is missing.", "Use Update tools.")
    return str(path.resolve())


def run(name, args, check, timeout=3600):
    check()
    try:
        with subprocess.Popen([tool(name), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, creationflags=NO_WINDOW) as p:
            try:
                for _ in range(timeout * 4):
                    try:
                        out, err = p.communicate(timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        check()
                else:
                    raise AppError("TIMEOUT")
            except BaseException:
                p.kill()
                p.communicate()
                raise
            if p.returncode or err:
                if b"no space" in err.lower() or b"permission denied" in err.lower():
                    raise AppError("OUTPUT_ERROR")
                raise AppError("VERIFICATION_FAILED", f"{name} could not process the media.")
            return out
    except OSError:
        raise AppError("TOOL_MISSING", f"Cannot launch {name}.") from None


def encoding(out, opts):
    if out.kind != "audio" or opts.get("mode") in ("video", "audio_original"):
        return "copy"
    if out.ext in ("m4a", "aac") and codec(out.tracks[0].fmt["acodec"]) == "aac" and not any(
            key in opts for key in ("channels", "sample_rate_hz", "audio_bitrate_kbps")):
        return "copy"
    return ENCODERS[out.ext]


def preflight(plan, opts, check):
    tool("ffprobe")
    tool("ffmpeg")
    codecs = {encoding(out, opts) for out in plan.outputs} - {"copy"}
    if not codecs:
        return
    rate = opts.get("sample_rate_hz")
    bitrate = opts.get("audio_bitrate_kbps")
    if "libopus" in codecs and rate not in (None, 24000, 48000):
        raise AppError("FORMAT_UNAVAILABLE", "Opus requires 24000 or 48000 Hz.")
    if "libmp3lame" in codecs:
        if rate == 96000 or bitrate and (bitrate > 320 or rate in (22050, 24000) and bitrate > 160):
            raise AppError("FORMAT_UNAVAILABLE", "Unsupported MP3 rate.")
    if "aac" in codecs and bitrate and bitrate > 6 * (rate or 48000) * opts.get("channels", 1) / 1000:
        raise AppError("FORMAT_UNAVAILABLE", "Requested AAC bitrate exceeds the encoder limit.")
    encoders = run("ffmpeg", ["-v", "error", "-encoders"], check, 15).decode("utf8", "replace")
    if not all(re.search(rf"\s{c}\s", encoders) for c in codecs):
        raise AppError("TOOL_MISSING", "Requested audio encoder missing.")


def inspect(path, check):
    if path.is_symlink() or not path.is_file() or path.stat().st_size < 1:
        raise AppError("VERIFICATION_FAILED", "Empty or missing output.")
    raw = run("ffprobe", ["-v", "error", "-protocol_whitelist", "file", "-count_packets",
                          "-show_streams", "-show_format", "-of", "json", str(path)], check)
    try:
        return json.loads(raw)["streams"]
    except (ValueError, KeyError):
        raise AppError("VERIFICATION_FAILED", "No readable streams.") from None


def dimensions(s):
    w, h = s["width"], s["height"]
    angle = next((v["rotation"] for v in s.get("side_data_list", []) if "rotation" in v),
                 s.get("tags", {}).get("rotate") or 0)
    return (h, w) if int(angle) % 180 == 90 else (w, h)


def matches_video_size(stream, track):
    # The catalog can describe encoded or display dimensions for rotated video.
    expected = track.fmt.get("width"), track.fmt.get("height")
    return None in expected or expected in ((stream["width"], stream["height"]), dimensions(stream))


def language_tag(language):
    base = language.split("-")[0]
    return LANGS.get(base, base if len(base) == 3 else "und")


def export(out, inputs, target, opts, check, progress=None):
    # Reuse an input index when a combined source supplies both picture and sound.
    paths = list(dict.fromkeys(inputs))
    args = ["-nostdin", "-v", "error", "-n", "-xerror"]
    if out.kind == "video":
        args += ["-copyts"]
        if all(track.fmt.get("protocol") == "m3u8_native" for track in out.tracks if track.kind != "subtitle"):
            # MPEG-TS can start at a nonzero transport timestamp.
            args += ["-start_at_zero"]
    for path in paths:
        args += ["-protocol_whitelist", "file", "-i", str(path)]
    counts = dict(video=0, audio=0, subtitle=0)
    for path, track in zip(inputs, out.tracks):
        kind = track.kind
        key = kind[0]
        stream = "V" if kind == "video" else key
        args += ["-map", f"{paths.index(path)}:{stream}:{track.stream}"]
        if kind != "video":
            spec = f"{key}:{counts[kind]}"
            args += [f"-metadata:s:{spec}", "language=" + language_tag(track.lang),
                     f"-metadata:s:{spec}", "title=" + track.role,
                     f"-metadata:s:{spec}", "handler_name=" + track.role,
                     f"-disposition:{spec}", "default" if not counts[kind] else "0"]
        counts[kind] += 1
    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-dn", "-c", "copy"]
    if counts["subtitle"]:
        args += ["-c:s", SUBCODEC.get(out.ext, "srt")]
    encoder = encoding(out, opts)
    if encoder != "copy":
        args += ["-c:a", encoder]
        for key, flag in (("channels", "-ac"), ("sample_rate_hz", "-ar"), ("audio_bitrate_kbps", "-b:a")):
            if key in opts:
                args += [flag, str(opts[key]) + ("k" if flag == "-b:a" else "")]
    run("ffmpeg", [*args, str(target)], check)
    if progress is not None:
        progress(dict(phase="verifying"))
    streams = inspect(target, check)
    if len(streams) != len(out.tracks):
        raise AppError("VERIFICATION_FAILED", "Unexpected stream count.")
    result = []
    first_audio = True
    width = height = None
    for s, track in zip(streams, out.tracks):
        kind = track.kind
        actual = s.get("codec_name")
        default = bool(s.get("disposition", {}).get("default"))
        if s.get("codec_type") != kind or not actual or int(s.get("nb_read_packets") or 0) <= 0:
            raise AppError("VERIFICATION_FAILED", "Unexpected stream type or missing packets.")
        if kind == "video":
            width, height = dimensions(s)
            if s.get("disposition", {}).get("attached_pic") or actual != codec(track.fmt["vcodec"]):
                raise AppError("VERIFICATION_FAILED", "Unexpected video or attached picture.")
            if not matches_video_size(s, track):
                raise AppError("VERIFICATION_FAILED", "Video dimensions differ from the selected format.")
        if kind == "audio":
            expected = codec(track.fmt["acodec"]) if encoder == "copy" else {
                "libmp3lame": "mp3", "libopus": "opus"}.get(encoder, encoder)
            if expected != actual or (out.kind == "video" and default != first_audio):
                raise AppError("VERIFICATION_FAILED", "Incorrect audio codec or disposition.")
            first_audio = False
            if out.kind == "audio" and (int(s["sample_rate"]) != opts.get("sample_rate_hz", int(s["sample_rate"]))
                                        or s["channels"] != opts.get("channels", s["channels"])):
                raise AppError("VERIFICATION_FAILED", "Incorrect channel count or sample rate.")
        if kind == "subtitle":
            if actual != SUBCODEC.get(out.ext, "subrip"):
                raise AppError("VERIFICATION_FAILED", "Unexpected subtitle codec.")
            if out.kind == "subtitle":
                body = target.read_text("utf-8-sig")
                cues = re.findall(r"(?m)^[^\n]*-->[^\n]*\n([^\r\n]+)", body)
                if out.ext in ("ssa", "ass"):
                    cues = [line.split(",", 9)[-1] for line in body.splitlines() if line.startswith("Dialogue:")]
                if not any(re.sub(r"<[^>]*>|\{[^}]*\}", "", cue).strip() for cue in cues):
                    raise AppError("VERIFICATION_FAILED", "Empty subtitle.")
        if kind != "video" and out.kind == "video" and language_tag(track.lang) != "und":
            if s.get("tags", {}).get("language") != language_tag(track.lang):
                raise AppError("VERIFICATION_FAILED", "Language tag mismatch.")
        result.append(dict(index=s["index"], type=kind, codec=actual, track_id=track.ref,
                           language=track.lang, role=track.role, default=default))
    return result, width, height


def fingerprint(path):
    if path.is_symlink() or not path.is_file():
        raise AppError("VERIFICATION_FAILED")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stream_identity(stream):
    # A new probe renews the expiry/proof, but not the scoped track binding.
    return {**stream, "track_id": stream["track_id"].rsplit("_", 1)[-1]}


def matches_streams(actual, artifact):
    if not actual or len(actual) != len(artifact["streams"]):
        return False
    for measured, expected in zip(actual, artifact["streams"]):
        if (measured["index"] != expected["index"] or measured.get("codec_name") != expected["codec"] or
                measured.get("codec_type") != expected["type"] or int(measured.get("nb_read_packets") or 0) <= 0 or
                bool(measured.get("disposition", {}).get("default")) != expected["default"]):
            return False
        if expected["type"] == "video":
            if measured.get("disposition", {}).get("attached_pic"):
                return False
        elif artifact["kind"] == "video":
            tag = language_tag(expected["language"])
            if tag != "und" and measured.get("tags", {}).get("language") != tag:
                return False
    return True


def verify_artifacts(item, cache_dir=None):
    try:
        if not item["artifacts"] or item["file_path"] != item["artifacts"][0]["file_path"]:
            return False
        for artifact in item["artifacts"]:
            path = Path(artifact["file_path"])
            if path.stat().st_size != artifact["size_bytes"] or not artifact["size_bytes"]:
                return False
            if path.resolve() != path or path.is_symlink() or not path.is_file():
                return False
            if not artifact["streams"]:
                return False
            if cache_dir:
                # Export journals contain content hashes outside the public response.
                for journal in Path(cache_dir).glob("*.json"):
                    try:
                        row = json.loads(journal.read_text("utf8"))
                        saved = row["artifact"]
                        if (saved["file_path"] == str(path) and row["inode"] == path.stat().st_ino and
                                saved["kind"] == artifact["kind"] and saved["size_bytes"] == artifact["size_bytes"] and
                                [stream_identity(s) for s in saved["streams"]] ==
                                [stream_identity(s) for s in artifact["streams"]] and
                                row["sha256"] == fingerprint(path)):
                            break
                    except (AttributeError, KeyError, OSError, TypeError, ValueError):
                        continue
                else:
                    return False
            if not matches_streams(inspect(path, lambda: None), artifact):
                return False
        return True
    except (AttributeError, OSError, KeyError, TypeError, ValueError, AppError):
        return False


def safe(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if re.match(r"^(?:con|nul|prn|aux|conin\$|conout\$|lpt[0-9¹²³]|com[0-9¹²³]) *(?:\.|$)", name, re.I):
        name = "_" + name
    return name or "_"


def destination(info, opts, out, number):
    root = Path(opts["output"])
    if not root.is_absolute() or root.resolve() != root or str(root).startswith("\\\\"):
        raise AppError("POLICY_DENIED", "Use a canonical local output directory.")
    t = out.tracks[0]
    fields = dict(date=info.get("upload_date") or "undated", id=info["id"], title=info.get("title") or info["id"],
                  mode=opts.get("mode", "video"), quality=opts.get("quality", "best"),
                  lang=t.lang or "und", role=t.role or t.kind, track=t.ref.split("_")[-1][:8], ext=out.ext)
    fields = {k: safe(str(v)) for k, v in fields.items()}
    folder = opts.get("folder_template", "{date} - {title}")
    if folder:
        root /= safe(folder.format(**fields)[:96])
    if root.resolve() != root:
        raise AppError("POLICY_DENIED", "Unsafe directory link.")
    if out.kind == "video":
        default = "{id}.{mode}.{quality}.{ext}"
    else:
        default = "{id}.{lang}.{role}.{track}.{ext}"
    base = safe(opts.get("file_template", default).format(**fields)).removesuffix("." + out.ext)
    if len(base) > 136:
        base = f"{base[:98]}.{fields['id']}.{fields['track']}"
    if number and opts.get("file_template") and "{track}" not in opts["file_template"]:
        base += "." + fields["track"]
    return root / f"{base}.{out.ext}"


def export_key(target, scope, out, opts):
    params = {k: opts.get(k) for k in ("mode", "sample_rate_hz", "audio_bitrate_kbps", "channels",
                                        "subtitle_format", "container", "audio_layout", "subtitle_layout")}
    ids = [(t.ref.split("_")[-1], t.fmt.get("format_id"), t.fmt.get("ext")) for t in out.tracks]
    return digest(scope, str(target).casefold(), out.kind, out.ext, ids, params)


def record(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf8", delete=False) as fp:
        json.dump(data, fp)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(fp.name, path)


def repair_source(cache, target, out, opts, scope, check):
    """Return verified maps into a partial mux without re-fetching its intact streams."""
    if out.kind != "video" or not cache.is_dir():
        return {}
    tracks = {t.binding[:16]: t for t in out.tracks}
    for journal in cache.glob("*.json"):
        check()
        try:
            row = json.loads(journal.read_text("utf8"))
            artifact = row["artifact"]
            if artifact["kind"] != "video" or len(artifact["streams"]) >= len(tracks):
                continue
            subset = [tracks[s["track_id"].split("_")[-1]] for s in artifact["streams"]]
            candidate = replace(out, tracks=subset)
            key = export_key(target, scope, candidate, opts)
            if not journal.name.startswith(key + "."):
                continue
            saved = find_export(cache, key, target, candidate, check)
            if saved:
                counters = dict(video=0, audio=0, subtitle=0)
                inputs = {}
                for track in subset:
                    inputs[track.ref] = (Path(saved["artifact"]["file_path"]), counters[track.kind])
                    counters[track.kind] += 1
                return inputs
        except (AttributeError, ValueError, KeyError, TypeError, OSError):
            continue
    return {}


def find_export(cache, key, target, out, check):
    if not cache.is_dir():
        return None
    for journal in cache.glob(f"{key}.*.json"):
        check()
        try:
            row = json.loads(journal.read_text("utf8"))
            path = Path(row["artifact"]["file_path"])
            if (path.parent != target.parent or path.resolve() != path or path.is_symlink() or
                    not path.is_file() or path.suffix != target.suffix or
                    path.stat().st_size != row["artifact"]["size_bytes"] or
                    path.stat().st_ino != row["inode"] or fingerprint(path) != row["sha256"]):
                continue
            streams = inspect(path, check)
            expected = row["artifact"]["streams"]
            if (row["artifact"]["kind"] != out.kind or len(streams) != len(out.tracks) or
                    not matches_streams(streams, row["artifact"])):
                continue
            if any(e["type"] != t.kind or e["role"] != t.role or e["language"] != t.lang or
                   stream_identity(e)["track_id"] != t.binding[:16] for e, t in zip(expected, out.tracks)):
                continue
            if out.kind == "video":
                if not matches_video_size(streams[0], out.tracks[0]):
                    continue
                row["width"], row["height"] = dimensions(streams[0])
            for stream, track in zip(expected, out.tracks):
                stream["track_id"] = track.ref
            return row
        except AppError as exc:
            if exc.code != "VERIFICATION_FAILED":
                raise
        except (AttributeError, OSError, ValueError, KeyError, TypeError):
            continue
    return None


def publish(cache, key, tmp, target, out, measured, policy, guard, check):
    streams, width, height = measured
    size = tmp.stat().st_size
    sha = fingerprint(tmp)
    inode = tmp.stat().st_ino
    for n in range(10000):
        check()
        path = target if not n else target.with_name(f"{target.stem} ({n}){target.suffix}")
        if path.exists() or path.is_symlink():
            if policy == "fail":
                raise AppError("OUTPUT_ERROR", "Output already exists.")
            continue
        row = dict(state="publishing", temp=str(tmp), sha256=sha, inode=inode, width=width, height=height,
                   artifact=dict(kind=out.kind, file_path=str(path), size_bytes=size, streams=streams))
        journal = cache / f"{key}.{tmp.parent.name}.{n}.json"
        # The worker guard revalidates the session, lease and cancellation under
        # both locks. Calling check() here would re-enter the Windows vault lock.
        with guard():
            if path.parent.resolve() != path.parent or tmp.resolve() != tmp or tmp.stat().st_dev != path.parent.stat().st_dev:
                raise AppError("POLICY_DENIED", "Output volume or path changed.")
            record(journal, row)
            try:
                if os.name == "nt":
                    os.rename(tmp, path)
                else:
                    os.link(tmp, path)
                    tmp.unlink()
            except FileExistsError:
                journal.unlink(missing_ok=True)
                if policy == "fail":
                    raise AppError("OUTPUT_ERROR", "Output already exists.") from None
                continue
            if path.resolve() != path or path.stat().st_ino != inode or fingerprint(path) != sha:
                raise AppError("VERIFICATION_FAILED", "Published content changed.")
            row["state"] = "verified"
            row.pop("temp")
            try:
                record(journal, row)
            except OSError:
                # The durable pre-publication journal also identifies the file on restart.
                row["journal_pending"] = True
            return row
    raise AppError("OUTPUT_ERROR", "No available file name.")
