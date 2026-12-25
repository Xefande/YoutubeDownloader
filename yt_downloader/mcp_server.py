"""Local UTF-8 JSON-RPC transport. No HTTP listener, shell or GUI."""
from __future__ import annotations

import argparse
import secrets
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from . import __version__, app_paths
from .application import Application, permitted, safe_output
from .contracts import AppError, PROTOCOLS, TOOLS, dumps, loads

MAX_LINE = 2 * 1024 * 1024
MAX_REPLY = 1024 * 1024
VERSION = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"


def configure(argv):
    parser = argparse.ArgumentParser(prog="YTDownloader.exe mcp", allow_abbrev=False)
    parser.add_argument("--stdio", action="store_true", required=True)
    parser.add_argument("--toolset", choices=["basic", "standard", "extended"], default="basic")
    parser.add_argument("--allow-output", action="append", default=[])
    parser.add_argument("--allow-account-profile", action="append", default=[])
    for flag in ("settings-write", "tool-updates", "desktop", "account-management", "account-disconnect"):
        parser.add_argument("--allow-" + flag, action="store_true", dest=flag.replace("-", "_"))
    flags = vars(parser.parse_args(argv))
    flags.pop("stdio")
    names = flags.pop("allow_account_profile")
    roots = flags.pop("allow_output") or [str(app_paths.APP_DIR / "downloads")]
    config = Application({"channel": "cli"})
    flags["roots"] = [safe_output(p, config.context, config.home) for p in roots]
    if ((flags["account_management"] or flags["account_disconnect"]) and not names or
            flags["toolset"] != "extended" and any(flags[k] for k in (
                "settings_write", "account_management", "account_disconnect", "desktop")) or
            flags["toolset"] == "basic" and flags["tool_updates"]):
        raise AppError("INVALID_REQUEST", "Incompatible MCP server options.")
    flags.update(channel="mcp", client_id=secrets.token_urlsafe(16), account_profiles={})
    for name in names:
        if name == "default":
            raise AppError("INVALID_REQUEST")
        flags["account_profiles"][name] = config.profiles.resolve({"profile": name})[1]
    return flags


class ProtocolError(Exception):
    def __init__(self, code, message):
        self.body = dict(code=code, message=message)


class Server:
    def __init__(self, context, output):
        self.context = context
        self.visible = permitted(context)
        self.output = output
        self.lock = threading.RLock()
        self.pending = {}
        self.initialized = False
        self.ready = False

    def send(self, request_id, **kwargs):
        raw = dumps(dict(jsonrpc="2.0", id=request_id, **kwargs)).encode("utf-8")
        if len(raw) >= MAX_REPLY:
            raw = dumps(dict(jsonrpc="2.0", id=request_id, error=dict(
                code=-32000, message="Response too large. Request fewer items."))).encode("utf-8")
        with self.lock:
            self.output.write(raw + b"\n")
            self.output.flush()

    def handle(self, method, params, cancel_wait=None):
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            raise ProtocolError(-32602, "Invalid metadata")
        modern = VERSION in meta
        if modern and (meta[VERSION] != PROTOCOLS[0] or not isinstance(meta.get(CAPABILITIES), dict)):
            raise ProtocolError(-32602, "Unsupported protocol version or client capabilities")
        complete = dict(resultType="complete") if modern else {}
        cache = dict(cacheScope="private", ttlMs=0) if modern else {}
        if method == "initialize":
            if self.initialized or modern or not isinstance(params.get("protocolVersion"), str):
                raise ProtocolError(-32602, "Invalid initialization")
            self.initialized = True
            return dict(protocolVersion=PROTOCOLS[1], capabilities={"tools": {}},
                        serverInfo=dict(name="yt-downloader", version=__version__))
        if method == "ping":
            return complete
        if method == "server/discover" and modern:
            return dict(**complete, **cache, supportedVersions=PROTOCOLS, capabilities={"tools": {}})
        if not modern and not self.ready:
            raise ProtocolError(-32002, "Initialize this session first")
        if method == "tools/list":
            if params.get("cursor") is not None:
                raise ProtocolError(-32602, "Invalid list cursor")
            return dict(**complete, **cache, tools=[v for k, v in TOOLS.items() if k in self.visible])
        if method != "tools/call":
            raise ProtocolError(-32601, "Method not found")
        name, args = params.get("name"), params.get("arguments", {})
        if (not isinstance(name, str) or not name.startswith("ytd_") or name[4:] not in self.visible
                or not isinstance(args, dict)):
            raise ProtocolError(-32602, "Unknown tool or invalid arguments")
        payload = Application(self.context, cancel_wait=cancel_wait).execute(name[4:], args)
        return dict(**complete, content=[dict(type="text", text=dumps(payload))],
                    structuredContent=payload, isError=payload["status"] in
                    ("failed", "cancelled", "no_match", "partial"))

    def reply(self, rid, method, params, event):
        try:
            if event.is_set():
                return
            try:
                reply = dict(result=self.handle(method, params, event))
            except ProtocolError as exc:
                reply = dict(error=exc.body)
            except Exception:
                reply = dict(error=dict(code=-32603, message="Internal error"))
            with self.lock:
                if not event.is_set():
                    self.send(rid, **reply)
        finally:
            with self.lock:
                self.pending.pop(rid, None)

    def receive(self, message, pool):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            raise ProtocolError(-32600, "Invalid request")
        method = message["method"]
        params = message.get("params", {})
        if "id" not in message:
            if not isinstance(params, dict):
                return
            if method == "notifications/initialized" and self.initialized:
                self.ready = True
            if method == "notifications/cancelled":
                target = params.get("requestId")
                with self.lock:
                    if type(target) in (str, int) and target in self.pending:
                        self.pending[target].set()
            return
        rid = message["id"]
        if type(rid) not in (str, int) or len(str(rid)) > 512:
            raise ProtocolError(-32600, "Invalid request ID")
        if not isinstance(params, dict):
            self.send(rid, error=dict(code=-32602, message="Invalid parameters"))
            return
        with self.lock:
            if rid in self.pending or len(self.pending) >= 32:
                self.send(rid, error=dict(code=-32600, message="Duplicate ID or queue full"))
                return
            event = self.pending[rid] = threading.Event()
        if method == "tools/call":
            pool.submit(self.reply, rid, method, params, event)
        else:
            self.reply(rid, method, params, event)

    def loop(self, input_stream):
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp") as pool:
            while True:
                line = input_stream.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE:
                    while line and not line.endswith(b"\n"):
                        line = input_stream.readline(MAX_LINE + 1)
                    self.send(None, error=dict(code=-32700, message="Input line too large"))
                    continue
                try:
                    self.receive(loads(line.decode("utf-8")), pool)
                except (AppError, UnicodeError):
                    self.send(None, error=dict(code=-32700, message="Parse error"))
                except ProtocolError as exc:
                    self.send(None, error=exc.body)
        return 0


def serve(argv):
    return Server(configure(argv), sys.stdout.buffer).loop(sys.stdin.buffer)
