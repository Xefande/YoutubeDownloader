import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from yt_downloader.cli import parse, to_argv
from yt_downloader.contracts import (AppError, TOOLS, aggregate, loads, resource, source,
                                     validate_request, validate_schema)


def fixture(name):
    return json.loads((Path(__file__).parent / "fixtures_v1" / (name + ".json")).read_bytes())


class PublicContracts(unittest.TestCase):
    def test_all_wire_examples(self):
        requests = resource("commands.json")["examples"].copy()
        for filename in ("track-examples", "audit-examples", "account-examples", "profile-examples"):
            requests.extend(fixture(filename)["examples"])
        self.assertEqual(len(requests), 58)
        for e in requests:
            with self.subTest(tool=e["tool"]):
                actual = parse(e["cli_argv"][1:])
                self.assertEqual(actual, (e["tool"][4:], e["arguments"]))
                self.assertEqual(parse(to_argv(*actual)[1:]), actual)

    def test_invalid_fixtures(self):
        schemas = {v["name"]: v["inputSchema"] for v in TOOLS.values()}
        for name, prefix in [("download", "download"), ("tools_update", "update"), ("data", "data")]:
            schemas[name] = resource(prefix + "-result.schema.json")
        n = 0
        for filename in ("negative-cases", "audit-negative", "account-negative", "profile-negative"):
            for case in fixture(filename)["cases"]:
                n += 1
                key = case.get("schema") or case.get("tool") or case["operation"]
                with self.subTest(case=case["id"]), self.assertRaises(AppError):
                    validate_schema(schemas[key], case["payload"])
        self.assertEqual(n, 111)

    def test_all_outputs(self):
        results = [*fixture("examples").values(), *fixture("data-examples").values(),
                   *fixture("audit-examples")["results"].values()]
        self.assertEqual(len(results), 41)
        for value in results:
            prefix = {"download": "download", "tools_update": "update"}.get(value["operation"], "data")
            validate_schema(resource(prefix + "-result.schema.json"), value)

    def test_strict_utf8_inputs(self):
        for raw in ('{"x":0,"x":1}', '{"x":NaN}', '{"x":1e9999}', '"\\ud800"'):
            with self.assertRaises(AppError):
                loads(raw)
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "batch.txt"
            p.write_text("# title\n\nhttps://youtu.be/YE7VzlLtp-4\n", encoding="utf-8-sig")
            self.assertEqual(parse(["download", "--input", str(p)])[0], "download_batch")
            p.write_text(json.dumps(fixture("batch")), encoding="utf-8")
            self.assertEqual(parse(["download", "--request", str(p)])[1], fixture("batch"))
            for flags in (["--input", str(p), "--url", "x"], ["--request", str(p), "--video-only"]):
                with self.assertRaises(AppError):
                    parse(["download", *flags])

    def test_invalid_cli_emits_one_json_and_no_input(self):
        proc = subprocess.run([sys.executable, "vod_downloader.py", "download", "--url",
                               "bad", "--cookie", "secret", "--json"], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=15, stdin=subprocess.DEVNULL)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(b"secret", proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["error"]["code"], "INVALID_REQUEST")

    def test_canonical_urls(self):
        ident = "YE7VzlLtp-4"
        for path in ("youtube.com/watch?v=" + ident + "&list=PLdemo", "youtu.be/" + ident,
                     "www.youtube.com/shorts/" + ident, "m.youtube.com/live/" + ident):
            self.assertEqual(source("https://" + path)[0], ident)
        for path in ("youtu.be/short", "youtube.com/watch?v=" + ident + "&v=" + ident,
                     "youtube.com@other.test/watch?v=" + ident, "youtube.com:443/watch?v=" + ident):
            with self.assertRaises(AppError):
                validate_request("download", {"url": "https://" + path})

    def test_aggregate(self):
        bad = dict(status="failed", error=AppError("AUTH_REQUIRED").as_dict())
        good = dict(status="completed")
        self.assertEqual(aggregate([bad])[1].exit_code, 5)
        self.assertEqual(aggregate([good, bad])[1].exit_code, 3)
        self.assertEqual(aggregate([dict(status="skipped")])[1].exit_code, 4)
        self.assertEqual(aggregate([good], True)[1].exit_code, 130)
