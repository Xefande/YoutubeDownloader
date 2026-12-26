"""Admission, polling and isolated execution of downloads and maintenance."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

from . import app_paths
from .application import Application, safe_output
from .contracts import (ACTIVE, DOWNLOADS, AppError, aggregate, dumps, failed_item, loads, result,
                        snapshot, source, resource, validate_schema)
from .job_store import fingerprint, utc
from .tool_access import ToolsBusy, tool_access


def command(*args):
    wrapper = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parents[1] / "vod_downloader.py")]
    return [sys.executable, *wrapper, *args]


def worker_env(app):
    return dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1", YTDOWNLOADER_HOME=str(app.home),
                PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")


def launch(app, jid, token):
    """Only a random job ID appears on the command line. No inherited client streams."""
    p = subprocess.Popen(command("--job-worker", jid), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env=worker_env(app), close_fds=True,
                         start_new_session=os.name != "nt",
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    with p.stdin:
        p.stdin.write(token.encode("ascii"))
    threading.Thread(target=p.wait, daemon=True).start()


def _probe(app, payload):
    """Run network extraction outside the client and without a credential on the wire."""
    try:
        p = subprocess.run(command("--job-worker", "probe"), input=app.store.put_page(
            "probe-worker", payload, time.time()+120).encode("ascii"),
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           env=worker_env(app), close_fds=True)
    except subprocess.TimeoutExpired as exc:
        raise AppError("TIMEOUT") from exc
    if not p.stdout:
        raise AppError("INTERNAL")
    response = loads(p.stdout)
    if response["error"]:
        raise AppError(**response["error"])
    return response["data"]


def _maintenance_data():
    return dict(instance=None, access=dict(access_mode="guest", account_revision=None),
                scope=fingerprint(["maintenance"]), options={}, follow={}, urls=[], indices=[])


def _page_scope(ctx, scope, op, args):
    return fingerprint([ctx["channel"], ctx.get("client_id"), ctx["roots"], ctx.get("account_profiles"),
                        ctx.get("tool_updates"), scope, op,
                        {k: v for k, v in args.items() if k not in ("cursor", "limit", "wait_seconds")}])


class Jobs:
    def __init__(self, app):
        self.app = app
        self.ctx = app.context
        self.mcp = self.ctx["channel"] == "mcp"

    @property
    def store(self):
        return self.app.store

    def execute(self, op, args):
        if op == "probe":
            request = args.copy()
            request["url"] = source(request["url"])[1]
            payload = self.app.execution(request)
            payload["context"] = self.ctx
            scope = _page_scope(self.ctx, payload["scope"], op, request)
            data = None if "cursor" in args else _probe(self.app, payload)
            with self._guard(payload):
                page = self.store.page(data, "tracks", args, scope, mcp=self.mcp)
            return result(op, page)
        if op in DOWNLOADS:
            explicit = args.copy()
            playlist = args.get("scope") == "playlist"
            if "urls" in args:
                explicit["urls"] = [source(u)[1] for u in args["urls"]]
            else:
                explicit["url"] = source(args["url"], playlist)[1]
            payload = self.app.execution(explicit)
            opts = payload["options"]
            opts["output"] = self.app.output(args, opts)
            payload["urls"] = [] if playlist else explicit.get("urls", [explicit.get("url")])
            payload["indices"] = list(range(len(payload["urls"])))
            return self._submit(op, explicit, payload)
        if op == "update_tools":
            payload = _maintenance_data()
            payload["options"] = args.copy()
            return self._submit(op, args, payload)
        if op in ("jobs", "history"):
            payload = self.app.execution({k: v for k, v in args.items() if k in
                                          ("profile", "guest", "require_account", "account_revision")})
            return self._list(op, args, payload)
        row, payload = self._authorized(args)
        jid = row["id"]
        if op == "job_log":
            return self._list(op, args, payload)
        if op == "cancel":
            self.store.control(jid, cancel=True)
        if op in ("cancel", "job_status"):
            return self._wait(jid, payload, args, args.get("wait_seconds", 0))
        data = json.loads(row["response"])
        if op == "retry":
            return self._submit(op, args, payload, retry_data=data)
        if op in ("verify", "reveal"):
            with tool_access(app_paths.APP_DIR, exclusive=False):
                return self._verify(op, args, payload, data)
        raise AppError("INVALID_REQUEST")

    def _guard(self, payload):
        return self.app.accounts.guard(payload["follow"], payload["instance"], self.ctx, payload["access"])

    def _visible_output(self, payload):
        if "output" in payload["options"]:
            safe_output(payload["options"]["output"], self.ctx, self.app.home)

    def _authorized(self, args):
        row = self.store.get(args["job_id"])
        payload = json.loads(row["payload"])
        original = payload["follow"]
        if (args.get("profile", "default") != original.get("profile", "default") or
                (args.get("guest") and payload["access"]["access_mode"] != "guest") or
                (args.get("require_account") and payload["access"]["access_mode"] != "linked") or
                ("account_revision" in args and args["account_revision"] != original.get("account_revision"))):
            raise AppError("JOB_NOT_FOUND")
        try:
            if payload["instance"] is not None:
                current = self.app.execution(original)
                if current["scope"] != row["scope"]:
                    raise AppError("JOB_NOT_FOUND")
            elif self.mcp and not self.ctx.get("tool_updates"):
                raise AppError("JOB_NOT_FOUND")
            self._visible_output(payload)
        except AppError:
            raise AppError("JOB_NOT_FOUND") from None
        return row, payload

    def _list(self, op, args, payload):
        scope = payload["scope"]
        data = None
        if not args.get("cursor"):
            rows = self.store.entries(scope, op, args)
            if op == "jobs" and not args.get("profile") and (not self.mcp or self.ctx.get("tool_updates")):
                rows.extend(self.store.entries(_maintenance_data()["scope"], op, args))
            if self.mcp:
                visible = []
                for item in rows:
                    try:
                        self._visible_output(json.loads(self.store.get(item["job_id"])["payload"]))
                    except AppError:
                        continue
                    visible.append(item)
                rows = visible
            data = dict(entries=rows)
        with self._guard(payload):
            return result(op, self.store.page(data, "entries", args, _page_scope(self.ctx, scope, op, args),
                                              mcp=self.mcp, limit_default=20))

    def _submit(self, op, explicit, payload, *, retry_data=None):
        operation = "tools_update" if op == "update_tools" else "download"
        payload["context"] = self.ctx
        request = dict(operation=op, **explicit)
        key = explicit.get("idempotency_key")
        # A previous retry may already have restored the files. Recover its job ID
        # before probing the filesystem, then recheck authorization as for any replay.
        jid = self.store.replay(payload["scope"], key, request) if retry_data is not None and key else None
        token = None
        if not jid:
            if retry_data is not None:
                self._prepare_retry(explicit, payload, retry_data)
            with self._guard(payload):
                jid, token = self.store.create(operation, payload["scope"], request, payload, key)
        if token:
            try:
                launch(self.app, jid, token)
            except OSError:
                self.store.control(jid, error=AppError("INTERNAL", "Unable to start job worker."))
        else:
            _, payload = self._authorized(dict(job_id=jid, **payload["follow"]))
        timeout = explicit.get("wait_seconds", 5 if self.mcp else None)
        try:
            return self._wait(jid, payload, {}, timeout)
        except KeyboardInterrupt:
            if self.ctx["channel"] == "cli" and token:
                self.store.control(jid, cancel=True)
                return self._wait(jid, payload, {}, 10)
            raise

    def _wait(self, jid, payload, args, timeout):
        until = time.monotonic() + timeout if timeout is not None else float("inf")
        while True:
            row = self.store.get(jid)
            if row["status"] not in ACTIVE or args.get("cursor") or time.monotonic() >= until:
                break
            if self.app.cancel_wait is None:
                time.sleep(0.1)
            elif self.app.cancel_wait.wait(0.1):
                # Only this RPC has been withdrawn. Its durable job keeps running.
                raise AppError("CANCELLED")
        self._authorized(dict(job_id=jid, **payload["follow"]))
        answer = json.loads(row["response"])
        if answer["operation"] == "tools_update":
            return answer
        page_scope = _page_scope(self.ctx, payload["scope"], "job_status", dict(job_id=jid, **payload["follow"]))
        with self._guard(payload):
            return self.store.page(answer, "items", args, page_scope, mcp=self.mcp)

    def _prepare_retry(self, args, payload, data):
        if data["status"] in ACTIVE or data["operation"] != "download" or data["dry_run"]:
            raise AppError("CONFLICT")
        from .media_pipeline import verify_artifacts
        cache = self.app.state / "exports" / payload["scope"]
        indices = args.get("indices")
        if indices is None:
            with tool_access(app_paths.APP_DIR, exclusive=False):
                indices = [i["index"] for i in data["items"] if i["status"] in ("failed", "partial", "cancelled")
                           or i["status"] in ("reused", "completed") and not verify_artifacts(i, cache)]
        if not indices:
            raise AppError("CONFLICT", "No missing outputs to retry.")
        if any(i >= len(payload["urls"]) for i in indices):
            raise AppError("INVALID_REQUEST")
        payload.update(urls=[payload["urls"][i] for i in indices],
                       indices=[payload["indices"][i] for i in indices], parent_id=args["job_id"])
        payload["options"].update(scope="single", on_exists="reuse")

    def _verify(self, op, args, payload, data):
        from .media_pipeline import verify_artifacts
        files = []
        cache = self.app.state / "exports" / payload["scope"]
        for item in data.get("items", []):
            if args.get("index", item["index"]) != item["index"]:
                continue
            for art in item.get("artifacts", []):
                path = Path(art["file_path"])
                ok = verify_artifacts(dict(artifacts=[art], file_path=str(path)), cache)
                files.append(dict(file_path=str(path), valid=ok,
                                  reason=None if ok else ("MISSING" if not path.exists() else "CHANGED")))
        if not files:
            raise AppError("JOB_NOT_FOUND")
        with self._guard(payload):
            valid = all(i["valid"] for i in files)
            if op == "reveal":
                if not valid:
                    raise AppError("VERIFICATION_FAILED")
                if os.name != "nt":
                    raise AppError("POLICY_DENIED")
                subprocess.Popen(["explorer.exe", "/select,", files[0]["file_path"]], close_fds=True)
                return result(op, dict(job_id=args["job_id"], index=args.get("index", 0), opened=True))
            return result(op, dict(job_id=args["job_id"], valid=valid, files=files),
                          None if valid else AppError("VERIFICATION_FAILED"))


def _fault(exc):
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, ToolsBusy):
        return AppError("TOOLS_BUSY", retryable=True)
    if isinstance(exc, OSError):
        return AppError("OUTPUT_ERROR")
    return AppError("INTERNAL")


def progress_snapshot(index, event):
    """Network adapters may report fractional estimates or unknown-length sentinels."""
    def size(name):
        value = event.get(name)
        if type(value) is int and value >= 0:
            return value
        if type(value) is float and math.isfinite(value) and value >= 0:
            return math.ceil(value) if name == "total_bytes" else int(value)
        return None

    return dict(index=index, phase=event.get("phase", "fetching"), updated_at=utc(),
                downloaded_bytes=size("downloaded_bytes"), total_bytes=size("total_bytes"))


def _watch(app, jid, token, stop):
    """Stop only this isolated process when an unresponsive engine cannot cooperate."""
    requested = None
    while not stop.wait(1):
        try:
            app.store.heartbeat(jid, token)
            requested = None
        except AppError as exc:
            requested = requested or time.monotonic()
            if time.monotonic()-requested > 5:
                if exc.code == "CANCELLED":
                    app.store.control(jid, error=exc)
                os._exit(130)
        except Exception:
            # SQLite may have a short-lived writer. The publication fence remains mandatory.
            continue


def _own_children():
    """Use a private Win32 job to reap FFmpeg/Deno when this worker exits."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, w.INT, w.LPVOID, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        return
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, Win64. The first field is BASIC_LIMIT_INFORMATION.
    info = ctypes.create_string_buffer(144)
    w.DWORD.from_buffer(info, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (kernel.SetInformationJobObject(handle, 9, info, len(info))
            and kernel.AssignProcessToJobObject(handle, w.HANDLE(-1))):
        kernel.CloseHandle(handle)
    # On success the OS closes this process-local handle at worker exit.


def _run_job(app, jid, token, payload):
    db = app.store
    ctx = payload["context"]
    options = dict(payload["options"])
    scope = payload["scope"]
    access = payload["access"]
    follow = payload["follow"]
    profile = (follow, payload["instance"], ctx, access)

    def check():
        db.check(jid, token)
        if access["access_mode"] == "linked":
            with app.accounts.guard(*profile):
                pass

    @contextmanager
    def guard():
        with app.accounts.guard(*profile):
            safe_output(options["output"], ctx, app.home)
            # Serialize the short publication step with cancellation and lease expiry.
            with db.db(True) as tx:
                db.check(jid, token, db=tx)
                yield

    check()
    if payload["instance"] is None:
        from . import maintenance
        db.save(jid, token, snapshot("tools_update", jid, "running"))
        components = maintenance.update(options, app.home, check)
        ok = [c.get("verified") and c["status"] in ("unchanged", "updated") for c in components]
        if all(ok) and ok:
            state, error = "completed", None
        elif any(ok):
            state, error = "partial", AppError("PARTIAL")
        else:
            state, error = "failed", AppError("UPDATE_FAILED")
        db.save(jid, token, snapshot("tools_update", jid, state, items=components, error=error))
        return
    from . import media_pipeline as media
    options["_guard"] = guard
    options["_check"] = check
    options["_scope"] = scope
    options["_cache_dir"] = str(app.state / "exports" / scope)
    items = []
    completed = {}
    last = 0
    previous = None
    idx = None

    def send(state="running", progress=None, error=None, changed=False):
        data = snapshot("download", jid, state, total=len(payload["urls"]), items=items,
                        dry_run=options.get("dry_run", False), follow=follow, progress=progress,
                        access_mode=access["access_mode"], error=error)
        db.save(jid, token, data, payload if changed else None)

    def progress(event):
        nonlocal last, previous
        now = time.monotonic()
        current = (idx, event.get("phase", "fetching"), event.get("downloaded_bytes") is not None)
        if current != previous or event.get("finished") or now - last >= .35:
            previous = current
            last = now
            send(progress=progress_snapshot(idx, event))

    send()
    with tool_access(app_paths.APP_DIR, exclusive=False):
        if options.get("scope") == "playlist":
            with closing_session(app, profile) as session:
                urls = media.expand_urls(options["url"], options, session, scope)
            payload.update(urls=urls, indices=list(range(len(urls))))
            send(changed=True)
        for idx, url in enumerate(payload["urls"]):
            check()
            try:
                if not url:
                    raise AppError("UNAVAILABLE")
                if url in completed:
                    item = {**completed[url], "index": idx}
                    if item["status"] == "completed":
                        item["status"] = "reused"
                else:
                    progress(dict(phase="probing"))
                    item = None
                    if access.get("private_uploads") and options.get("scope") != "playlist":
                        from . import owner_download
                        item = owner_download.download(app.accounts, profile, url, idx, options, check, progress)
                    if item is None:
                        with closing_session(app, profile) as session:
                            item = media.download_one(url, idx, options, session, scope, check, progress)
                    if item["status"] in ("completed", "planned", "reused"):
                        completed[url] = item
                item["input_index"] = payload["indices"][idx]
                validate_schema(resource("download-result.schema.json")["properties"]["items"]["items"], item)
            except Exception as exc:
                err = _fault(exc)
                if err.code in ("CANCELLED", "CONFLICT", "POLICY_DENIED"):
                    raise err
                if isinstance(exc, AppError) and exc.code == "INVALID_REQUEST" and exc.message.startswith("Check "):
                    err = AppError("VERIFICATION_FAILED", "Media result did not match the output contract.")
                item = failed_item(idx, url, options, err)
                item["input_index"] = payload["indices"][idx]
            items.append(item)
            send()
        status, error = aggregate(items)
        send(status, error=error)


def closing_session(app, profile):
    session = app.accounts.session(*profile)
    return closing(session) if session else nullcontext(None)


def worker_entry(argv):
    if len(argv) != 1:
        return 2
    jid = argv[0]
    app = Application()
    if jid == "probe":
        try:
            token = sys.stdin.buffer.read(128).decode("ascii")
            with app.store.db(True) as db:
                row = db.execute("SELECT body FROM pages WHERE cursor=? AND scope='probe-worker' AND expires>?",
                                 (token, time.time())).fetchone()
                if not row:
                    raise AppError("POLICY_DENIED")
                payload = loads(row[0])
                db.execute("DELETE FROM pages WHERE cursor=?", (token,))
            profile = (payload["follow"], payload["instance"], payload["context"], payload["access"])
            def check():
                with app.accounts.guard(*profile):
                    pass
            from .media_pipeline import probe
            with tool_access(app_paths.APP_DIR, exclusive=False), closing_session(app, profile) as session:
                video = None
                if payload["access"].get("private_uploads"):
                    from . import owner_download
                    video = owner_download.identify(app.accounts, profile, payload["options"]["url"], check)
                data = (owner_download.probe(video, payload["scope"]) if video else
                        probe({**payload["options"], "_check": check}, session, payload["scope"]))
                check()
            response = result("probe", data)
        except Exception as exc:
            response = result("probe", error=_fault(exc))
        print(dumps(response), flush=True)
        return response["exit_code"]
    if not re.fullmatch(r"job_[\w-]{6,80}", jid):
        return 2
    token = sys.stdin.buffer.read(128).decode("ascii")
    try:
        payload = app.store.claim(jid, token)
    except AppError as err:
        return err.exit_code
    _own_children()
    stop = threading.Event()
    thread = threading.Thread(target=_watch, args=(app, jid, token, stop), daemon=True)
    thread.start()
    try:
        _run_job(app, jid, token, payload)
    except Exception as exc:
        error = _fault(exc)
        app.store.control(jid, error=error)
        return error.exit_code
    finally:
        stop.set()
        thread.join(timeout=2)
    return 0
