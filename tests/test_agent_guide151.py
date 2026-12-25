"""Offline checks for the CLI and MCP integration manual. All storage is disposable."""
import ast
import io
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from yt_downloader import app_paths, cli, mcp_server
from yt_downloader.application import Application, permitted
from yt_downloader.contracts import COMMANDS, TOOLS, PROTOCOLS, validate_request

BASE = Path(__file__).resolve().parents[1]
GUIDES = [BASE / "docs" / name for name in ("AGENT_INTEGRATION.md", "AGENT_INTEGRATION_HU.md")]
SAMPLE = BASE / "examples" / "agent-stdio.json"


def snippets(page, language):
    return re.findall(r"^" + chr(96) * 3 + language + r"\n(.*?)^~~~[ \t]*$".replace("~~~", chr(96) * 3),
                      page, re.MULTILINE | re.DOTALL)


class IntegrationGuide151(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name).resolve()
        self.install = home / "application"
        self.install.mkdir()
        self.output = home / "Agent Media"
        self.output.mkdir()
        for change in (patch.object(app_paths, "APP_DIR", self.install),
                       patch.object(app_paths, "DEFAULT_CONFIG_PATH", home / "missing"),
                       patch.dict(os.environ, {"YTDOWNLOADER_HOME": str(home / "user")})):
            change.start()
            self.addCleanup(change.stop)
        self.pages = [path.read_text("utf8") for path in GUIDES]
        self.assertEqual(len(self.pages), 2)

    def test_examples_are_windows_process_argv_and_valid_client_formats(self):
        config = json.loads(SAMPLE.read_bytes())
        endpoint = config["mcpServers"]["yt_downloader"]
        exe = self.install / "YTDownloader.exe"
        self.assertEqual(endpoint["command"], "__EXE__")
        self.assertEqual(endpoint["args"], ["mcp", "--stdio", "--toolset", "basic", "--allow-output", "__OUTPUT__"])
        for page in self.pages:
            self.assertIn("%LOCALAPPDATA%\\YTDownloader\\YTDownloader.exe", page)
            claude, vscode = map(json.loads, snippets(page, "json"))
            self.assertEqual(claude, config)
            self.assertEqual(vscode["servers"]["yt_downloader"], dict(endpoint, type="stdio"))
            codex, = snippets(page, "toml")
            literal = codex.replace("__EXE__", str(exe)).replace("__OUTPUT__", str(self.output))
            target = tomllib.loads(literal)["mcp_servers"]["yt_downloader"]
            self.assertEqual(target["command"], str(exe))
            self.assertEqual(target["args"][-1], str(self.output))
            ctx = mcp_server.configure(target["args"][1:])
            self.assertEqual(ctx["roots"], [str(self.output)])
            self.assertEqual(len(permitted(ctx)), 5)
            self.assertNotIn("account_status", permitted(ctx))
            self.assertNotIn("save_settings", permitted(ctx))
            self.assertEqual(json.loads(json.dumps(target)), target)

    def test_cli_examples_and_python_parse(self):
        example = dict(url="https://youtu.be/YE7VzlLtp-4", output=str(self.output), guest=True,
                       wait_seconds=0, quality="2160p", mode="video_only", idempotency_key="cut-151-001")
        with patch.object(cli, "read_input", return_value=json.dumps(example)):
            self.assertEqual(cli.parse(["download", "--request", "-", "--json"]), ("download", example))
        for page in self.pages:
            script, = snippets(page, "python")
            ast.parse(script)
            self.assertIn("shell=False", script)
            self.assertIn('["jobs", "status"]', script)
            args = {"$url": example["url"], "$out": str(self.output), "$id": "job_01JK2VZ9",
                    "$key": "cut-151-001", "$rev": "r17", "$status.account_revision": "c17",
                    "$attempt": "link-151", "$request.request_id": "q_demo01"}
            parsed = []
            for block in snippets(page, "powershell"):
                for line in block.splitlines():
                    if "& $exe " not in line:
                        continue
                    fragment = line.split("& $exe ", 1)[1].split(" |")[0].strip().rstrip(")")
                    argv = [args.get(v, v) for v in shlex.split(fragment)]
                    if "--help" in argv:
                        continue
                    if argv[0] == "mcp":
                        app = Application()
                        if "--allow-account-profile" in argv:
                            label = argv[argv.index("--allow-account-profile") + 1]
                            rev = app.profiles.execute("profiles", {})["revision"]
                            if not any(r["name"] == label for r in app.profiles.execute("profiles", {})["profiles"]):
                                app.profiles.execute("create_profile", dict(name=label, revision=rev))
                        ctx = mcp_server.configure(argv[1:])
                        self.assertEqual(ctx["roots"], [str(self.output)])
                        continue
                    if argv[0] != "--version":
                        operation, body = cli.parse(argv)
                        parsed.append(operation)
                        self.assertNotIn("session", body)
            self.assertGreaterEqual(len(parsed), 12)
            self.assertIn("account_connect", parsed)
            self.assertIn("job_status", parsed)

    def test_line_framing_both_protocols_and_structured_result(self):
        for page in self.pages:
            old, new, tools = snippets(page, "jsonl")
            for item in map(json.loads, tools.strip().splitlines()):
                validate_request(item["name"].removeprefix("ytd_"), item["arguments"])
            for index, sequence in enumerate((old, new)):
                ctx = mcp_server.configure(["--stdio", "--allow-output", str(self.output)])
                output = io.BytesIO()
                server = mcp_server.Server(ctx, output)
                server.loop(io.BytesIO(sequence.strip().encode("utf-8") + b"\n"))
                answers = {r["id"]:r["result"] for r in map(json.loads, output.getvalue().splitlines())}
                self.assertEqual(len(answers[2]["tools"]), 5)
                if index == 0:
                    self.assertEqual(answers[1]["protocolVersion"], PROTOCOLS[1])
                    self.assertEqual(answers[3]["structuredContent"]["exit_code"], 16)
                    self.assertTrue(answers[3]["isError"])
                else:
                    self.assertEqual(answers[1]["supportedVersions"], PROTOCOLS)

    def test_documented_tools_and_cli_verbs_match_contract(self):
        for guide, page in zip(GUIDES, self.pages):
            rows = re.findall(r"^\| ~([^~]+)~ \| ~(ytd_[a-z0-9_]+)~ \| ~([^~]+)~ \|".replace("~", chr(96)),
                              page, re.MULTILINE)
            self.assertEqual(len(rows), 30, guide.name)
            self.assertEqual({name for _, name, _ in rows}, {t["name"] for t in TOOLS.values()})
            for verb, name, grant in rows:
                command = COMMANDS[name[4:]]
                self.assertEqual(grant, command["access"])
                self.assertEqual(verb.split()[0], command["cli_argv"][1])
            for link in re.findall(r"\]\(([^)]+)\)", page):
                if link.startswith(("#", "https://")):
                    continue
                self.assertTrue((guide.parent / link).is_file(), link)

    def test_account_visibility_and_grant_dependencies(self):
        app = Application()
        rev = app.profiles.execute("profiles", {})["revision"]
        app.profiles.execute("create_profile", dict(name="editor", revision=rev))
        launch = ["--stdio", "--allow-output", str(self.output), "--toolset"]
        def visible(*args):
            return permitted(mcp_server.configure([*launch, *args]))
        first = visible("basic")
        standard = visible("standard")
        extended = visible("extended")
        self.assertTrue(first < standard < extended)
        self.assertNotIn("account_status", extended)
        profile = ["--allow-account-profile", "editor"]
        self.assertEqual(visible("basic", *profile), first)
        self.assertEqual(visible("standard", *profile), standard | {"account_status"})
        manage = visible("extended", *profile, "--allow-account-management")
        self.assertNotIn("account_disconnect", manage)
        self.assertIn("account_connect", manage)
        self.assertNotIn("account_approve", manage)
        self.assertEqual(visible("extended", *profile, "--allow-account-management",
                                 "--allow-account-disconnect", "--allow-settings-write",
                                 "--allow-tool-updates", "--allow-desktop"), set(COMMANDS))
        for args in (["basic", "--allow-tool-updates"], ["standard", "--allow-desktop"],
                     ["extended", "--allow-account-disconnect"]):
            with self.assertRaises(cli.AppError):
                visible(*args)
