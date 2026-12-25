"""Local, read-only help for users and automation clients. Never execute examples."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tkinter as tk
from tkinter import ttk

from .automation_ui import powershell
from .platforms import open_folder
from .ui_theme import COLORS, enable_dark_title_bar

PAGES = (("user", "User guide"), ("ai", "AI command"), ("agent", "AI & commands"),
         ("commands", "Command list"), ("mcp", "MCP config"), ("examples", "Examples"),
         ("technical", "Technical guide"))
ENGLISH_DOCS = {"ai": "AI_COMMAND.md", "technical": "TECHNICAL_GUIDE.md"}
SAMPLES = {"Python": "client_example.py", "C#": "ClientExample.cs", "JSON template": "agent-stdio.json"}


def resource(app: Path, folder: str, name: str) -> Path:
    """Installed, unpacked internal ZIP, and development layouts."""
    base = app
    if app.name == "app" and (app.parent / "release.json").is_file() and not (app / folder).exists():
        base = app.parent
    path = base / folder / name
    if not getattr(sys, "frozen", False) and folder == "examples" and name != "agent-stdio.json" and not path.exists():
        path = base / "scripts" / name
    return path


def launcher(app):
    exe = app / "YTDownloader.exe"
    if exe.is_file():
        return [str(exe)]
    if not getattr(sys, "frozen", False) and (app / "vod_downloader.py").exists():
        return [sys.executable, str(app / "vod_downloader.py")]
    return [str(exe)]


def ai_instructions(app):
    guide = resource(app, "docs", ENGLISH_DOCS["ai"])
    return (f"Use my local YouTube Downloader. Read the attached AI_COMMAND.md or this local file:\n{guide}\n"
            "If connected via MCP, list the available tools and respect their permissions. "
            "Otherwise, with authorized PowerShell access on my PC, check the installed capabilities first:\n"
            f"{powershell(launcher(app) + ['capabilities', '--json'])}\n"
            "Without local tools, give me steps to run myself. Ask for any missing task, authorized URL or "
            "destination. Use guest access unless I explicitly authorize a linked account. Never request "
            "credentials or change settings, tools or accounts. Check tracks before downloading. "
            "Follow the job ID and report actual files, resolution, streams and missing items.\n"
            f"Local CLI and MCP reference: {guide.with_name('AGENT_INTEGRATION.md')}")


def mcp_config(app, client):
    """Keep the starter grant separate from any active profile, output or linked session."""
    command, *args = launcher(app)
    args += ["mcp", "--stdio", "--toolset", "basic", "--allow-output", str(app / "downloads")]
    if client == "Codex":
        return ("[mcp_servers.yt_downloader]\ncommand = " + json.dumps(command, ensure_ascii=False) +
                "\nargs = " + json.dumps(args, ensure_ascii=False))
    server = {"command": command, "args": args}
    if client == "VS Code":
        server["type"] = "stdio"
    key = "servers" if client == "VS Code" else "mcpServers"
    return json.dumps({key: {"yt_downloader": server}}, indent=2, ensure_ascii=False)


def render_document(view, source):
    """Render the subset of Markdown used in shipped guides. Links are inert text."""
    code = False
    for line in source.splitlines():
        if line.startswith("```"):
            code = not code
            continue
        if code:
            view.insert("end", line + "\n", "code")
        elif line.startswith(("<a id=", "[Magyar", "[English")) or re.fullmatch(r"\|[- :|]+\|", line):
            continue
        elif line.startswith("#"):
            size = "title" if line.startswith("# ") else "heading"
            view.insert("end", line.lstrip("# ") + "\n", size)
        elif line.startswith("|"):
            cells = [c.strip().replace("`", "") for c in line.strip("|").split("|")]
            if len(cells) == 4:
                view.insert("end", f"{cells[0]}    ·    {cells[1]}\n", "key")
                view.insert("end", f"{cells[2]}    ·    {cells[3]}\n", "desc")
            else:
                view.insert("end", cells[0] + "    ", "key")
                view.insert("end", "  ·  ".join(cells[1:]) + "\n", "desc")
        elif line:
            line = re.sub(r"\[([^]]+)\]\(([^)]+)\)", lambda m: m[1] + (" (" + m[2] + ")" if m[2].startswith("https://") else ""), line)
            if line.startswith("- "):
                line = "•  " + line[2:]
            for segment in re.split(r"(\*\*.+?\*\*|`[^`]+`)", line):
                if segment.startswith("**") and segment.endswith("**"):
                    view.insert("end", segment[2:-2], "bold")
                elif segment.startswith("`") and segment.endswith("`"):
                    view.insert("end", segment[1:-1], "key")
                else:
                    view.insert("end", segment)
            view.insert("end", "\n", "desc")


class GuideWindow(tk.Toplevel):
    def __init__(self, owner, app):
        super().__init__(owner, bg=COLORS["bg"])
        self.app = app
        self.title("Guides  ·  YouTube Downloader")
        self.transient(owner)
        self.geometry(f"{min(940, max(780, owner.winfo_width()-60))}x{min(700, max(510, owner.winfo_height()-80))}")
        self.minsize(760, 500)
        enable_dark_title_bar(self)
        self.bind("<Escape>", lambda _: self.destroy())
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        nav = ttk.Frame(self, style="App.TFrame")
        nav.grid(row=0, column=0, sticky="ns", padx=16, pady=16)
        ttk.Label(nav, text="Guides", style="Title.TLabel").pack(anchor="w", pady=(0, 10))
        self.pages = {}
        for page, title in PAGES:
            button = ttk.Button(nav, text=title, padding=(10, 5), width=0,
                                command=lambda key=page: self.select_page(key))
            button.pack(fill="x", pady=(0, 3))
            self.pages[page] = button
        self.btn_docs = ttk.Button(nav, text="Open guides folder", style="Secondary.TButton",
                                   command=lambda: self.open_dir("docs"))
        self.btn_docs.pack(side="bottom", fill="x")
        ttk.Button(nav, text="Open examples folder", style="Secondary.TButton",
                   command=lambda: self.open_dir("examples")).pack(side="bottom", fill="x", pady=(6, 6))
        ttk.Button(nav, text="Open app folder", style="Secondary.TButton",
                   command=lambda: self.open_dir("")).pack(side="bottom", fill="x")
        body = ttk.Frame(self, style="CardBody.TFrame", padding=16)
        body.grid(row=0, column=1, sticky="nsew", pady=16, padx=(0, 16))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        header = ttk.Frame(body, style="CardBody.TFrame")
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        self.search = tk.StringVar(self)
        self.query = ttk.Entry(header, textvariable=self.search, width=15)
        self.query.pack(side="left", fill="x", expand=True)
        self.query.bind("<Return>", self.find)
        self.bind("<Control-f>", lambda _: self.query.focus_set())
        ttk.Button(header, text="Find next", command=self.find, style="Secondary.TButton").pack(side="left", padx=8)
        self.choices = {"lang": ("English", "Hungarian"), "mcp": ("JSON", "Codex", "VS Code"),
                        "examples": tuple(SAMPLES)}
        self.prefs = {key: values[0] for key, values in self.choices.items()}
        self.choice = ttk.Combobox(header, state="readonly", width=14)
        self.choice.pack(side="right")
        self.choice.bind("<<ComboboxSelected>>", self.pick)
        self.view = tk.Text(body, width=1, height=1, bg=COLORS["field"], fg=COLORS["text"],
                            relief="flat", wrap="word", highlightthickness=0, selectbackground=COLORS["selection"],
                            font=("Segoe UI", 10), padx=17, pady=12, cursor="arrow", spacing3=4)
        self.view.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.view.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.view.configure(yscrollcommand=scroll.set)
        for tag, size in (("title", 15), ("heading", 12), ("bold", 10)):
            self.view.tag_configure(tag, font=("Segoe UI", size, "bold"), spacing1=12 if tag == "heading" else 0)
        self.view.tag_configure("desc", spacing3=8)
        self.view.tag_configure("code", font=("Consolas", 10), foreground="#ABE4F9", spacing3=2)
        self.view.tag_configure("key", font=("Consolas", 10), foreground=COLORS["primary"])
        self.view.tag_configure("hit", background=COLORS["selection"], foreground=COLORS["text"])
        self.notice = tk.StringVar(self)
        ttk.Label(body, textvariable=self.notice, style="Muted.TLabel", width=1).grid(
            row=2, column=0, sticky="ew", pady=8)
        actions = ttk.Frame(body, style="CardBody.TFrame")
        actions.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.copy_text = ttk.Button(actions, text="Copy text", style="Secondary.TButton",
                                    command=lambda: self.copy(self.raw, "Text copied"))
        self.copy_text.pack(side="left")
        self.copy_ai = ttk.Button(actions, text="Copy AI instructions", style="Secondary.TButton",
                                  command=lambda: self.copy(ai_instructions(self.app), "Instructions copied"))
        self.copy_ai.pack(side="left", padx=8)
        self.copy_mcp = ttk.Button(actions, text="Copy MCP config", style="Secondary.TButton",
                                   command=self.copy_config)
        self.show_ai = ttk.Button(actions, text="Show AI file", style="Secondary.TButton",
                                  command=self.show_ai_file)

    def show_ai_file(self):
        path = resource(self.app, "docs", ENGLISH_DOCS["ai"])
        try:
            if not path.is_file():
                raise FileNotFoundError
            if sys.platform == "win32":
                explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
                subprocess.Popen([str(explorer), "/select,", str(path)], close_fds=True)
            else:
                open_folder(path.parent)
            self.notice.set(f"Attach {path.name} to your message and describe your task.")
        except (OSError, KeyError):
            self.notice.set(f"Cannot show {path.name}. Check the guides folder.")

    def open_dir(self, folder):
        try:
            path = resource(self.app, folder, "") if folder else self.app
            if not path.is_dir():
                raise FileNotFoundError
            open_folder(path)
        except OSError:
            self.notice.set("Folder unavailable. Repair the installation if needed.")

    def pick(self, _event=None):
        self.prefs[self.category] = self.choice.get()
        self.select_page(self.page)

    def select_page(self, page):
        self.page = page
        self.category = page if page in self.choices else "lang"
        for key, button in self.pages.items():
            button.configure(style="GuideActive.TButton" if key == page else "Guide.TButton")
        value = self.prefs[self.category]
        if page in ENGLISH_DOCS:
            self.choice.pack_forget()
        else:
            self.choice.configure(values=self.choices[self.category])
            self.choice.set(value)
            self.choice.pack(side="right")
        self.copy_text.configure(text="Copy AI file" if page == "ai" else "Copy text")
        self.show_ai.pack_forget()
        self.copy_mcp.pack_forget()
        (self.show_ai if page == "ai" else self.copy_mcp).pack(side="left")
        self.query.delete(0, "end")
        self.view.configure(state="normal")
        self.view.delete("1.0", "end")
        self.notice.set("Ctrl + F to search    ·    Esc to close")
        self.raw = ""
        try:
            if page in ENGLISH_DOCS:
                if page == "ai":
                    self.view.insert("end", "Give your assistant a task\n", "title")
                    self.view.insert("end", "Choose Show AI file and attach AI_COMMAND.md, or choose Copy AI file "
                                     "and paste the guide into the chat. Describe your task.\n\n")
                    self.view.insert("end", "Copy AI instructions", "bold")
                    self.view.insert("end", " copies this shorter message with your local paths.\n", "desc")
                    self.view.insert("end", ai_instructions(self.app) + "\n\n", "code")
                    self.view.insert("end", "Portable file   ·   AI_COMMAND.md\n", "heading")
                    self.notice.set("The portable file contains no paths from your PC.")
                path = resource(self.app, "docs", ENGLISH_DOCS[page])
                self.raw = path.read_text(encoding="utf-8-sig")
                render_document(self.view, self.raw)
            elif page == "mcp":
                self.raw = mcp_config(self.app, value)
                self.view.insert("end", "Connect an MCP client\n", "title")
                self.view.insert("end", "Choose your client above. Merge the entry into its configuration and restart "
                                 "the client. This grants five basic tools and saves files in the app’s downloads folder. "
                                 "Change the output folder in the configuration if needed.\n\n")
                self.view.insert("end", self.raw, "code")
                self.notice.set("Only the configuration is copied. Your client settings stay unchanged.")
            elif page == "examples":
                path = resource(self.app, "examples", SAMPLES[value])
                self.raw = path.read_text(encoding="utf-8-sig")
                self.view.insert("end", path.name + "\n", "title")
                self.view.insert("end", self.raw, "code")
                self.notice.set("Examples are shown as text. Use MCP config for your installed paths.")
            else:
                name = "USER_GUIDE" if page == "user" else "AGENT_INTEGRATION"
                path = resource(self.app, "docs", name + ("_HU.md" if value == "Hungarian" else ".md"))
                self.raw = path.read_text(encoding="utf-8-sig")
                if page == "commands":
                    self.raw = self.raw.split('id="operations"></a>')[1].split('id="errors"></a>')[0].strip()
                render_document(self.view, self.raw)
        except (OSError, UnicodeError, IndexError):
            self.raw = ""
            self.view.insert("end", "Guide unavailable\n", "title")
            self.view.insert("end", "Open the guides folder or run Setup again to repair missing files.")
        self.copy_text.configure(state="normal" if self.raw else "disabled")
        self.show_ai.configure(state="normal" if self.raw else "disabled")
        self.view.configure(state="disabled")
        self.view.yview_moveto(0)

    def find(self, _event=None):
        query = self.search.get().strip()
        last = self.view.tag_ranges("hit")
        self.view.tag_remove("hit", "1.0", "end")
        if not query:
            self.query.focus_set()
            self.notice.set("Enter a word or command to find.")
            return
        start = last[-1] if last else "1.0"
        pos = self.view.search(query, start, nocase=True)
        if pos:
            self.view.tag_add("hit", pos, f"{pos}+{len(query)}c")
            self.view.see(pos)
            self.notice.set("Press Enter for the next match.")
        else:
            self.notice.set("No matches on this page.")

    def copy_config(self):
        self.select_page("mcp")
        self.copy(self.raw, f"{self.choice.get()} configuration copied. Check the output folder before use.")

    def copy(self, content, status):
        try:
            self.clipboard_clear()
            self.clipboard_append(content)
            self.notice.set(status)
        except tk.TclError:
            self.notice.set("Clipboard busy. Try again.")
