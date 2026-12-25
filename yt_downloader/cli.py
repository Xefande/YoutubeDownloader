"""Shell adapter. All side effects are delegated to Application."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .contracts import AppError, COMMANDS, TOOLS, dumps, loads, result, validate_request

VERBS = {
    "download": "download", "probe": "probe", "doctor": "doctor", "capabilities": "capabilities",
    "jobs status": "job_status", "jobs list": "jobs", "jobs cancel": "cancel",
    "jobs retry": "retry", "jobs log": "job_log", "history list": "history", "verify": "verify",
    "reveal": "reveal", "tools status": "tools_status", "tools check": "tools_status",
    "tools update": "update_tools", "settings show": "settings", "settings set": "save_settings",
    "profiles list": "profiles", "profiles show": "profile", "profiles save": "save_profile",
    "profiles create": "create_profile", "profiles delete": "delete_profile",
    "languages list": "languages", "languages add": "add_language", "languages remove": "remove_language",
    **{"account " + k: "account_" + k for k in ("status", "connect", "cancel", "disconnect", "renew")},
}
POSITIONAL = {**{k: "name" for k in ("profile", "save_profile", "create_profile", "delete_profile")},
              **{k: "job_id" for k in ("job_status", "cancel", "retry", "job_log")},
              "add_language": "language", "remove_language": "language"}
ALIASES = dict(audio_langs="audio_languages", video_track="video_track_id", audio_tracks="audio_track_ids",
               sub_tracks="subtitle_track_ids", sub_source="subtitle_source", sub_format="subtitle_format",
               sub_layout="subtitle_layout", strict_subs="strict_subtitles", all_subs="all_subtitles",
               subs="subtitles", job="job_id")
FLAGS = {"all_audio", "all_subtitles", "dry_run", "strict_language", "strict_subtitles",
         "clear_settings", "guest", "require_account", "open_folder_after", "forget_remembered", "check"}
NUMBERS = {"wait_seconds", "index", "limit", "playlist_limit", "audio_bitrate_kbps", "sample_rate_hz",
           "channels", "max_fps", "bitrate_kbps", "retries", "fragment_retries", "concurrent_fragments"}
ARRAYS = {"audio_languages", "audio_track_ids", "subtitle_track_ids", "subtitles", "reset", "indices"}
MAX_INPUT = 1024 * 1024


def read_input(name):
    try:
        if name == "-":
            raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        else:
            path = Path(name)
            if not path.is_file():
                raise AppError("INVALID_REQUEST", "Input must be a regular file.")
            with path.open("rb") as stream:
                raw = stream.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise AppError("INVALID_REQUEST", "Input exceeds 1 MiB.")
        return raw.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise AppError("INVALID_REQUEST", "Cannot read UTF-8 input.") from exc


def verb_for(tokens):
    if not tokens:
        raise AppError("INVALID_REQUEST")
    verb = tokens.pop(0)
    if verb not in VERBS and tokens:
        verb += " " + tokens.pop(0)
    if verb not in VERBS:
        raise AppError("INVALID_REQUEST", "Unknown command. Run YTDownloader.exe --help.")
    return verb


def parse(argv):
    a = [v for v in argv if v != "--json"]
    if len(argv) - len(a) > 1:
        raise AppError("INVALID_REQUEST")
    verb = verb_for(a)
    op = VERBS[verb]
    fields = {}

    def take():
        if not a or a[0].startswith("--"):
            raise AppError("INVALID_REQUEST", "Missing parameter value.")
        return a.pop(0)

    if a[:1] == ["--request"]:
        if len(a) != 2:
            raise AppError("INVALID_REQUEST", "--request cannot be combined with other options.")
        args = loads(read_input(a[1]))
        if op == "download" and isinstance(args, dict) and "urls" in args:
            op = "download_batch"
        validate_request(op, args)
        return op, args
    if op in POSITIONAL and a and not a[0].startswith("--"):
        fields[POSITIONAL[op]] = take()
    if verb == "tools check":
        fields["check"] = True
    urls = []
    while a:
        flag = a.pop(0)
        if not flag.startswith("--") or "_" in flag:
            raise AppError("INVALID_REQUEST", "Expected a long option.")
        k = flag[2:].replace("-", "_")
        neg = k.startswith("no_")
        k = k.removeprefix("no_")
        k = ALIASES.get(k, k)
        if neg and k not in ("strict_language", "strict_subtitles", "open_folder_after", "subtitles"):
            raise AppError("INVALID_REQUEST")
        if k == "url" and op == "download":
            urls.append(take())
            continue
        if k == "input" and op == "download":
            if urls or fields.get("urls") is not None:
                raise AppError("INVALID_REQUEST")
            k = "urls"
            value = [r.strip() for r in read_input(take()).splitlines()
                     if r.strip() and not r.lstrip().startswith("#")]
        elif k in ("video_only", "subs_only", "audio_only"):
            value = {"video_only": "video_only", "subs_only": "subtitles"}.get(k)
            if k == "audio_only":
                value = take()
                if value in ("video", "subtitles", "video_only"):
                    raise AppError("INVALID_REQUEST")
                if value == "original":
                    value = "audio_original"
            k = "mode"
        elif k == "subtitles" and neg:
            value = []
        elif k in FLAGS:
            value = not neg
        else:
            value = take()
            try:
                if k in NUMBERS:
                    value = int(value)
                if k in ARRAYS:
                    value = [v.strip() for v in value.split(",")]
                    if k == "indices":
                        value = list(map(int, value))
            except ValueError as exc:
                raise AppError("INVALID_REQUEST", "Expected a whole number.") from exc
        if k in fields:
            raise AppError("INVALID_REQUEST", "Duplicate parameter.")
        fields[k] = value
    if urls:
        if "urls" in fields:
            raise AppError("INVALID_REQUEST")
        if len(urls) == 1:
            fields["url"] = urls[0]
        else:
            fields["urls"] = urls
    if op == "download" and "urls" in fields:
        op = "download_batch"
    if op in ("save_profile", "save_settings"):
        outer = {k: fields.pop(k) for k in ("name", "revision", "display_name") if k in fields}
        if op == "save_profile":
            clear = fields.pop("clear_settings", False)
            if clear == bool(fields):
                raise AppError("INVALID_REQUEST", "Specify media settings or only --clear-settings.")
        outer["settings" if op == "save_profile" else "changes"] = fields
        fields = outer
    validate_request(op, fields)
    return op, fields


def to_argv(operation: str, args: dict) -> list[str]:
    op = operation.removeprefix("ytd_")
    validate_request(op, args)
    verb = "download" if op == "download_batch" else next(k for k, v in VERBS.items() if v == op)
    values = args.copy()
    result_args = ["YTDownloader.exe", *verb.split()]
    if op in POSITIONAL:
        result_args.append(values.pop(POSITIONAL[op]))
    for key in ("changes", "settings"):
        if key in values:
            nested = values.pop(key)
            values.update(nested or {"clear_settings": True})
    for key, value in values.items():
        if key == "urls":
            for url in value:
                result_args.extend(["--url", url])
            continue
        if key == "mode" and value in ("video_only", "subtitles"):
            result_args.append("--video-only" if value == "video_only" else "--subs-only")
            continue
        if key == "subtitles" and not value:
            result_args.append("--no-subs")
            continue
        name = next((k for k, v in ALIASES.items() if v == key), key).replace("_", "-")
        if isinstance(value, bool):
            if value or key in ("strict_language", "strict_subtitles", "open_folder_after"):
                result_args.append(("--" if value else "--no-") + name)
        else:
            result_args.extend(["--" + name, ",".join(map(str, value)) if isinstance(value, list) else str(value)])
    return [*result_args, "--json"]


def help_text(argv):
    terms = [v for v in argv if not v.startswith("-")]
    if terms[:1] == ["mcp"]:
        return ("YTDownloader.exe mcp --stdio [--toolset basic|standard|extended] [--allow-output DIR]\n"
                "Optional: --allow-tool-updates --allow-settings-write --allow-desktop\n"
                " --allow-account-profile NAME --allow-account-management --allow-account-disconnect")
    text = [f"YouTube Downloader {__version__}  |  YTDownloader.exe COMMAND [OPTIONS] [--json]",
            "Default: guest, local profile default. --profile NAME uses locally approved settings.",
            "One request only: --guest OR --require-account. Never supply credentials.",
            "download --url URL [--url URL] | --input FILE | --request FILE  (- reads stdin)",
            "Use --video-only, --audio-only mp3 or --subs-only. Use --wait-seconds 0 to queue.",
            "mcp --stdio   |   account approve --profile NAME --request-id ID (local window only)"]
    for op, cmd in COMMANDS.items():
        args = cmd["cli_argv"]
        if terms and terms != args[1:1 + len(terms)] and not (terms == ["tools", "status"] and op == "tools_status"):
            continue
        text.append("\n" + subprocess.list2cmdline(args))
        if terms:
            text.append(TOOLS[op]["description"])
            props = TOOLS[op]["inputSchema"]["properties"].copy()
            for field in ("settings", "changes"):
                if field in props:
                    props.update(props.pop(field).get("properties", {}))
            for k, spec in props.items():
                values = " | ".join(map(str, spec.get("enum", [])))
                text.append(f"  --{k.replace('_', '-')}  {values or spec.get('description', '')}")
    return "\n".join(text)


def display(response):
    out = [response["status"] + (f"  {response['job_id']}" if response.get("job_id") else "")]
    for item in response.get("items", []):
        out.append("  ".join(str(x) for x in (item["status"], item.get("resolution"),
                                              item.get("file_path"), (item.get("error") or {}).get("code")) if x))
    if response.get("error"):
        out.extend([response["error"]["code"], response["error"]["message"], response["error"]["action"]])
    for key in ("data", "components", "next"):
        if response.get(key) is not None:
            out.append(dumps(response[key]))
    return "\n".join(out)


def run(argv):
    for file in (sys.stderr, sys.stdout, sys.stdin):
        if hasattr(file, "reconfigure"):
            file.reconfigure(encoding="utf-8", errors="strict")
    op = "dispatch"
    try:
        if argv[0] == "mcp" and "--help" not in argv:
            from .mcp_server import serve
            return serve(argv[1:])
        if argv[0] == "--job-worker":
            from .jobs import worker_entry
            return worker_entry(argv[1:])
        if "--help" in argv or "-h" in argv:
            if "--json" in argv:
                raise AppError("INVALID_REQUEST", "Run help without --json.")
            print(help_text(argv))
            return 0
        if argv[0] == "--version":
            if argv[1:] not in ([], ["--json"]):
                raise AppError("INVALID_REQUEST")
            print(dumps(dict(version=__version__, api_version="1.0")) if "--json" in argv else __version__)
            return 0
        if argv[:2] == ["account", "approve"]:
            if (len(argv) != 6 or argv[2] != "--profile" or argv[4] != "--request-id"
                    or not sys.stdin or not sys.stdin.isatty()):
                raise AppError("POLICY_DENIED", "Use the local account approval window.")
            validate_request("account_status", dict(profile=argv[3], request_id=argv[5]))
            from .account_ui import open_approval
            return open_approval(argv[3], argv[5])
        op = VERBS[verb_for([v for v in argv if v != "--json"])]
        op, args = parse(argv)
        from .application import Application
        response = Application({"channel": "cli"}).execute(op, args)
    except AppError as exc:
        response = result(op, error=exc)
    except KeyboardInterrupt:
        response = result(op, error=AppError("CANCELLED"))
    except Exception:
        response = result(op, error=AppError("INTERNAL"))
    if argv[:1] != ["mcp"]:
        print(dumps(response) if "--json" in argv else display(response), flush=True)
    return response["exit_code"] or 0
