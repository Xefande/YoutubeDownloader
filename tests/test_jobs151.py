"""End-to-end admission and scope tests. Synthetic extraction, real file-backed SQLite."""
import io
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from yt_downloader import jobs
from yt_downloader.application import Application
from yt_downloader.contracts import AppError, PROTOCOLS, dumps, resource, source, validate_schema
from yt_downloader.mcp_server import CAPABILITIES, VERSION, Server

URL = "https://youtu.be/YE7VzlLtp-4"
URL2 = "https://www.youtube.com/watch?v=EXAMPLE0002"


def fixture(name):
    return json.loads((Path(__file__).parent / "fixtures_v1" / (name + ".json")).read_bytes())


class ApplicationJobs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "state"
        self.output = str(self.root / "media")
        self.ctx = dict(channel="cli", home=self.home)
        self.app = Application(self.ctx)
        self.request = dict(url=URL, output=self.output, wait_seconds=0)
        self.spawned = {}
        self.fake = patch.object(jobs, "launch", self.capture)
        self.fake.start()
        self.addCleanup(self.fake.stop)

    def capture(self, app, jid, token):
        self.spawned[jid] = token

    def work(self, jid, fn):
        token = self.spawned[jid]
        payload = self.app.store.claim(jid, token)
        with patch("yt_downloader.media_pipeline.download_one", side_effect=fn):
            try:
                jobs._run_job(self.app, jid, token, payload)
            except AppError as exc:
                self.app.store.control(jid, error=exc)
        return self.app.execute("job_status", {"job_id": jid})

    @staticmethod
    def planned(url, index, opts, session, scope, check, progress):
        assert session is None
        row = fixture("examples")["dry_run"]["items"][0]
        row.update(index=index, input_index=index, video_id=source(url)[0])
        progress(dict(downloaded_bytes=1, total_bytes=4))
        return row

    def test_transient_byte_estimates_always_match_the_download_contract(self):
        from yt_downloader.contracts import snapshot
        for done, total, expected in [(10, 64.005, (10, 65)), (3.3, 5, (3, 5)),
                                      (None, -1, (None, None)), (0, 0, (0, 0)),
                                      (True, "unknown", (None, None)),
                                      (float("nan"), float("inf"), (None, None))]:
            with self.subTest(done=done, total=total):
                event = dict(downloaded_bytes=done, total_bytes=total)
                progress = jobs.progress_snapshot(0, event)
                self.assertEqual((progress["downloaded_bytes"], progress["total_bytes"]), expected)
                active = snapshot("download", "job_example1", "running", total=1, progress=progress)
                validate_schema(resource("download-result.schema.json"), json.loads(dumps(active)))

    def test_worker_submission_cursors_and_repeat(self):
        args = dict(urls=[URL, URL2, URL], output=self.output, wait_seconds=0,
                    idempotency_key="cut-1", dry_run=True)
        a = self.app.execute("download_batch", args)
        self.assertEqual(a["status"], "queued", a)
        seen = []
        def item(*args):
            seen.append(args[0])
            return self.planned(*args)
        final = self.work(a["job_id"], item)
        self.assertEqual(len(seen), 2)
        self.assertEqual(final["summary"]["planned"], 3, final)
        self.assertFalse(Path(self.output).exists())
        self.assertEqual(self.app.execute("download_batch", args)["job_id"], a["job_id"])
        self.assertEqual(self.app.execute("download_batch", {**args, "quality": "480p"})["exit_code"], 17)
        page = self.app.execute("job_status", dict(job_id=a["job_id"], limit=1))
        self.assertEqual(page["summary"]["total"], 3)
        second = self.app.execute("job_status", dict(job_id=a["job_id"], cursor=page["page"]["next_cursor"]))
        self.assertEqual(second["page"]["snapshot_id"], page["page"]["snapshot_id"])
        self.assertEqual(second["items"][0]["index"], 1)
        for obj in [a, final, page, second]:
            validate_schema(resource("download-result.schema.json"), obj)

    def test_concurrent_replay_and_masked_job(self):
        barrier = threading.Barrier(2)
        def submit(_):
            barrier.wait(timeout=5)
            return Application(self.ctx).execute("download", dict(self.request, idempotency_key="same"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.map(submit, [1, 2])
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(a["job_id"], b["job_id"])
        other = Application(dict(self.ctx, channel="mcp", roots=[str(self.root / "different")]))
        self.assertEqual(other.execute("job_status", dict(job_id=b["job_id"]))["exit_code"], 16)
        self.assertEqual(other.execute("download", self.request)["exit_code"], 13)
        self.assertEqual(other.execute("update_tools", {})["exit_code"], 13)

    def test_cancel_before_second_fetch_and_recover_lease(self):
        res = self.app.execute("download_batch", dict(urls=[URL, URL2], output=self.output,
                                                     wait_seconds=0, dry_run=True))
        jid = res["job_id"]
        observed = []
        def stop(*args):
            observed.append(args[0])
            self.app.execute("cancel", dict(job_id=jid))
            return self.planned(*args)
        done = self.work(jid, stop)
        self.assertEqual(done["exit_code"], 130, done)
        self.assertEqual(len(observed), 1)
        self.assertEqual(done["summary"]["cancelled"], 2)
        self.assertEqual(self.app.execute("cancel", dict(job_id=jid)), done)
        jid = self.app.execute("download", self.request)["job_id"]
        with self.app.store.db(True) as db:
            db.execute("UPDATE jobs SET lease=0 WHERE id=?", (jid,))
        new = Application(self.ctx).execute("job_status", dict(job_id=jid))
        self.assertEqual(new["exit_code"], 18, new)
        with self.assertRaises(AppError):
            self.app.store.claim(jid, self.spawned[jid])

    def test_failed_retry_restores_original_indices_and_settings(self):
        res = self.app.execute("download_batch", dict(urls=[URL, URL2], output=self.output, wait_seconds=0))
        def refused(*args):
            raise AppError("AUTH_REQUIRED")
        done = self.work(res["job_id"], refused)
        self.assertEqual(done["exit_code"], 5, done)
        again = self.app.execute("retry", dict(job_id=res["job_id"], indices=[1], wait_seconds=0))
        self.assertNotEqual(again["job_id"], done["job_id"])
        after = self.work(again["job_id"], refused)
        self.assertEqual(after["items"][0]["input_index"], 1)
        self.assertEqual(self.app.execute("history", {})["data"]["entries"], [])
        self.assertEqual(self.app.execute("jobs", {"state":"failed"})["data"]["entries"].__len__(), 2)

    def test_batch_and_immutable_large_page(self):
        a = self.app.execute("download_batch", dict(urls=[URL] * 100, wait_seconds=0, dry_run=True,
                                                    output=self.output))
        done = self.work(a["job_id"], self.planned)
        self.assertEqual(len(done["items"]), 100)
        bad = self.app.execute("download_batch", dict(urls=[URL] * 101))
        self.assertEqual(bad["exit_code"], 2)
        doc = {"items": list(range(500)), "version": "first"}
        page = self.app.store.page(doc, "items", {"limit": 73}, "test")
        doc["version"] = "changed"
        items = []
        while True:
            self.assertEqual(page["version"], "first")
            items.extend(page["items"])
            cursor = page["page"]["next_cursor"]
            if not cursor:
                break
            with self.assertRaises(AppError):
                self.app.store.page(None, "items", dict(cursor=cursor), "other")
            page = self.app.store.page(None, "items", dict(cursor=cursor), "test")
        self.assertEqual(items, list(range(500)))
        with self.app.store.db(True) as db:
            db.execute("UPDATE pages SET expires=0")
        with self.assertRaises(AppError):
            self.app.store.page(None, "items", dict(cursor=page["page"]["snapshot_id"]), "test")

    def test_rpc_revisions_and_recovery(self):
        for version in PROTOCOLS:
            stream, output = io.BytesIO(), io.BytesIO()
            modern = version == PROTOCOLS[0]
            meta = {"_meta": {VERSION: version, CAPABILITIES: {}}} if modern else {}
            def push(method, params, rid=None):
                m = dict(jsonrpc="2.0", method=method, params={**params, **meta})
                if rid:
                    m["id"] = rid
                stream.write(dumps(m).encode()+b"\n")
            stream.write(b"bad json\n")
            if modern:
                push("server/discover", {}, 1)
            else:
                push("initialize", dict(protocolVersion=version, capabilities={}, clientInfo={"name":"test","version":"1"}), 1)
                push("notifications/initialized", {})
            push("tools/list", {}, 2)
            push("tools/call", {"name":"ytd_download", "arguments":{"url":"not a URL"}}, 3)
            push("tools/call", {"name":"ytd_update_tools", "arguments":{}}, 4)
            push("ping", {}, 5)
            stream.seek(0)
            Server(dict(self.ctx, channel="mcp"), output).loop(stream)
            rows = {r["id"]:r for r in map(json.loads, output.getvalue().splitlines())}
            self.assertEqual(rows[None]["error"]["code"], -32700)
            self.assertEqual(len(rows[2]["result"]["tools"]), 5)
            self.assertEqual(rows[4]["error"]["code"], -32602)
            call = rows[3]["result"]
            self.assertTrue(call["isError"])
            self.assertEqual(json.loads(call["content"][0]["text"]), call["structuredContent"])
            self.assertEqual(call["structuredContent"]["exit_code"], 2)
            self.assertIn("result", rows[5])
