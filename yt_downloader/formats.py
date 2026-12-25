from __future__ import annotations


def _lang_filter(code: str | None) -> str:
    if not code or code == "default":
        return ""
    return f"[language^={code}]"


def _tbr_filter(kbps: int | None) -> str:
    if kbps is None:
        return ""
    try:
        value = int(kbps)
    except (TypeError, ValueError, OverflowError):
        return ""
    if value <= 0:
        return ""
    return f"[tbr<={value}]"


def choose_merge_output_format(default_fmt: str, max_height: int | None) -> str:
    if max_height and max_height > 1080:
        return "mkv"
    return default_fmt


def build_video_format(
    *,
    max_height: int | None,
    max_video_bitrate_kbps: int | None,
    audio_lang_code: str | None,
) -> str:
    h = f"[height<={max_height}]" if max_height else ""
    br = _tbr_filter(max_video_bitrate_kbps)
    lang = _lang_filter(audio_lang_code)

    candidates = []
    for language in ([lang, ""] if lang else [""]):
        # With bv*, a muxed video's original audio can silently win over +ba.
        video = "bv" if language else "bv*"
        if max_height is None or max_height <= 1080:
            candidates.append(f"{video}{h}[vcodec^=avc1]{br}+ba[acodec^=mp4a]{language}")
        candidates.append(f"{video}{h}{br}+ba{language}")
        candidates.append(f"b{h}{br}{language}")
    return "/".join(candidates)


def build_audio_only_format(*, audio_preset_key: str, audio_lang_code: str | None) -> str:
    lang = _lang_filter(audio_lang_code)
    candidates = []
    for language in ([lang, ""] if lang else [""]):
        if "m4a" in audio_preset_key.lower():
            candidates.append(f"bestaudio[ext=m4a]{language}")
        candidates.extend([f"bestaudio{language}", f"b{language}"])
    return "/".join(candidates)

