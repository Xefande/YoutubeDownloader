"""Offline checks executed by the frozen desktop application, not the build Python."""
from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import traceback


def check_exports(source, folder):
    """Use production stream mapping and verification against a local two-stream input."""
    from .media_select import Output, Track
    from .media_export import export, inspect

    video = Track('video', None, None, [{'vcodec': 'mpeg4'}], 'fixture-video')
    first = Track('audio', 'hu', 'original', [{'acodec': 'aac'}], 'fixture-first')
    second = Track('audio', 'en', 'dubbed', [{'acodec': 'aac'}], 'fixture-second')

    def check():
        pass

    for suffix, tracks in [('silent', [video]), ('multitrack', [video, first, second])]:
        path = folder / f'{suffix}.mp4'
        measured, width, height = export(Output('video', 'mp4', tracks), [source] * len(tracks),
                                         path, {'mode': 'video'}, check)
        actual = inspect(path, check)
        if ((width, height) != (64, 64) or [item['type'] for item in measured] != [t.kind for t in tracks]
                or [item['codec_type'] for item in actual] != [t.kind for t in tracks]):
            raise ValueError('Offline export has an unexpected layout.')
        if suffix == 'multitrack':
            if [x['tags']['language'] for x in actual[1:]] != ['hun', 'eng']:
                raise ValueError('Incorrect audio order.')
            if [s['disposition']['default'] for s in actual[1:]] != [1, 0]:
                raise ValueError('Incorrect default audio.')


def check_windows(App, app, folder, saved_path):
    # Use two real hidden Tk roots in the installed application, both with disposable state.
    second = App(config_path=folder / "settings.json", hidden=True)
    second.report_callback_exception = app.report_callback_exception
    try:
        if second.profile_box.get() != "default" or second.var_out.get() != saved_path:
            raise ValueError("Unexpected initial profile in second window.")
        sample = app.store.execute("create_profile", dict(name="work", revision=app.revision))
        languages = [f"en-{i:03d}" for i in range(500)]
        app.store.save_gui("work", sample["revision"], {}, languages, [])
        if not app.load_profile("work") or len(app.extra_languages) != 500:
            raise ValueError("Large language list did not round-trip.")
        if second.profile != "default" or second._save_config_from_ui():
            raise ValueError("Unexpected cross-window selection or stale save.")
        if not second.load_profile("default") or not second._save_config_from_ui():
            raise ValueError("Unable to recover from concurrent edit.")
    finally:
        second.destroy()


def check_channel_identity(app, accounts):
    """Run the actual Settings controls in a disposable profile, without contacting Google."""
    import time
    from . import channel_ui, google_channel
    import base64
    import hashlib
    from http.client import HTTPConnection
    from urllib.parse import parse_qs, urlencode, urlsplit
    from .account_ui import AccountPanel

    channel = dict(id="UC" + "x" * 22, title="Offline channel")
    client = google_channel.publisher_client()
    records = accounts.vault.read()
    # Resolving a new profile creates an unlinked record, even on a clean install.
    if ("_google_desktop" in records or client is None or accounts.google_client() != client
            or any(r.get("google_channel") or r.get("google_grant") for r in records.values())):
        raise ValueError("Publisher sign-in unavailable on a fresh profile.")
    callbacks = []
    grants = []
    challenge = None
    redirect = None

    def open_local(url, browser, windows):
        nonlocal challenge, redirect
        query = parse_qs(urlsplit(url).query)
        if (browser != "Chrome" or query.get("client_id") != [client.client_id]
                or query.get("code_challenge_method") != ["S256"] or not query.get("state")):
            return False
        challenge, = query["code_challenge"]
        redirect, = query["redirect_uri"]
        target = urlsplit(redirect)
        if not target.port or redirect != f"http://127.0.0.1:{target.port}/":
            return False
        conn = HTTPConnection("127.0.0.1", target.port, timeout=3)
        try:
            conn.request("GET", "/?" + urlencode(dict(state=query["state"][0], code="offline-code")))
            response = conn.getresponse()
            response.read()
            callbacks.append(response.status)
            return response.status == 200
        finally:
            conn.close()

    def offline_google(host, path, *, body=None, token=None):
        if host == "www.googleapis.com" and path == google_channel._CHANNEL and token == "offline-access":
            return dict(items=[dict(id=channel["id"], snippet=dict(title=channel["title"]))])
        if host != "oauth2.googleapis.com" or path != "/token":
            return {}
        fields = parse_qs(body)
        if fields.get("client_id") != [client.client_id] or fields.get("client_secret") != [client.secret]:
            return {}
        reply = dict(access_token="offline-access", token_type="Bearer", scope=google_channel._SCOPE)
        if fields.get("grant_type") == ["authorization_code"]:
            verifier, = fields["code_verifier"]
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            if (base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii") != challenge
                    or fields.get("code") != ["offline-code"] or fields.get("redirect_uri") != [redirect]):
                return {}
            reply["refresh_token"] = "offline-refresh"
            grants.append("code")
        elif fields.get("grant_type") == ["refresh_token"] and fields.get("refresh_token") == ["offline-refresh"]:
            grants.append("refresh")
        else:
            return {}
        return reply

    def click(label):
        button, = [w for w in panel.row.winfo_children() if w.cget("text") == label]
        button.invoke()
        deadline = time.monotonic() + 8
        while panel.token and time.monotonic() < deadline:
            app.update()
            time.sleep(.02)
        if panel.token:
            raise ValueError("Channel operation timed out.")

    original_open = channel_ui.open_google
    original_google = google_channel._google
    dialog = None
    try:
        channel_ui.open_google = open_local
        google_channel._google = offline_google
        dialog = app.settings_window("YouTube")
        settings, = [w for w in children(dialog) if isinstance(w, AccountPanel)]
        panel = settings.channel_panel
        click("Continue with Google")
        data = accounts.details("work")
        if (panel.channel != channel or data["google_channel"] != channel or data["can_use"]
                or not data["google_revision"] or callbacks != [200] or grants != ["code"]):
            raise ValueError("Channel identity must persist without granting download access.")
        click("Check channel")
        refreshed = accounts.details("work")
        if (grants != ["code", "refresh"] or callbacks != [200] or refreshed["can_use"]
                or refreshed["google_channel"] != channel or panel.channel != channel
                or refreshed["google_revision"] == data["google_revision"]):
            raise ValueError("Saved channel verification failed.")
        click("Unlink channel")
        if accounts.details("work")["google_channel"] is not None:
            raise ValueError("Channel removal failed.")
    except Exception:
        raise ValueError("Offline channel identity check failed.") from None
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()
        google_channel._google = original_google
        channel_ui.open_google = original_open


def children(parent):
    for child in parent.winfo_children():
        yield child
        yield from children(child)


def check_studio_offer(app):
    """Run the actual packaged controls with a simulated denial, without opening Chrome."""
    from . import studio_download, youtube_offline
    from .media_probe import sanitized
    if not callable(studio_download.download) or not callable(youtube_offline.download):
        raise ValueError("Missing browser actions.")
    if not app.load_profile("work"):
        raise ValueError("Expected disposable work profile.")
    url = "https://youtu.be/abc_123-XYZ"
    requested = []
    reason = "Confirm your age"
    def deny(operation, args, done):
        if operation != "download" or args.get("url") != url or not args.get("guest"):
            raise ValueError("Unexpected ordinary download request.")
        done(dict(status="failed", items=[dict(index=0, status="failed",
                                               error=sanitized(Exception(reason)).as_dict())]))
    try:
        app.call = deny
        app.browser_download = requested.append
        app.txt_urls.insert("1.0", url)
        app.update()
        if not app.btn_upload.winfo_manager():
            raise ValueError("Missing single upload action.")
        app.btn_start.invoke()
        app.update()
        if requested or app.btn_save_own.winfo_manager() or not app.btn_access.winfo_manager():
            raise ValueError("Viewer age denial must not lead to Studio.")
        reason = "Private video"
        app.btn_start.invoke()
        app.update()
        if requested or not app.btn_save_own.winfo_manager() or app.btn_upload.winfo_manager():
            raise ValueError("Expected an explicit Studio choice for a private upload.")
        app.btn_save_own.invoke()
        if requested != ["https://www.youtube.com/watch?v=abc_123-XYZ"]:
            raise ValueError("Wrong upload selected.")
        app.txt_urls.delete("1.0", "end")
        app.update()
        if app.btn_save_own.winfo_manager():
            raise ValueError("Stale Studio action.")
    finally:
        del app.call, app.browser_download
        app._clear_log()
        app._refresh_ready_state()


def check_account_settings(app, folder):
    """Exercise the Windows vault and the packaged session engine with synthetic input only."""
    import socket
    from tkinter import ttk
    from .account_ui import AccountPanel

    def save_flags(expected, changes):
        dialog = app.settings_window("YouTube")
        try:
            panel, = [w for w in children(dialog) if isinstance(w, AccountPanel)]
            if panel.profile != "work" or panel.permissions_dict() != expected:
                raise ValueError("Unexpected YouTube permissions on opening Settings.")
            if changes is None:
                return
            for key, value in changes.items():
                panel.flags[key].set(value)
            save, = [w for w in children(dialog) if isinstance(w, ttk.Button) and w.cget("text") == "Save"]
            save.invoke()
            if dialog.winfo_exists():
                raise ValueError("YouTube footer Save failed.")
        finally:
            if dialog.winfo_exists():
                dialog.destroy()

    accounts = app.service.accounts
    if accounts.store.home.resolve() != folder.resolve() or not app.load_profile("work"):
        raise ValueError("Expected a disposable work profile.")
    check_channel_identity(app, accounts)
    # The channel panel and link preferences must not grant media access.
    dialog = app.settings_window("YouTube")
    try:
        panel, = [w for w in children(dialog) if isinstance(w, AccountPanel)]
        if panel.channel_panel is None or panel.channel_panel.channel or panel.more.winfo_manager():
            raise ValueError("New profiles should start unlinked with advanced settings hidden.")
        panel.toggle_advanced()
        panel.browser.set("Chrome")
        buttons = {w.cget("text"): w for w in children(dialog) if isinstance(w, ttk.Button)}
        if "Continue with Google" not in buttons or "Export my private uploads…" in buttons:
            raise ValueError("Expected Chrome sign-in without a bulk export action.")
        if {"Open YouTube", "YouTube Studio", "Set up Google sign-in", "Open Firefox"}.intersection(buttons):
            raise ValueError("Unexpected sign-in shortcuts.")
        buttons["Save"].invoke()
        if dialog.winfo_exists():
            raise ValueError("Browser preference was not saved.")
    finally:
        if dialog.winfo_exists():
            dialog.destroy()
    current = accounts.details("work")
    if (current["method"] != "off" or current["browser"] != "Chrome" or current["can_use"]
            or app.youtube_browser != "Chrome" or not app.load_profile("default")
            or app.youtube_browser != "Automatic" or not app.load_profile("work")
            or app.youtube_browser != "Chrome"):
        raise ValueError("Browser preference leaked between profiles or granted download access.")
    revision = accounts.details("work")["account_revision"]
    request = accounts.execute("account_connect", dict(profile="work", account_revision=revision,
                                                      idempotency_key="package_smoke"), {"channel": "gui"})
    request_id = request["request_id"]
    empty = dict(cli=False, mcp=False, cli_disconnect=False, mcp_disconnect=False)
    draft = dict(empty, cli=True, cli_disconnect=True)
    save_flags(empty, draft)
    pending = accounts.details("work", request_id)
    if (pending["request_state"] != "pending" or pending["pending_permissions"] != draft
            or pending["can_use"] or any(pending[key] for key in draft)):
        raise ValueError("Saved request choices must remain pending without granting access.")
    save_flags(draft, None)
    fixture = folder / "synthetic.txt"
    fixture.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n"
                       ".youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n", "ascii")

    def offline(*args, **kwargs):
        raise RuntimeError("Unexpected network access in local account check.")

    connect = socket.socket.connect
    try:
        socket.socket.connect = offline
        accounts.approve("work", request_id, fixture, choice_revision=pending["choice_revision"], cli=True)
    finally:
        socket.socket.connect = connect
    expected = dict(empty, mcp=True, mcp_disconnect=True)
    save_flags(dict(empty, cli=True), expected)
    linked = accounts.details("work")
    if not linked["can_use"] or {key: linked[key] for key in expected} != expected:
        raise ValueError("Linked profile permissions did not persist.")
    save_flags(expected, None)
    instance = app._profile_instance
    if not app.load_profile("work"):
        raise ValueError("Could not reload the disposable linked profile.")
    dialog = app._delete_profile_dialog(None)
    if dialog is None or any(isinstance(w, ttk.Entry) for w in children(dialog)):
        raise ValueError("Profile deletion must require just one confirmation.")
    confirm, = [w for w in children(dialog) if isinstance(w, ttk.Button) and w.cget("text") == "Delete profile"]
    confirm.invoke()
    if (app.profile != "default" or "work" in app.store.read()[0]["profiles"]
            or instance in accounts.vault.read() or b'"work"' in (folder / "profiles.json.bak").read_bytes()):
        raise ValueError("A deleted linked profile or account survived confirmation.")
    if not app.load_profile("default") or accounts.details("default")["can_use"]:
        raise ValueError("Guest profile unexpectedly inherited account access.")


def run_checks() -> dict:
    if sys.platform not in {"win32", "darwin"} or not getattr(sys, "frozen", False):
        raise ValueError("The smoke check must run inside the frozen desktop application.")
    from yt_downloader import __version__
    from yt_downloader.app_paths import APP_DIR, DENO_EXE, FFMPEG_EXE, FFPROBE_EXE, get_yt_dlp
    from yt_downloader.branding import ASSETS_DIR, WINDOW_TITLE
    from yt_downloader.config import AppConfig
    from yt_downloader.download_service import DownloadService
    from yt_downloader.ui import App
    import yt_dlp_ejs

    bundle = Path(sys._MEIPASS).resolve()
    tool_root = APP_DIR.resolve() if sys.platform == "win32" else bundle
    versions = {}
    for tool in (DENO_EXE, FFMPEG_EXE, FFPROBE_EXE):
        if not tool.resolve().is_relative_to(tool_root) or not os.access(tool, os.X_OK):
            raise ValueError(f"Missing packaged tool: {tool}")
        result = subprocess.run([str(tool), "--version" if tool == DENO_EXE else "-version"],
                                check=True, capture_output=True, text=True, timeout=30)
        versions[tool.name] = result.stdout.splitlines()[0]
    subprocess.run([str(DENO_EXE), "eval", "if (1 + 1 !== 2) throw Error('runtime')"],
                   check=True, capture_output=True, timeout=30)
    ejs_scripts = list(Path(yt_dlp_ejs.__file__).parent.rglob("*.js"))
    if not ejs_scripts or not (ASSETS_DIR / "logo-48.png").is_file():
        raise ValueError("Bundled EJS scripts or application artwork are missing.")
    if APP_DIR.resolve().is_relative_to(bundle):
        raise ValueError("Writable application data must stay outside the application bundle.")
    with tempfile.TemporaryDirectory(prefix="yt-package-smoke-") as temporary:
        folder = Path(temporary)
        output = folder / "sample.mp4"
        # Synthetic video/audio exercise encoders, muxing and the bundled probe offline.
        subprocess.run([str(FFMPEG_EXE), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=64x64:r=5", "-f", "lavfi", "-i",
                        "anullsrc=r=8000:cl=mono", "-t", "0.4", "-c:v", "mpeg4",
                        "-c:a", "aac", str(output)], check=True, capture_output=True, timeout=45)
        probe = subprocess.run([str(FFPROBE_EXE), "-v", "error", "-show_streams", "-of", "json",
                                str(output)], check=True, capture_output=True, text=True, timeout=30)
        streams = json.loads(probe.stdout)["streams"]
        if {stream["codec_type"] for stream in streams} != {"audio", "video"}:
            raise ValueError("Bundled FFmpeg/FFprobe did not produce both media streams.")
        check_exports(output, folder)
        # Exercise the normal service, engine and MP3 postprocessor against a local HTTP origin.
        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        logs = queue.Queue()
        service = DownloadService(APP_DIR, logs)
        cfg = AppConfig(out_dir=str(folder / "downloads"), audio_only=True,
                        audio_label="Audio only (mp3 - requires ffmpeg)")
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(folder))) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                urls = [f"http://127.0.0.1:{server.server_port}/{output.name}"]
                first = service.run(cfg, urls)
                archive = Path(cfg.out_dir) / ".ytdlp_archive.txt"
                history = archive.read_bytes()
                repeat = service.run(cfg, urls)
            finally:
                server.shutdown()
                thread.join()
        if (first.status not in {"success", "warning"} or first.completed_media != 1 or first.errors
                or repeat.status not in {"success", "warning"} or repeat.completed_media or repeat.errors
                or not history or archive.read_bytes() != history):
            raise ValueError(f"Packaged download/archive check failed: {first}, {repeat}, {list(logs.queue)}")
        mp3, = Path(cfg.out_dir).rglob("*.mp3")
        probe = subprocess.run([str(FFPROBE_EXE), "-v", "error", "-show_streams", "-of", "json", str(mp3)],
                               check=True, capture_output=True, text=True, timeout=30)
        if [track["codec_name"] for track in json.loads(probe.stdout)["streams"]] != ["mp3"]:
            raise ValueError("The downloaded file did not contain an MP3 audio stream.")
        # A failed unattended acceptance run must never present a modal dialog.
        from tkinter import messagebox
        def unexpected_dialog(*args, **kwargs):
            raise RuntimeError("Unexpected modal dialog in unattended smoke test.")
        messagebox._show = unexpected_dialog
        app = App(config_path=folder / "settings.json", hidden=True)
        callback_errors = []
        app.report_callback_exception = lambda *error: callback_errors.append(str(error))
        try:
            app.update()
            if app.title() != WINDOW_TITLE or app.header_logo.width() != 48:
                raise ValueError("Packaged application branding did not initialize.")
            if app.profile_box.get() != "default" or app.display_name.get() != "default":
                raise ValueError("Unexpected built-in profile label.")
            if sys.platform == "win32":
                from . import google_channel
                accounts = app.service.accounts
                if (accounts.store.home.resolve() != folder.resolve() or accounts.vault.read()
                        or accounts.google_client() is None):
                    raise ValueError("An empty install must provide Google sign-in without local configuration.")
            saved_path = str(folder / "Saved output")
            app.var_out.set(saved_path)
            app.btn_save.invoke()
            stored = json.loads((folder / "profiles.json").read_bytes())
            if (stored["settings"]["output"] != saved_path or
                    stored["profiles"]["default"]["display_name"] != "default" or
                    "profile" in stored["profiles"]["default"]["settings"]):
                raise ValueError("Installed settings save failed.")
            app.var_out.set(str(folder / "Unsaved"))
            if not app.load_profile("default") or app.var_out.get() != saved_path:
                raise ValueError("Installed settings reload failed.")
            check_windows(App, app, folder, saved_path)
            if sys.platform == "win32":
                check_studio_offer(app)
                check_account_settings(app, folder)
                audience = google_channel.publisher_audience()
            app.after(500, app.quit)
            app.mainloop()
            if callback_errors:
                raise ValueError(f"Tk callback failed: {callback_errors}")
        finally:
            app.destroy()
    return {"ok": True, "version": __version__, "tools": versions,
            "yt_dlp": get_yt_dlp().version.__version__, "ejs_scripts": len(ejs_scripts),
            **({"google_audience": audience} if sys.platform == "win32" else {}),
            "checks": ["offline_video_only", "offline_multitrack", "bundled_tools", "deno_eval",
                       "offline_audio_video", "mp3_conversion", "download_archive_replay",
                       "full_tk_application", "gui_save_reload_default", "gui_independent_windows"]
                      + (["gui_pending_permissions", "gui_linked_permissions", "gui_guest_isolation",
                          "gui_channel_identity", "gui_browser_preferences", "gui_publisher_google_client",
                          "gui_google_loopback", "gui_google_refresh", "gui_delete_linked_profile",
                          "gui_studio_offer_offline"]
                         if sys.platform == "win32" else [])}


def main(report_path: str) -> int:
    try:
        report = run_checks()
    except Exception:
        report = {"ok": False, "error": traceback.format_exc()}
    Path(report_path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1
