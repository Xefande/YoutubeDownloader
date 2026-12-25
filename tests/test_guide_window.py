"""Verify the installed help workflow without opening Explorer or using the real clipboard."""
import ast
import gc
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import tkinter as tk
import tomllib
import unittest
from unittest.mock import patch

from yt_downloader import app_paths, cli, guide_ui
from yt_downloader.contracts import COMMANDS, validate_request
from yt_downloader.ui import App

DOCS = Path(__file__).resolve().parents[1] / "docs"


class ClientPaths(unittest.TestCase):
    def test_config_preserves_unicode_quotes_and_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "User's saját könyvtár"
            directory.mkdir()
            exe = directory / "YTDownloader.exe"
            exe.touch()
            for client in ("Codex", "VS Code", "JSON"):
                raw = guide_ui.mcp_config(directory, client)
                if client == "Codex":
                    entry = tomllib.loads(raw)["mcp_servers"]["yt_downloader"]
                else:
                    entry = json.loads(raw)["servers" if client == "VS Code" else "mcpServers"]["yt_downloader"]
                self.assertEqual(entry["command"], str(exe))
                self.assertEqual(entry["args"], ["mcp", "--stdio", "--toolset", "basic", "--allow-output",
                                                  str(directory / "downloads")])
            instructions = guide_ui.ai_instructions(directory)
            self.assertIn("User''s", instructions)
            self.assertIn("capabilities", instructions)
            self.assertIn(str(directory / "docs" / "AGENT_INTEGRATION.md"), instructions)
            self.assertIn(str(directory / "docs" / "AI_COMMAND.md"), instructions)

    def test_development_launcher_is_a_process_and_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "vod_downloader.py"
            script.touch()
            self.assertEqual(guide_ui.launcher(root), [sys.executable, str(script)])
            entry = json.loads(guide_ui.mcp_config(root, "JSON"))["mcpServers"]["yt_downloader"]
            self.assertEqual((entry["command"], entry["args"][:2]), (sys.executable, [str(script), "mcp"]))
            self.assertIn(str(script), guide_ui.ai_instructions(root))

    def test_portable_handoff_matches_live_commands_and_dry_run(self):
        page = (DOCS / "AI_COMMAND.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| ~([^~]+)~ \| ~ytd_(\w+)~ \| ([\w-]+) \|".replace("~", chr(96)), page, re.M)
        self.assertEqual(len(rows), len(COMMANDS))
        self.assertEqual({name for _, name, _ in rows}, set(COMMANDS))
        for verb, name, access in rows:
            self.assertEqual(COMMANDS[name]["access"], access)
            self.assertEqual(cli.VERBS[verb.split(" --")[0]], "download" if name == "download_batch" else name)
        commands = [s.removeprefix("& $exe ").split() for s in page.splitlines() if s.startswith("& $exe ")]
        samples = [json.loads(s) for s in page.splitlines() if s.startswith('{"name":"ytd_')]
        self.assertEqual([s["name"] for s in samples], ["ytd_probe", "ytd_download"])
        fields = {"$url": samples[0]["arguments"]["url"], "$out": samples[1]["arguments"]["output"],
                  "$id": "job_01JK2VZ9"}
        parsed = [cli.parse([fields.get(v, v) for v in args]) for args in commands if args[0] != "--version"]
        self.assertEqual([op for op, _ in parsed], ["capabilities", "probe", "download", "job_status"])
        for (operation, args), sample in zip(parsed[1:3], samples):
            validate_request(operation, sample["arguments"])
            self.assertEqual(args, sample["arguments"])
            self.assertTrue(args["guest"])
        self.assertTrue(parsed[2][1]["dry_run"])

    def test_technical_guide_example_and_local_references(self):
        page = (DOCS / "TECHNICAL_GUIDE.md").read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)]+)\)", page):
            self.assertTrue((DOCS / link).is_file(), link)
        code = page.split("```python\n", 1)[1].split("```", 1)[0]
        tree = ast.parse(code)
        run, = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute) and node.func.attr == "run"]
        argv = [ast.literal_eval(arg) for arg in run.args[0].elts[1:]]
        with patch.object(cli, "read_input", return_value="{}"):
            self.assertEqual(cli.parse(argv), ("capabilities", {}))
        self.assertIn("--json", argv)

    def test_portable_and_installed_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "release.json").write_text("{}")
            self.assertEqual(guide_ui.resource(base / "app", "docs", "a.md"), base / "docs/a.md")
            self.assertEqual(guide_ui.resource(base, "docs", "a.md"), base / "docs/a.md")
            self.assertIn(str(base / "docs" / "AI_COMMAND.md"), guide_ui.ai_instructions(base / "app"))


class HelpAndLayout(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "app", None))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = Path(directory.name) / "legacy.json"
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", config))
        self.enterContext(patch("tkinter.messagebox._show", side_effect=AssertionError("Unexpected modal")))
        original = tk.Toplevel.__init__

        def hidden(dialog, *args, **kwargs):
            original(dialog, *args, **kwargs)
            dialog.attributes("-alpha", 0.0)

        self.enterContext(patch.object(tk.Toplevel, "__init__", hidden))
        self.errors = []
        self.enterContext(patch.object(App, "report_callback_exception", lambda _app, *exc: self.errors.append(exc)))
        try:
            self.app = App(config_path=config, hidden=True)
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        self.addCleanup(self.app.destroy)
        self.app.update()

    def tearDown(self):
        self.assertFalse(self.errors, self.errors)

    def test_guide_and_folder_buttons(self):
        app = self.app
        with patch("yt_downloader.platforms.open_folder") as show:
            app.btn_app_folder.invoke()
            show.assert_called_once_with(app_paths.APP_DIR)
            app.btn_docs_folder.invoke()
            show.assert_called_with(app_paths.APP_DIR / "docs")
        app.btn_guides.invoke()
        helpbox = app._guide_window
        self.assertIn("Save your first video", helpbox.raw)
        with patch.object(guide_ui, "open_folder") as show:
            helpbox.btn_docs.invoke()
            show.assert_called_once_with(app_paths.APP_DIR / "docs")
        for lang in ("English", "Hungarian"):
            helpbox.choice.set(lang)
            helpbox.pick()
            for key in ("user", "agent", "commands", "examples", "mcp"):
                helpbox.pages[key].invoke()
                self.assertGreater(len(helpbox.raw), 110)
                if key == "commands":
                    self.assertIn("ytd_download_batch", helpbox.raw)
                    self.assertEqual(len([s for s in helpbox.raw.splitlines() if s.startswith("| ") and "ytd_" in s]), 30)
                    helpbox.search.set("ytd_download")
                    helpbox.find()
                    self.assertTrue(helpbox.view.tag_ranges("hit"))
            helpbox.select_page("user")
        self.assertIs(app.show_guides(), helpbox)
        helpbox.destroy()
        self.assertTrue(app.show_guides().winfo_exists())

    def test_config_copy_is_explicit_and_never_uses_current_request(self):
        app = self.app
        app.txt_urls.insert("1.0", "private-test-marker")
        app.var_out.set("private-destination")
        with patch.object(tk.Misc, "clipboard_clear"), patch.object(tk.Misc, "clipboard_append") as put:
            helpbox = app.show_guides("mcp")
            put.assert_not_called()
            helpbox.choice.set("Codex")
            helpbox.pick()
            helpbox.copy_mcp.invoke()
            self.assertIn("mcp_servers", tomllib.loads(put.call_args.args[0]))
            helpbox.copy_ai.invoke()
            self.assertEqual(put.call_count, 2)
            for call in put.call_args_list:
                self.assertNotIn("private-", call.args[0])
            self.assertIn("AGENT_INTEGRATION.md", put.call_args.args[0])

    def test_ai_file_and_prompt_are_distinct_and_local_only(self):
        self.app.txt_urls.insert("1.0", "private-test-marker")
        self.app.var_out.set("private-destination")
        portable = (DOCS / "AI_COMMAND.md").read_text(encoding="utf-8")
        with patch.object(tk.Misc, "clipboard_clear"), patch.object(tk.Misc, "clipboard_append") as put, \
             patch.object(guide_ui.subprocess, "Popen") as explorer, patch.object(guide_ui, "open_folder") as show:
            dialog = self.app.show_guides("ai")
            put.assert_not_called()
            explorer.assert_not_called()
            show.assert_not_called()
            self.assertEqual(dialog.raw, portable)
            self.assertNotIn(str(app_paths.APP_DIR), portable)
            self.assertIn(guide_ui.ai_instructions(app_paths.APP_DIR), dialog.view.get("1.0", "end"))
            dialog.copy_text.invoke()
            put.assert_called_once_with(portable)
            dialog.copy_ai.invoke()
            self.assertEqual(put.call_args.args[0], guide_ui.ai_instructions(app_paths.APP_DIR))
            for call in put.call_args_list:
                self.assertNotIn("private-", call.args[0])
            dialog.show_ai.invoke()
            if sys.platform == "win32":
                explorer.assert_called_once_with([str(Path(os.environ["SystemRoot"]) / "explorer.exe"),
                                                  "/select,", str(DOCS / "AI_COMMAND.md")], close_fds=True)
            else:
                show.assert_called_once_with(DOCS)
            self.assertEqual(put.call_count, 2)

    def test_compact_guides_keep_controls_visible_and_remember_language(self):
        dialog = self.app.show_guides()
        dialog.geometry("760x500")
        dialog.choice.set("Hungarian")
        dialog.pick()
        for key in ("ai", "technical", "mcp", "examples", "agent", "user"):
            dialog.pages[key].invoke()
            self.app.update()
            self.assertEqual(dialog.page, key)
            self.assertTrue(dialog.raw)
            self.assertEqual(bool(dialog.choice.winfo_ismapped()), key not in guide_ui.ENGLISH_DOCS)
            if key == "technical":
                self.assertEqual(dialog.raw, (DOCS / "TECHNICAL_GUIDE.md").read_text(encoding="utf-8"))
                dialog.search.set("jobs.sqlite3")
                dialog.find()
                self.assertTrue(dialog.view.tag_ranges("hit"))
            if key in ("agent", "user"):
                self.assertEqual(dialog.choice.get(), "Hungarian")
            for widget in (*dialog.pages.values(), dialog.btn_docs, dialog.query, dialog.copy_text,
                           dialog.copy_ai, dialog.show_ai if key == "ai" else dialog.copy_mcp):
                self.assertTrue(widget.winfo_ismapped(), (key, widget))
                self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), dialog.winfo_rootx() + 760)
                self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), dialog.winfo_rooty() + 500)
            self.assertGreater(dialog.view.winfo_height(), 180)

    def test_commands_panel_opens_each_reference(self):
        for title, key in (("AI command", "ai"), ("Technical guide", "technical"),
                           ("MCP config", "mcp"), ("Command list", "commands")):
            panel = self.app.commands_panel()
            body, = panel.winfo_children()
            controls = body.winfo_children()
            controls.extend(child for row in controls.copy() for child in row.winfo_children())
            button, = [w for w in controls if w.winfo_class() == "TButton" and w.cget("text") == title]
            button.invoke()
            self.assertFalse(panel.winfo_exists())
            self.assertEqual(self.app._guide_window.page, key)

    def test_missing_portable_file_has_local_recovery(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(guide_ui.subprocess, "Popen") as explorer:
            dialog = self.app.show_guides()
            dialog.app = Path(folder)
            dialog.select_page("ai")
            self.assertFalse(dialog.raw)
            self.assertIn("Guide unavailable", dialog.view.get("1.0", "end"))
            self.assertTrue(dialog.copy_text.instate(["disabled"]))
            self.assertTrue(dialog.show_ai.instate(["disabled"]))
            dialog.show_ai.invoke()
            explorer.assert_not_called()

    def test_four_long_links_and_audio_selection(self):
        app = self.app
        app.geometry("920x660")
        lines = ["https://youtu.be/YE7VzlLtp-4?label=" + "a" * 170 + str(i) for i in range(4)]
        app.txt_urls.insert("1.0", "\n".join(lines))
        app.update()
        for i in range(1, 5):
            _, y, _, height, _ = app.txt_urls.dlineinfo(f"{i}.0")
            self.assertLessEqual(y + height, app.txt_urls.winfo_height())
        self.assertEqual(app.profile_box["values"][-1], "+ Add profile…")
        self.assertFalse(hasattr(app, "btn_add_profile"))
        for widget in (app.profile_box, app.btn_guides, app.btn_docs_folder, app.btn_start, app.btn_app_folder):
            self.assertTrue(widget.winfo_ismapped())
            self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), app.winfo_rooty() + 660)
        app.rdo_audio.invoke()
        app.cmb_audio.set("MP3")
        app.cmb_audio.event_generate("<<ComboboxSelected>>")
        app.cmb_audio_track.set("Hungarian")
        app.cmb_audio_track.event_generate("<<ComboboxSelected>>")
        app.update()
        operation, args = app.request()
        self.assertEqual(operation, "download_batch")
        self.assertEqual(args["mode"], "mp3")
        self.assertEqual(args["audio_lang"], "hu")
        self.assertNotIn("quality", args)
        self.assertEqual(args["urls"], lines)
        self.assertIn("Hungarian", app.audio_summary.get())
