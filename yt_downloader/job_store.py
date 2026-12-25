"""Local durable jobs. Short transactions, generation fenced workers, immutable result pages."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .contracts import ACTIVE, AppError, dumps, snapshot, aggregate, failed_item


def utc(t=None):
    return datetime.fromtimestamp(time.time() if t is None else t, timezone.utc).isoformat().replace("+00:00", "Z")


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def request_hash(request):
    return fingerprint({k: v for k, v in request.items() if k != "wait_seconds"})


def identity(prefix):
    return prefix + "_" + secrets.token_urlsafe(18)


def interrupted(payload, response, error):
    if response["operation"] == "tools_update":
        return snapshot("tools_update", response["job_id"], "cancelled" if error.code == "CANCELLED" else "failed",
                        error=error, items=response["components"])
    items = response["items"].copy()
    opts = payload["options"]
    for idx, url in enumerate(payload["urls"][len(items):], len(items)):
        item = failed_item(idx, url, opts, error)
        item["input_index"] = payload["indices"][idx]
        items.append(item)
    state, final = aggregate(items, error.code == "CANCELLED") if items else (
        "cancelled" if error.code == "CANCELLED" else "failed", error)
    return snapshot("download", response["job_id"], state, items=items, total=len(items),
                    dry_run=response["dry_run"], error=final, access_mode=response.get("access_mode"))


class JobStore:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / "jobs.sqlite3"
        with self.db(write=True) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise AppError("CONFIG_ERROR", "Job database requires a newer application.")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, scope TEXT NOT NULL, request_key TEXT,
                explicit_hash TEXT NOT NULL, effective_hash TEXT NOT NULL,
                payload TEXT NOT NULL, response TEXT NOT NULL, status TEXT NOT NULL,
                token TEXT NOT NULL, generation INTEGER NOT NULL, lease REAL,
                created REAL NOT NULL, modified REAL NOT NULL, UNIQUE(scope,request_key))""")
            db.execute("CREATE INDEX IF NOT EXISTS job_scope ON jobs(scope, created)")
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, job_id TEXT REFERENCES jobs(id) ON DELETE CASCADE,
                kind TEXT NOT NULL, created REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS pages (
                cursor TEXT PRIMARY KEY, scope TEXT, expires REAL, body TEXT)""")
            db.execute("PRAGMA user_version=1")
            now = time.time()
            db.execute("DELETE FROM pages WHERE expires<?", (now,))
            db.execute("DELETE FROM events WHERE created<?", (now-7*86400,))
            db.execute("DELETE FROM jobs WHERE lease IS NULL AND modified<?", (now-30*86400,))
            self._expire(db)

    def _expire(self, db):
        # Recheck under the write lock. A heartbeat may have won the race with a reader.
        for row in db.execute("SELECT * FROM jobs WHERE lease<?", (time.time(),)).fetchall():
            err = AppError("CANCELLED" if row["status"] == "cancel_requested" else "TIMEOUT")
            value = interrupted(json.loads(row["payload"]), json.loads(row["response"]), err)
            self._save(db, row, value, invalidate=True)

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    @staticmethod
    def _row(db, jid):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if row is None:
            raise AppError("JOB_NOT_FOUND")
        return row

    def get(self, jid):
        with self.db() as db:
            row = self._row(db, jid)
            if row["lease"] is None or row["lease"] >= time.time():
                return row
        with self.db(True) as db:
            self._expire(db)
            return self._row(db, jid)

    @staticmethod
    def _matching(db, scope, key, digest):
        if key:
            row = db.execute("SELECT id, explicit_hash FROM jobs WHERE scope=? AND request_key=?",
                             (scope, key)).fetchone()
            if row:
                if row["explicit_hash"] != digest:
                    raise AppError("CONFLICT")
                return row["id"]
        return None

    def replay(self, scope, key, request):
        with self.db() as db:
            return self._matching(db, scope, key, request_hash(request))

    def create(self, operation, scope, request, payload, key):
        digest = request_hash(request)
        with self.db(True) as db:
            self._expire(db)
            existing = self._matching(db, scope, key, digest)
            if existing:
                return existing, None
            if db.execute("SELECT count(*) FROM jobs WHERE lease IS NOT NULL").fetchone()[0] >= 16:
                raise AppError("TOOLS_BUSY", "The local job queue is full.", retryable=True)
            now = time.time()
            jid, token = identity("job"), secrets.token_urlsafe(32)
            response = snapshot(operation, jid, "queued", total=len(payload.get("urls", [])),
                                dry_run=payload["options"].get("dry_run", False),
                                access_mode=payload["access"]["access_mode"], follow=payload["follow"])
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                jid, scope, key, digest, fingerprint(payload["options"]), dumps(payload),
                dumps(response), "queued", fingerprint(token), 0, now + 60, now, now))
            db.execute("INSERT INTO events(job_id,kind,created) VALUES(?,?,?)", (jid, "queued", now))
            return jid, token

    def claim(self, jid, token):
        with self.db(True) as db:
            row = self._row(db, jid)
            if (not secrets.compare_digest(row["token"], fingerprint(token)) or row["generation"] != 0
                    or row["status"] not in ("queued", "cancel_requested") or row["lease"] < time.time()):
                raise AppError("CONFLICT")
            db.execute("UPDATE jobs SET generation=1,lease=? WHERE id=?", (time.time()+30, jid))
            return json.loads(row["payload"])

    def _save(self, db, row, response, *, invalidate=False):
        state = response["status"]
        now = time.time()
        lease = now + 30 if state in ACTIVE else None
        db.execute("UPDATE jobs SET status=?,response=?,modified=?,lease=?,generation=generation+? WHERE id=?",
                   (state, dumps(response), now, lease, int(invalidate), row["id"]))
        if row["status"] != state:
            db.execute("INSERT INTO events(job_id,kind,created) VALUES(?,?,?)", (row["id"], state, now))

    def control(self, jid, *, cancel=False, error=None):
        with self.db(True) as db:
            self._expire(db)
            row = self._row(db, jid)
            value = json.loads(row["response"])
            if row["status"] in ACTIVE:
                if error:
                    value = interrupted(json.loads(row["payload"]), value, error)
                    self._save(db, row, value, invalidate=True)
                elif cancel and row["status"] != "cancel_requested":
                    value["status"] = "cancel_requested"
                    self._save(db, row, value)
            return value

    def check(self, jid, token, *, db=None):
        row = self._row(db, jid) if db else self.get(jid)
        if (row["generation"] != 1 or row["status"] not in ACTIVE or
                not secrets.compare_digest(row["token"], fingerprint(token)) or row["lease"] < time.time()):
            raise AppError("CONFLICT")
        if row["status"] == "cancel_requested":
            raise AppError("CANCELLED")
        return row

    def heartbeat(self, jid, token):
        with self.db(True) as db:
            self.check(jid, token, db=db)
            db.execute("UPDATE jobs SET lease=? WHERE id=?", (time.time()+30, jid))

    def save(self, jid, token, response, payload=None):
        with self.db(True) as db:
            row = self.check(jid, token, db=db)
            if payload is not None:
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (dumps(payload), jid))
            self._save(db, row, response)

    def entries(self, scope, op, args):
        rows = []
        if op == "jobs":
            with self.db(True) as db:
                self._expire(db)
        with self.db() as db:
            if op == "job_log":
                return [dict(job_id=args["job_id"], seq=i, kind=r["kind"], message=r["kind"])
                        for i, r in enumerate(db.execute("SELECT kind FROM events WHERE job_id=? ORDER BY seq",
                                                        (args["job_id"],)), 1)]
            for row in db.execute("SELECT response FROM jobs WHERE scope=? ORDER BY created DESC", (scope,)):
                response = json.loads(row[0])
                if op == "jobs":
                    selector = args.get("state")
                    if selector == "failed" and response["status"] not in ("failed", "partial"):
                        continue
                    if selector in ("active", "finished") and (selector == "active") != (response["status"] in ACTIVE):
                        continue
                    rows.append({k: response[k] for k in ("job_id", "operation", "status")})
                else:
                    for item in response.get("items", []):
                        if item.get("file_path") and args.get("video_id", item["video_id"]) == item["video_id"]:
                            rows.append(dict(job_id=response["job_id"], **{
                                k: item[k] for k in ("index", "video_id", "file_path")}))
        return rows

    def put_page(self, scope, value, expires):
        cursor = identity("cursor")
        with self.db(True) as db:
            db.execute("INSERT INTO pages VALUES(?,?,?,?)", (cursor, scope, expires, dumps(value)))
        return cursor

    def page(self, data, field, args, scope, *, mcp=False, limit_default=None):
        cursor = args.get("cursor")
        if cursor:
            with self.db() as db:
                row = db.execute("SELECT body,expires FROM pages WHERE cursor=? AND scope=? AND expires>?",
                                 (cursor, scope, time.time())).fetchone()
            if not row:
                raise AppError("CONFLICT", "Page expired or filters changed. Start again from the first page.")
            data, offset, limit, sid = json.loads(row[0])
            expires = row[1]
            if args.get("limit", limit) != limit:
                raise AppError("CONFLICT")
        else:
            offset, expires, sid = 0, time.time()+900, identity("snap")
            limit = args.get("limit", limit_default or (100 if mcp else max(1, len(data[field]))))
        entries = data[field]
        cut = min(offset+limit, len(entries))
        while mcp and cut > offset and len(dumps({**data, field: entries[offset:cut]}).encode()) > 320_000:
            cut -= 1
        if cut == offset and entries:
            raise AppError("OUTPUT_ERROR", "One result exceeds the client size limit.")
        next_cursor = None
        if cut < len(entries):
            next_cursor = self.put_page(scope, (data, cut, limit, sid), expires)
        page = {**data, field: entries[offset:cut]}
        if field == "items":
            if cursor or next_cursor or "limit" in args:
                page["page"] = dict(offset=offset, returned=cut-offset, snapshot_id=sid, next_cursor=next_cursor)
        else:
            page["next_cursor"] = next_cursor
        return page
