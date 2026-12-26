
'''Deterministic track catalogue and export planning. No media I/O.'''
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from .contracts import AppError

LADDER = ("2160p", "1440p", "1080p", "720p", "480p", "360p")
TEXT = ("vtt", "srt", "ass", "ssa")
AUDIO = {"mp4": {"aac", "alac", "mp3"}, "webm": {"opus", "vorbis"},
         "mkv": {"aac", "opus", "vorbis", "flac", "mp3", "ac3", "eac3", "alac", "dts", "pcm_s16le"}}
VIDEO = {"mp4": {"h264", "hevc", "av1"}, "webm": {"vp9", "av1"},
         "mkv": {"h264", "hevc", "av1", "vp9", "vp8", "mpeg4", "mpeg2video"}}
ORIGINAL = {"aac": "m4a", "alac": "m4a", "opus": "opus", "vorbis": "ogg", "mp3": "mp3",
            "flac": "flac", "pcm_s16le": "wav", "ac3": "ac3", "eac3": "eac3", "dts": "mka"}


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def language(value):
    value = str(value or "").replace("_", "-")
    if len(value) > 40 or not re.fullmatch(r"[a-zA-Z]{2,8}(-[a-zA-Z0-9]{1,8})*", value):
        return "und"
    parts = value.split("-")
    if parts[0].lower() in ("cz", "all", "original", "default"):
        return "und"
    return "-".join([parts[0].lower()] + [
        p.upper() if len(p) == 2 else p.title() if len(p) == 4 else p.lower() for p in parts[1:]])


def codec(value):
    name = str(value or "none").lower().split(".")[0]
    return {"avc1": "h264", "avc3": "h264", "av01": "av1", "vp09": "vp9", "hev1": "hevc",
            "hvc1": "hevc", "mp4a": "aac", "ac-3": "ac3", "ec-3": "eac3"}.get(name, name)


def role_of(fmt):
    role = fmt.get("audio_role") or fmt.get("role")
    if role in ("original", "dubbed", "auto_dub", "descriptive", "commentary"):
        return role
    note = str(fmt.get("format_note", "")).lower()
    if fmt.get("language_preference") == 10:
        return "original"
    for word, kind in (("commentary", "commentary"), ("descriptive", "descriptive"),
                       ("audio description", "descriptive"), ("auto-dub", "auto_dub"),
                       ("original", "original"), ("dubbed", "dubbed")):
        if word in note:
            return kind
    return "unknown"


@dataclass
class Track:
    kind: str
    lang: str | None
    role: str | None
    variants: list[dict]
    ref: str = ""
    default: bool = False
    stream: int = 0
    binding: str = field(default="", repr=False)

    def reference(self, expiry):
        proof = digest(self.binding, expiry)[:26]
        return f"{self.kind[0]}_{expiry}_{proof}_{self.binding[:16]}"

    @property
    def fmt(self):
        return self.variants[0]

    def public(self):
        data = dict(track_id=self.ref, type=self.kind, language=self.lang, role=self.role)
        if self.kind == "video":
            f = self.fmt
            data.update(width=f.get("width"), height=f.get("height"), fps=f.get("fps"),
                        codec=codec(f.get("vcodec")), quality=quality(f),
                        combined=f.get("acodec") not in (None, "none"),
                        dynamic_range=f.get("dynamic_range"), vbr=f.get("vbr"))
        elif self.kind == "audio":
            data.update(default=self.default, channels=self.fmt.get("audio_channels"),
                        codecs=sorted({codec(f.get("acodec")) for f in self.variants}))
            # Only label a whole track when every encoding has the DRC marker.
            if all("drc" in str(f.get("format_note")).lower() for f in self.variants):
                data["dynamic_range_compression"] = True
        else:
            data["formats"] = [f["ext"] for f in self.variants]
        return data


def quality(f):
    level = f"{min(f.get('width') or 0, f.get('height') or 0)}p"
    if level in LADDER:
        return level
    label = re.match(r"^(2160|1440|1080|720|480|360)p(?:\d+)?\b", str(f.get("format_note")))
    return label[1] + "p" if label else None


def catalog(info, scope, stamp=None):
    stamp = stamp or int(time.time()) + 900
    binding = [scope, info.get("extractor_key"), info["id"]]
    groups = {}
    for fmt in info.get("formats") or [info]:
        if fmt.get("has_drm") or fmt.get("availability") == "unavailable":
            continue
        # yt-dlp flags YouTube streams shorter than half the advertised duration.
        # They can still be valid containers and pass a packet-count check.
        if (info.get("extractor_key") == "Youtube" and fmt.get("preference") == -10 and
                "DAMAGED" in str(fmt.get("format_note")).split(", ")):
            continue
        if fmt.get("vcodec") not in (None, "none", "images") and fmt.get("width") and fmt.get("height") and not fmt.get("attached_pic"):
            groups["v", fmt["format_id"]] = Track("video", None, None, [fmt])
        if fmt.get("acodec") in ("none", None):
            continue
        for n, audio in enumerate(fmt.get("audio_streams") or [fmt]):
            lang = language(str(audio.get("language") or "").removesuffix("-desc"))
            role = role_of(audio)
            if str(audio.get("language")).endswith("-desc"):
                role = "descriptive"
            identity = audio.get("audio_track_id")
            # yt-dlp exposes language preference (10 original, 5 default)
            # across YouTube encodings, but often omits the logical audioTrack.id.
            if (not identity and info.get("extractor_key") == "Youtube" and lang != "und"
                    and audio.get("language_preference") in (10, 5)
                    and role not in ("commentary", "descriptive")):
                identity = ("youtube", audio["language_preference"])
            elif (not identity and info.get("extractor_key") == "Youtube" and lang != "und"
                  and audio.get("language_preference") == -1 and role == "unknown"
                  and not fmt.get("audio_streams") and not audio.get("audio_role")):
                # The single-language YouTube ladder can omit a logical track ID entirely.
                # Retain channel layout and dynamic-range variants as separate user choices.
                identity = ("youtube", -1, audio.get("audio_channels"), "drc" in str(audio.get("format_note")).lower())
            identity = identity or audio.get("format_id") or fmt["format_id"]
            key = "a", lang, role, identity, n
            default = bool(audio.get("audio_is_default") or audio.get("is_default") or
                           audio.get("language_preference") == 5 or
                           "default" in str(audio.get("format_note")).lower())
            track = groups.setdefault(key, Track("audio", lang, role, [], default=default, stream=n))
            track.default |= default
            track.variants.append(fmt)
            track.variants.sort(key=lambda f: (f.get("vcodec") != "none", -(f.get("abr") or 0), f["format_id"]))

    for origin, field_name in (("manual", "subtitles"), ("automatic", "automatic_captions")):
        for name, formats in (info.get(field_name) or {}).items():
            if name in ("live_chat", "live-chat"):
                continue
            native = [f for f in formats if f.get("ext") in TEXT and
                      "tlang" not in parse_qs(urlsplit(f.get("url", "")).query) and not f.get("translated")]
            if native:
                lang = language(name.removesuffix("-orig"))
                key = "s", lang, origin
                groups.setdefault(key, Track("subtitle", lang, origin, native))
    for key, track in groups.items():
        fields = ("width", "height", "fps", "vcodec", "dynamic_range", "rotation", "acodec", "audio_channels")
        signature = sorted((str(f.get("format_id")), str(f.get("ext")), *(str(f.get(k)) for k in fields))
                           for f in track.variants)
        track.binding = digest(binding, key, signature)
        track.ref = track.reference(stamp)
    return list(groups.values())


def exact(pool, references):
    result = []
    for ref in references:
        parts = ref.split("_")
        if len(parts) != 4 or not parts[1].isdigit() or not time.time() < int(parts[1]) <= time.time() + 900:
            raise AppError("CONFLICT", "The track reference expired. Probe again.")
        track = next((t for t in pool if t.reference(int(parts[1])) == ref), None)
        if not track or track in result:
            raise AppError("CONFLICT", "Track unavailable in this access context. Probe again.")
        track.ref = ref
        result.append(track)
    return result


@dataclass
class Output:
    kind: str
    ext: str
    tracks: list[Track]


@dataclass
class Plan:
    outputs: list[Output] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[dict] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)
    requested: str | None = None
    selected: str | None = None
    reason: str | None = None

    def unavailable(self, kind, lang, strict):
        if strict:
            raise AppError("FORMAT_UNAVAILABLE", f"Missing required {kind}: {lang}.")
        self.missing.append(dict(kind=kind, language=lang, track_id=None,
                                 reason="FORMAT_UNAVAILABLE", retryable=False))
        self.warnings.append(f"Missing {kind}: {lang}.")


def regional_matches(available, tag, remaining):
    family = tag.split("-")[0]
    matches = [t for t in available if t.lang.split("-")[0] == family]
    # Leave an exact regional choice for a later item in the ordered request
    # whenever another variant can satisfy this one.
    reserved = {language(name) for name in remaining}
    return [t for t in matches if t.lang not in reserved] or matches


def choose_audio(pool, opts, plan):
    if opts.get("audio_track_ids"):
        return exact(pool, opts["audio_track_ids"])
    role = opts.get("audio_kind", "any")
    allowed = [t for t in pool if role == "any" or t.role == role]
    mux = opts.get("mode", "video") == "video" and opts.get("audio_layout", "mux") == "mux"
    requested = opts.get("container", "auto") if mux else "auto"
    codecs = AUDIO.get(requested, set(ORIGINAL))

    def preference(track):
        # A scoped identifier must not decide whether a normal download works.
        # Prefer compatible encodings within a language and preserve exact selections above.
        variants = [f for f in track.variants if codec(f.get("acodec")) in codecs]
        best = variants[0] if variants else track.fmt
        return (not track.default, track.role != "original", track.role != "dubbed",
                not variants, "drc" in str(best.get("format_note")).lower(),
                best.get("audio_channels", 2) != 2, best.get("vcodec") != "none",
                -(best.get("abr") or 0), best.get("format_id", ""), track.stream)

    ranked = sorted(allowed, key=preference)
    if opts.get("all_audio"):
        return ranked
    if role == "any":
        ranked = [t for t in ranked if t.default or t.role not in ("commentary", "descriptive")]
    multi = bool(opts.get("audio_languages"))
    strict = opts.get("strict_language", False)
    result = []
    languages = opts.get("audio_languages") or [opts.get("audio_lang", "default")]
    for pos, lang in enumerate(languages):
        available = [t for t in ranked if t not in result]
        if lang == "default":
            matches = available
        elif lang == "original":
            matches = [t for t in available if t.role == "original"]
        else:
            tag = language(lang)
            matches = [t for t in available if t.lang == tag]
            if not matches and ("-" not in tag or not (strict or multi)):
                matches = regional_matches(available, tag, languages[pos + 1:])
        if not matches and not (strict or multi):
            matches = available
        if matches:
            actual = matches[0]
            if lang not in ("default", actual.lang) and not (lang == "original" and actual.role == "original"):
                plan.warnings.append(f"Requested {lang}, selected {actual.lang} ({actual.role}).")
            result.append(actual)
        else:
            plan.unavailable("audio", lang if lang not in ("default", "original") else None, strict)
    return result


def choose_subs(pool, opts, plan):
    if opts.get("subtitle_track_ids"):
        return exact(pool, opts["subtitle_track_ids"])
    source = opts.get("subtitle_source", "prefer_manual")
    if source in ("manual", "automatic"):
        pool = [t for t in pool if t.role == source]
    languages = opts.get("subtitles", [])
    if opts.get("all_subtitles"):
        languages = list(dict.fromkeys(t.lang for t in pool))
        if not languages:
            plan.unavailable("subtitle", None, opts.get("strict_subtitles"))
    result = []
    for pos, lang in enumerate(languages):
        tag = language(lang)
        available = [t for t in pool if t not in result]
        matches = [t for t in available if t.lang == tag]
        if not matches and "-" not in tag:
            matches = regional_matches(available, tag, languages[pos + 1:])
        if not matches:
            plan.unavailable("subtitle", tag, opts.get("strict_subtitles"))
            continue
        if source == "prefer_manual" and opts.get("all_subtitles"):
            matches = [t for t in matches if t.role == "manual" or
                       not any(m.lang == t.lang and m.role == "manual" for m in matches)]
        elif source == "prefer_manual":
            matches = matches[:1]
            if matches[0].role == "automatic":
                plan.warnings.append(f"Using automatic subtitles for {tag}.")
        if source == "both" and not opts.get("all_subtitles"):
            # One request binds one regional variant and both available origins of that variant.
            matches = [t for t in matches if t.lang == matches[0].lang]
        result.extend(matches)
    return result


def container_for(video, audio, subs, requested):
    vc = codec(video.fmt["vcodec"])
    containers = ["mkv"] if subs or len(audio) > 1 else ["mp4", "webm", "mkv"]
    for ext in (containers if requested == "auto" else [requested]):
        if vc not in VIDEO[ext] or (ext == "webm" and subs):
            continue
        choices = [next((f for f in t.variants if codec(f["acodec"]) in AUDIO[ext]), None) for t in audio]
        if all(choices):
            return ext, choices
    return None


def choose_video(pool, opts, plan, audio, subs):
    if opts.get("video_track_id"):
        pool = exact(pool, [opts["video_track_id"]])
        levels = [None]
    else:
        plan.requested = opts.get("quality", "best")
        fallback = opts.get("fallback", "auto")
        if plan.requested == "best":
            levels = ["best"]
        else:
            levels = LADDER[LADDER.index(plan.requested):]
            if fallback == "exact":
                levels = levels[:1]
    for level in levels:
        if level:
            plan.tried.append(level)
        choices = []
        for track in pool:
            f = track.fmt
            if level not in (None, "best", quality(f)):
                continue
            dr = (f.get("dynamic_range") or "").lower()
            allowed = opts.get("dynamic_range", "auto")
            if (opts.get("video_codec", "auto") not in ("auto", codec(f["vcodec"])) or
                    (allowed == "hdr" and not dr.startswith(("hdr", "hlg", "dv"))) or
                    (allowed == "sdr" and dr != "sdr") or
                    ("max_fps" in opts and (not f.get("fps") or f["fps"] > opts["max_fps"])) or
                    ("bitrate_kbps" in opts and (not f.get("vbr") or f["vbr"] > opts["bitrate_kbps"]))):
                plan.reason = "CONSTRAINT_FILTERED"
                continue
            compatible = container_for(track, audio, subs, opts.get("container", "auto"))
            if not compatible:
                plan.reason = "CONSTRAINT_FILTERED"
                continue
            area = f["width"] * f["height"] if level == "best" else 0
            rank = (-area, f.get("protocol") == "m3u8_native", f.get("acodec") != "none", -(f.get("fps") or 0),
                    -(f.get("vbr") or 0), f["format_id"])
            choices.append((rank, track, compatible))
        if choices:
            _, video, (ext, variants) = min(choices, key=lambda c: c[0])
            for track, variant in zip(audio, variants):
                track.variants.remove(variant)
                track.variants.insert(0, variant)
            plan.selected = quality(video.fmt)
            plan.reason = (plan.reason or "QUALITY_UNAVAILABLE") if len(plan.tried) > 1 else None
            if subs and ext == "mp4":
                plan.warnings.append("Embedded text converted to mov_text.")
            return Output("video", ext, [video, *audio, *subs])
    if opts.get("fallback") == "exact" and plan.requested:
        raise AppError("FORMAT_UNAVAILABLE", f"No compatible {plan.requested} video.",
                       "Allow lower quality or select Best available.")
    raise AppError("FORMAT_UNAVAILABLE", "No compatible video matched these settings.",
                   "Try Best available quality and automatic codec and container selection.")


def _reuse_combined_audio(plan, tracks, opts):
    """Avoid downloading a second complete video for the same implicit sound track."""
    if opts.get("all_audio") or opts.get("audio_track_ids") or opts.get("audio_languages"):
        return
    output = plan.outputs[-1]
    video = output.tracks[0].fmt
    if video.get("acodec") in (None, "none") or video.get("audio_streams"):
        return
    if len(output.tracks) < 2 or output.tracks[1].kind != "audio":
        return
    audio = output.tracks[1]
    chosen = audio.fmt
    if (chosen is video or chosen.get("vcodec") in (None, "none") or chosen.get("audio_streams")
            or codec(video.get("acodec")) not in AUDIO[output.ext]
            or codec(chosen.get("acodec")) != codec(video.get("acodec"))
            or any(chosen.get(k) != video.get(k) for k in (
                "audio_track_id", "audio_channels", "language_preference", "asr"))
            or ("drc" in str(chosen.get("format_note")).lower()) != ("drc" in str(video.get("format_note")).lower())
            or (chosen.get("abr") or 0) > (video.get("abr") or 0)):
        return
    for candidate in tracks:
        if (candidate.kind == "audio" and candidate.fmt is video
                and (candidate.lang, candidate.role, candidate.default) == (audio.lang, audio.role, audio.default)):
            output.tracks[1] = candidate
            return


def make_plan(tracks, opts):
    mode = opts.get("mode", "video")
    plan = Plan()
    audio = []
    if mode not in ("video_only", "subtitles"):
        audio = choose_audio([t for t in tracks if t.kind == "audio"], opts, plan)
        if not audio:
            if not any(t.kind == "audio" for t in tracks):
                raise AppError("FORMAT_UNAVAILABLE", "No audio track is available.",
                               "Check video access or select Video only for a silent video.")
            raise AppError("FORMAT_UNAVAILABLE", "No audio matches the selected settings.",
                           "Scan tracks and choose an available audio language or the default track.")
    subs = choose_subs([t for t in tracks if t.kind == "subtitle"], opts, plan)
    if mode == "subtitles" and not subs:
        raise AppError("FORMAT_UNAVAILABLE", "No requested subtitles.")
    if len(audio) > 16 or len(subs) > 32:
        raise AppError("INVALID_REQUEST", "Select at most 16 audio and 32 subtitle tracks.")
    layout = opts.get("subtitle_layout", "files")
    if mode in ("video", "video_only"):
        mux = opts.get("audio_layout", "mux") == "mux"
        plan.outputs.append(choose_video([t for t in tracks if t.kind == "video"], opts, plan,
                                         audio if mux else [], subs if layout != "files" else []))
        if mux:
            _reuse_combined_audio(plan, tracks, opts)
            audio = []
    for track in audio:
        ext = ORIGINAL.get(codec(track.fmt["acodec"])) if mode in ("video", "audio_original") else mode
        if not ext:
            raise AppError("FORMAT_UNAVAILABLE", "Unsupported original audio.")
        plan.outputs.append(Output("audio", ext, [track]))
    if layout != "embed":
        for track in subs:
            ext = opts.get("subtitle_format", "original")
            if ext == "srt":
                plan.warnings.append("SRT may lose styling and position.")
            plan.outputs.append(Output("subtitle", track.fmt["ext"] if ext == "original" else ext, [track]))
    return plan
