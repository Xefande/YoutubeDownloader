"""Regression checks for long-lived clients, durable retries and JSON streams."""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths, cli, jobs, mcp_server
from yt_downloader.application import Application
from yt_downloader.contracts import AppError, PROTOCOLS, dumps, resource, validate_schema


class AutomationAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "state"
        self.output = root / "media"
        launch = patch.object(jobs, "launch")
        self.spawn = launch.start()
        self.addCleanup(launch.stop)
        for change in (patch.object(app_paths, "APP_DIR", root / "app"),
                       patch.object(app_paths, "DEFAULT_CONFIG_PATH", root / "absent"),
                       patch.dict(os.environ, YTDOWNLOADER_HOME=str(self.home))):
            change.start()
            self.addCleanup(change.stop)
        self.app = Application()
        self.args = dict(url="https://youtu.be/EXAMPLE0002", output=str(self.output), wait_seconds=0)
        self.ctx = dict(channel="mcp", home=self.home, toolset="extended", roots=[str(self.output)])

    def queue(self):
        job = self.app.execute("download", self.args)
        self.assertEqual(job["status"], "queued", job)
        return job["job_id"], self.spawn.call_args.args[-1]

    def expire(self, jid):
        with self.app.store.db(True) as db:
            db.execute("UPDATE jobs SET lease=0 WHERE id=?", (jid,))

    def test_expired_zero_wait_poll_fences_worker_and_preserves_live_job(self):
        dead, token = self.queue()
        self.app.store.claim(dead, token)
        live, other = self.queue()
        self.app.store.claim(live, other)
        self.expire(dead)
        result = self.app.execute("job_status", dict(job_id=dead, wait_seconds=0))
        self.assertEqual(result["error"]["code"], "TIMEOUT")
        validate_schema(resource("download-result.schema.json"), result)
        with self.assertRaises(AppError):
            self.app.store.heartbeat(dead, token)
        self.app.store.heartbeat(live, other)
        self.assertEqual(self.app.execute("cancel", dict(job_id=dead)), result)
        self.assertIsNone(self.app.store.get(dead)["lease"])

    def test_cancel_and_list_reconcile_lost_workers_without_restart(self):
        jid, token = self.queue()
        self.expire(jid)
        with self.assertRaises(AppError):
            self.app.store.claim(jid, token)
        self.assertEqual(self.app.execute("cancel", dict(job_id=jid))["exit_code"], 18)
        jid, _ = self.queue()
        self.assertEqual(self.app.execute("cancel", dict(job_id=jid))["status"], "cancel_requested")
        self.expire(jid)
        self.assertEqual(self.app.execute("jobs", dict(state="active"))["data"]["entries"], [])
        self.assertEqual(self.app.execute("job_status", dict(job_id=jid))["exit_code"], 130)

    def test_replay_key_recovers_retry_after_repair_even_when_nothing_is_missing(self):
        parent, token = self.queue()
        self.app.store.claim(parent, token)
        doc = json.loads((Path(__file__).parent / "fixtures_v1" / "examples.json").read_bytes())["by_id"]
        doc["job_id"] = parent
        self.app.store.save(parent, token, doc)
        args = dict(job_id=parent, wait_seconds=0, idempotency_key="repair")
        with patch("yt_downloader.media_pipeline.verify_artifacts", return_value=False) as verify:
            child = self.app.execute("retry", args)
            self.assertEqual(child["status"], "queued", child)
            self.app.store.claim(child["job_id"], self.spawn.call_args.args[-1])
            self.app.store.save(child["job_id"], self.spawn.call_args.args[-1], dict(doc, job_id=child["job_id"]))
            verify.return_value = True
            replay = self.app.execute("retry", dict(args, wait_seconds=3))
            self.assertEqual(replay["job_id"], child["job_id"], replay)
            self.assertEqual(replay["status"], "completed")
            verify.assert_called_once()
            self.assertEqual(self.app.execute("retry", dict(args, indices=[0]))["exit_code"], 17)
            denied = Application(dict(self.ctx, roots=[str(self.home / "other")]))
            self.assertEqual(denied.execute("retry", args)["exit_code"], 16)
            self.assertEqual(self.spawn.call_count, 2)

    def test_cancelled_rpc_releases_waiter_and_keeps_job(self):
        jid, _ = self.queue()
        output = io.BytesIO()
        server = mcp_server.Server(self.ctx, output)
        entered = threading.Event()
        wait = jobs.Jobs._wait

        def watch(*args):
            entered.set()
            return wait(*args)

        params = dict(name="ytd_job_status", arguments=dict(job_id=jid, wait_seconds=5),
                      _meta={mcp_server.VERSION: PROTOCOLS[0], mcp_server.CAPABILITIES: {}})
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(jobs.Jobs, "_wait", watch):
            server.receive(dict(jsonrpc="2.0", id=3, method="tools/call", params=params), pool)
            self.assertTrue(entered.wait(3))
            server.receive(dict(jsonrpc="2.0", method="notifications/cancelled", params=dict(requestId=3)), pool)
            pool.submit(lambda: None).result(timeout=2)
        self.assertEqual(output.getvalue(), b"")
        self.assertEqual(self.app.store.get(jid)["status"], "queued")

    def test_rpc_errors_keep_valid_id_and_notifications_remain_silent(self):
        out = io.BytesIO()
        lines = [dict(method="notifications/cancelled", params=[]),
                 dict(method="tools/call", id=0, params=[]), dict(method="ping", id="next")]
        stream = io.BytesIO(b"".join(dumps(dict(jsonrpc="2.0", **msg)).encode() + b"\n" for msg in lines))
        mcp_server.Server(self.ctx, out).loop(stream)
        bad, good = map(json.loads, out.getvalue().splitlines())
        self.assertEqual((bad["id"], bad["error"]["code"]), (0, -32602))
        self.assertEqual(good["id"], "next")

    def test_json_flag_errors_and_integral_page_sizes(self):
        first = self.app.execute("download", dict(self.args, retries=1.0, idempotency_key="integral"))
        again = self.app.execute("download", dict(self.args, retries=1, idempotency_key="integral"))
        self.assertIsNotNone(first["job_id"])
        self.assertEqual(again["job_id"], first["job_id"])
        self.spawn.assert_called_once()
        for args, code in [(["--json", "profiles", "list", "--request", "-"], 0),
                           (["download", "--help", "--json"], 2), (["--version", "--x", "--json"], 2)]:
            out = io.StringIO()
            with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"limit":1e0}'))), \
                    patch.object(sys, "stderr", io.StringIO()), patch.object(sys, "stdout", out):
                self.assertEqual(cli.run(args), code)
            self.assertEqual(len(out.getvalue().splitlines()), 1)
            reply = json.loads(out.getvalue())
            self.assertEqual(reply["exit_code"], code)
            validate_schema(resource("data-result.schema.json"), reply)
