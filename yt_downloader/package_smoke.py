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
            app.after(500, app.quit)
            app.mainloop()
            if callback_errors:
                raise ValueError(f"Tk callback failed: {callback_errors}")
        finally:
            app.destroy()
    return {"ok": True, "version": __version__, "tools": versions,
            "yt_dlp": get_yt_dlp().version.__version__, "ejs_scripts": len(ejs_scripts),
            "checks": ["offline_video_only", "offline_multitrack", "bundled_tools", "deno_eval",
                       "offline_audio_video", "mp3_conversion", "download_archive_replay",
                       "full_tk_application", "gui_save_reload_default", "gui_independent_windows"]}


def main(report_path: str) -> int:
    try:
        report = run_checks()
    except Exception:
        report = {"ok": False, "error": traceback.format_exc()}
    Path(report_path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1
