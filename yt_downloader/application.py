"""Shared use cases. Context is supplied by the host, never by an RPC argument."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

from . import __version__, app_paths
from .account_service import AccountService
from .contracts import (AppError, COMMANDS, DOWNLOADS, ERRORS, PROTOCOLS, TOOLS, result,
                        request_values, validate_request)
from .job_store import JobStore, fingerprint
from .profile_store import ProfileStore
from .tool_access import ToolsBusy

PROFILE_COMMANDS = {"profiles", "profile", "create_profile", "delete_profile", "save_profile",
                    "settings", "save_settings", "languages", "add_language", "remove_language"}


def default_home():
    if os.environ.get("YTDOWNLOADER_HOME"):
        return Path(os.environ["YTDOWNLOADER_HOME"]).resolve()
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local/share")) / "YTDownloader"
    if root.resolve() == app_paths.APP_DIR.resolve():
        return root
    return root / "instances" / fingerprint(str(app_paths.APP_DIR.resolve()).casefold())[:20]


def permitted(ctx):
    if ctx["channel"] != "mcp":
        return set(COMMANDS)
    level = ctx.get("toolset", "basic")
    groups = {"basic"}
    if level in ("standard", "extended"):
        groups.add("standard")
        if ctx.get("tool_updates"):
            groups.add("maintenance")
        if ctx.get("account_profiles"):
            groups.add("account")
    if level == "extended":
        groups.add("extended")
        for group in ("settings-write", "desktop", "account-management", "account-disconnect"):
            if ctx.get(group.replace("-", "_")) and (not group.startswith("account") or "account" in groups):
                groups.add(group)
    return {key for key, spec in COMMANDS.items() if spec["access"] in groups}


def safe_output(path, context, home):
    value = Path(path)
    if (not value.is_absolute() or ".." in value.parts or str(value).startswith("\\\\")
            or any(":" in p or p.endswith((" ", ".")) for p in value.parts[1:])):
        raise AppError("POLICY_DENIED", "Use an absolute local output folder.")
    resolved = value.resolve()
    app = app_paths.APP_DIR.resolve()
    if value != resolved or value.is_reserved() or resolved == app:
        raise AppError("POLICY_DENIED", "Choose a separate output directory.")
    if resolved.is_relative_to(app):
        first = resolved.relative_to(app).parts[0].casefold()
        # A 1.5.0 user may have picked a custom media directory next to the EXE.
        if first != "downloads" and (not (app / ".installation-id").is_file() or
                first.startswith((".", "_")) or first in {"buildcore", "scripts", "yt_downloader",
                "vault", "state", "accounts", "sessions", "tool-plans", "instances", "profiles.json",
                "profiles.json.bak", "profiles.lock", "vod_downloader.config.json", "release-info.json"} or
                first.endswith((".exe", ".dll", ".ps1", ".cmd", ".ico"))):
            raise AppError("POLICY_DENIED", "Choose a separate output directory.")
    if resolved.is_relative_to(home):
        private_dirs = ("state", "accounts", "sessions", "vault", "tool-plans", "instances",
                        "profiles.json", "profiles.json.bak", "profiles.lock")
        if resolved == home or any(resolved.is_relative_to(home / name) for name in private_dirs):
            raise AppError("POLICY_DENIED")
    if context["channel"] == "mcp" and not any(
            resolved.is_relative_to(Path(p).resolve()) for p in context.get("roots", [])):
        raise AppError("POLICY_DENIED", "Output is outside the configured MCP roots.")
    if resolved.is_file():
        raise AppError("OUTPUT_ERROR")
    return str(resolved)


class Application:
    def __init__(self, context=None, *, cancel_wait=None):
        self.cancel_wait = cancel_wait
        self.context = {"channel": "cli", **(context or {})}
        self.home = Path(self.context.pop("home", None) or default_home()).resolve()
        self.context.setdefault("roots", [str(app_paths.APP_DIR / "downloads")])
        self.context["roots"] = [str(p) for p in self.context["roots"]]
        self.context.setdefault("client_id", self.context["channel"])
        self.profiles = ProfileStore(self.home, self.context)
        self.accounts = AccountService(self.home)
        self._store = None

    @property
    def state(self):
        app = app_paths.APP_DIR.resolve()
        marker = app / ".installation-id"
        generation = marker.read_text(encoding="utf-8-sig").strip() if marker.is_file() else "portable"
        return self.home / "state" / fingerprint([str(app).casefold(), generation])[:20]

    @property
    def store(self):
        if self._store is None:
            self._store = JobStore(self.state)
        return self._store

    def execution(self, args):
        options, instance = self.profiles.resolve(args)
        access = self.accounts.access(args, instance, self.context)
        profile = args.get("profile", "default")
        follow = {}
        if profile != "default":
            follow["profile"] = profile
            if access["access_mode"] == "guest":
                follow["guest"] = True
            else:
                follow.update(require_account=True, account_revision=access["account_revision"])
        scope = fingerprint([instance, profile, access["access_mode"], access["account_revision"]])
        return dict(options=options, instance=instance, access=access, follow=follow, scope=scope)

    def output(self, args, options):
        default = app_paths.APP_DIR / "downloads"
        path = args.get("output") or options.get("output") or default
        if self.context["channel"] == "mcp" and not args.get("output"):
            roots = self.context["roots"]
            if not roots:
                raise AppError("POLICY_DENIED")
            if not any(Path(path).is_relative_to(root) for root in roots):
                path = roots[0]
        return safe_output(path, self.context, self.home)

    def execute(self, operation, args):
        op = operation.removeprefix("ytd_")
        try:
            validate_request(op, args)
            if op not in permitted(self.context):
                raise AppError("POLICY_DENIED")
            return self._execute(op, request_values(args))
        except AppError as error:
            return result(op, error=error)
        except ToolsBusy:
            return result(op, error=AppError("TOOLS_BUSY", retryable=True))
        except (OSError, sqlite3.Error):
            return result(op, error=AppError("OUTPUT_ERROR"))
        except Exception:
            return result(op, error=AppError("INTERNAL"))

    def _execute(self, op, args):
        if op == "capabilities":
            return result(op, dict(api_versions=["1.0"], protocol_versions=PROTOCOLS,
                                   operations=sorted("ytd_" + k for k in permitted(self.context)),
                                   modes=TOOLS["download"]["inputSchema"]["properties"]["mode"]["enum"],
                                   limits=dict(batch=100, playlist=500, audio_tracks=16, subtitle_tracks=32),
                                   permissions=[self.context.get("toolset", self.context["channel"])],
                                   exit_codes=sorted(v["exit_code"] for v in ERRORS.values()),
                                   components=["engine", "deno", "ffmpeg"]))
        if op in PROFILE_COMMANDS:
            if "output" in args.get("changes", {}):
                self.output(args["changes"], {})
            return result(op, self.profiles.execute(op, args))
        if op.startswith("account_"):
            return result(op, self.accounts.execute(op, args, self.context))
        if op in ("doctor", "tools_status"):
            from . import maintenance
            if "output" in args:
                self.output(args, {})
            data = (maintenance.doctor if op == "doctor" else maintenance.status)(args, self.home)
            return result(op, data)
        from .jobs import Jobs
        return Jobs(self).execute(op, args)
