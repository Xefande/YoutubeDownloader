"""Versioned wire contract shared by desktop, shell, workers and MCP."""
from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from jsonschema import Draft202012Validator, FormatChecker

API = Path(__file__).with_name("api_v1")
AGE_CHECK_URL = "https://myaccount.google.com/age-verification"
PRIVATE_VIDEO_MESSAGE = "This video is private."
CONTENT_CONFIRMATION_MESSAGE = "YouTube requires confirmation for this video."


ACTIVE = ("queued", "running", "cancel_requested")
STATES = ("completed", "reused", "planned", "skipped", "failed", "partial", "cancelled")
DOWNLOADS = ("download", "download_batch")
PROTOCOLS = ["2026-07-28", "2025-11-25"]


@lru_cache(maxsize=16)
def resource(name: str) -> dict:
    if Path(name).name != name or not name.endswith(".json"):
        raise ValueError("Invalid resource")
    return json.loads((API / name).read_bytes())


TOOLS = {t["name"][4:]: t for t in resource("tools.json")["tools"]}
COMMANDS = {t["tool"][4:]: t for t in resource("commands.json")["examples"]}
ERRORS = {e["code"]: e for e in resource("commands.json")["exit_codes"]}
FORMATS = FormatChecker()


def needs_age_check(error):
    return bool(error and error.get("code") == "AUTH_REQUIRED" and AGE_CHECK_URL in error.get("action", ""))


def private_denial(error):
    return bool(error and error.get("code") == "AUTH_REQUIRED" and error.get("message") == PRIVATE_VIDEO_MESSAGE)


class AppError(Exception):
    """Only public, sanitized text belongs here. Never use raw exception strings."""

    def __init__(self, code: str, message: str = "", action: str = "", retryable: bool = False):
        self.code = code if code in ERRORS else "INTERNAL"
        self.exit_code = ERRORS[self.code]["exit_code"]
        self.message = message or ERRORS[self.code]["meaning"]
        self.action = action or {
            "AUTH_REQUIRED": "Use a public source or a locally approved profile.",
            "INVALID_REQUEST": "Check the command help and parameter combinations.",
            "CONFLICT": "Refresh the state and retry with a new revision.",
            "TOOLS_BUSY": "Retry when the current operation finishes.",
        }.get(self.code, "Check the request and local diagnostics.")
        self.retryable = retryable
        super().__init__(self.message)

    def as_dict(self):
        return dict(code=self.code, message=self.message, action=self.action, retryable=self.retryable)


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def loads(value):
    def pairs(items):
        data = dict(items)
        if len(data) != len(items):
            raise ValueError("Duplicate JSON field")
        return data

    def reject(_):
        raise ValueError("Not a JSON number")

    try:
        result = json.loads(value, object_pairs_hook=pairs, parse_constant=reject)
        dumps(result).encode("utf-8")
        return result
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise AppError("INVALID_REQUEST", "Invalid UTF-8 JSON or duplicate field.") from exc


def validate_schema(schema: dict, payload) -> None:
    problem = next(Draft202012Validator(schema, format_checker=FORMATS).iter_errors(payload), None)
    if problem:
        # Even invalid field names/values can contain credentials.
        path = [str(k) for k in problem.absolute_path if isinstance(k, int) or
                isinstance(k, str) and k in schema.get("properties", {})]
        where = ".".join(path) or "request"
        raise AppError("INVALID_REQUEST", f"Check {where} ({problem.validator}).")


def source(url: str, playlist=False) -> tuple[str, str]:
    """Reduce untrusted sharing URLs to a supported video or playlist identity."""
    try:
        u = urlsplit(url)
        query = parse_qs(u.query, keep_blank_values=True, max_num_fields=100)
        if u.scheme != "https" or u.netloc not in {
                "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
            raise ValueError
        if playlist:
            ids = query.get("list", [])
            if (u.netloc == "youtu.be" or u.path not in ("/playlist", "/watch")
                    or len(ids) != 1 or not re.fullmatch(r"[a-zA-Z0-9_-]{2,128}", ids[0])):
                raise ValueError
            return ids[0], "https://www.youtube.com/playlist?list=" + ids[0]
        if u.netloc == "youtu.be":
            value = u.path[1:]
        elif u.path == "/watch" and len(query.get("v", [])) == 1:
            value = query["v"][0]
        elif u.path.startswith(("/shorts/", "/live/")):
            value = u.path.split("/", 2)[2]
        else:
            raise ValueError
        if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", value):
            raise ValueError
        return value, "https://www.youtube.com/watch?v=" + value
    except (ValueError, IndexError) as exc:
        raise AppError("INVALID_REQUEST", "Expected a supported YouTube video or bounded playlist.") from exc


def request_values(value):
    """Canonicalize validated arguments only, leaving RPC IDs and persisted data alone."""
    if isinstance(value, dict):
        return {key: request_values(v) for key, v in value.items()}
    if isinstance(value, list):
        return [request_values(v) for v in value]
    # JSON Schema considers 1.0 and 1e0 integers. Python slices require int,
    # and equivalent requests must have the same digest.
    return int(value) if isinstance(value, float) and value.is_integer() else value


def validate_request(op: str, args: dict) -> None:
    if op not in TOOLS:
        raise AppError("INVALID_REQUEST", "Unknown operation.")
    validate_schema(TOOLS[op]["inputSchema"], args)
    if "url" in args:
        source(args["url"], args.get("scope") == "playlist")
    for url in args.get("urls", []):
        source(url)
    for key in ("audio_languages", "subtitles"):
        values = [x.casefold() for x in args.get(key, [])]
        if len(set(values)) != len(values):
            raise AppError("INVALID_REQUEST", "Duplicate language.")
    for key in ("folder_template", "file_template"):
        if ".." in args.get(key, ""):
            raise AppError("INVALID_REQUEST", "Unsafe naming template.")


def result(op, data=None, error=None):
    if op not in TOOLS:
        op = "dispatch"
    if op in DOWNLOADS or op == "update_tools":
        return snapshot("tools_update" if op == "update_tools" else "download",
                        None, "failed", error=error or AppError("INTERNAL"))
    return dict(schema_version="1.0", operation=op, status="failed" if error else "completed",
                exit_code=error.exit_code if error else 0,
                error=error.as_dict() if error else None, data=data)


def snapshot(operation, job_id, status, *, error=None, items=None, total=0, dry_run=False,
             access_mode=None, follow=None, warnings=None, progress=None):
    pending = status in ACTIVE
    answer = dict(schema_version="1.0", operation=operation, job_id=job_id, status=status,
                  exit_code=None if pending else (error.exit_code if error else 0),
                  error=error.as_dict() if error else None, warnings=warnings or [],
                  next=dict(tool="ytd_job_status", arguments=dict(job_id=job_id, wait_seconds=5,
                                                                  **(follow or {}))) if pending else None)
    if operation == "tools_update":
        answer["components"] = items or []
    else:
        counts = Counter(i["status"] for i in items or [])
        answer.update(items=items or [], dry_run=dry_run,
                      summary=dict(total=total, **{k: counts[k] for k in STATES}))
        if access_mode:
            answer["access_mode"] = access_mode
        if progress and pending and status != "queued":
            answer["progress"] = progress
    return answer


def failed_item(idx, url, args, error):
    return dict(index=idx, input_index=idx, video_id=source(url)[0] if url else None,
                status="cancelled" if error.code == "CANCELLED" else "failed",
                mode=args.get("mode", "video"), requested_quality=args.get("quality"),
                selected_quality=None, tried_qualities=[], fallback_reason=None,
                file_path=None, size_bytes=None, width=None, height=None, resolution=None,
                has_video=None, has_audio=None, audio_language=None, subtitles=[],
                warnings=[], error=error.as_dict(), artifacts=[])


def aggregate(items, cancelled=False):
    if cancelled:
        return "cancelled", AppError("CANCELLED")
    states = {i["status"] for i in items}
    if not states - {"skipped"}:
        return "no_match", AppError("NO_MATCH")
    if "partial" in states or (states & {"completed", "reused", "planned"} and "failed" in states):
        return "partial", AppError("PARTIAL")
    if "failed" in states:
        failures = [i["error"] for i in items if i["status"] == "failed"]
        if len({f["code"] for f in failures}) > 1:
            return "failed", AppError("MULTIPLE_FAILURES")
        return "failed", AppError(**failures[0])
    return "completed", None
