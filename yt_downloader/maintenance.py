
'''Windows tool inventory and verified immutable generations.'''
from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

from . import __version__, app_paths as paths
from .contracts import AppError
from .tool_access import ToolsBusy, tool_access
from .update_sources import published_component, verify_source
from .updater import _safe_extract_all

TTL = 900
DOWNLOAD_HOSTS = {"engine": {"files.pythonhosted.org"}, "deno": {"github.com", "release-assets.githubusercontent.com"},
                  "ffmpeg": {"www.gyan.dev", "github.com", "release-assets.githubusercontent.com"}}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def dependencies():
    local = Path(__file__).with_name("api_v1") / "bundled-runtime.json"
    if not local.exists() and not getattr(sys, "frozen", False):
        local = Path(__file__).resolve().parents[1] / "buildcore" / "provenance" / "runtime-dependencies.json"
    return {canonicalize_name(p["name"]): p["version"] for p in json.loads(local.read_bytes())["packages"]}


def validate_wheel(meta, versions):
    runtime = ".".join(str(n) for n in sys.version_info[:3])
    if meta.get("Requires-Python") and not SpecifierSet(meta["Requires-Python"]).contains(runtime):
        raise ValueError("Unsupported Python runtime.")
    ejs_pinned = False
    if Version(meta["Version"]) != Version(versions[canonicalize_name(meta["Name"])]):
        raise ValueError("Invalid wheel version.")
    for raw in meta.get_all("Requires-Dist", []):
        req = Requirement(raw)
        if req.marker and not any(req.marker.evaluate({"extra": extra}) for extra in ("", "default")):
            continue
        name = canonicalize_name(req.name)
        if name == "yt-dlp-ejs":
            ejs_pinned = any(pin.operator == "==" and pin.version == versions[name] for pin in req.specifier)
        if req.url or name not in versions or Version(versions[name]) not in req.specifier:
            raise ValueError("Unmet engine dependency.")
    if canonicalize_name(meta["Name"]) == "yt-dlp" and not ejs_pinned:
        raise ValueError("Wheel does not specify the verified EJS pair.")


def archive_entries(archive):
    seen = set()
    expanded = 0
    for entry in archive.infolist():
        name = entry.filename.rstrip("/")
        parts = name.split("/")
        if (not name or name.casefold() in seen or len(parts) > 24 or "\\" in name
                or any(not part or part.endswith((" ", ".")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
                       or re.match(r"^(?:com\d|lpt\d|con|aux|nul|prn)(\.|$)", part, re.I) for part in parts)
                or stat.S_ISLNK(entry.external_attr >> 16) or name.endswith((".pyc", ".pyd", ".pth"))):
            raise ValueError("Invalid tool archive entry.")
        seen.add(name.casefold())
        expanded += entry.file_size
        if expanded > 1_500_000_000 or len(seen) > 20000:
            raise ValueError("Tool archive too large.")
        yield entry


def stage_engine(bundles, folder, package):
    versions = dependencies()
    versions.update({"yt-dlp": package["version"], "yt-dlp-ejs": package["ejs"]})
    if len(bundles) != 2 or {f["package"] for f in package["files"]} != {"yt-dlp", "yt-dlp-ejs"}:
        raise ValueError("Require one verified engine/EJS pair.")
    for wheel, artifact in zip(bundles, package["files"]):
        dist = artifact["package"]
        module = dist.replace("-", "_")
        with zipfile.ZipFile(wheel) as z:
            members = list(archive_entries(z))
            metadata, = [e for e in members if e.filename.endswith(".dist-info/METADATA")]
            parent = PurePosixPath(metadata.filename).parent.name
            if (not re.fullmatch(re.escape(module) + r"-[0-9.]+\.dist-info", parent) or
                    any(e.filename.split("/")[0] not in (module, parent, parent.removesuffix(".dist-info") + ".data")
                        for e in members)):
                raise ValueError("Wrong wheel package.")
            headers = BytesParser().parsebytes(z.read(metadata))
            if canonicalize_name(headers["Name"]) != dist:
                raise ValueError("Wheel name mismatch.")
            validate_wheel(headers, versions)
            _safe_extract_all(z, folder)
        if not (folder / module / "__init__.py").is_file():
            raise ValueError("Incomplete wheel.")


def stage_native(family, archive, folder):
    names = paths.FAMILIES[family]
    with zipfile.ZipFile(archive) as z:
        entries = list(archive_entries(z))
        roots = set()
        for filename in names:
            entry, = [e for e in entries if PurePosixPath(e.filename).name.casefold() == filename]
            roots.add(str(PurePosixPath(entry.filename).parent))
            with z.open(entry) as src, (folder / filename).open("xb") as dst:
                shutil.copyfileobj(src, dst)
            if not entry.file_size:
                raise ValueError("Empty native binary.")
        if len(roots) != 1:
            raise ValueError("Mixed native families.")


def native_call(path, *args):
    env = dict(os.environ, DENO_NO_UPDATE_CHECK="1", DENO_NO_PROMPT="1", AV_LOG_FORCE_NOCOLOR="1")
    run = subprocess.run([str(path), *args], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                         timeout=30, check=True, creationflags=NO_WINDOW, cwd=path.parent)
    return run.stdout.decode("utf8", "replace")


def native_smoke(folder, family, version):
    for filename in paths.FAMILIES[family]:
        exe = folder / filename
        if not exe.is_file() or exe.resolve() != exe:
            raise ValueError("Incomplete native tool family.")
        name = exe.stem
        line = native_call(exe, "--version" if name == "deno" else "-version").splitlines()[0]
        if not re.match(rf"^{name} {'version ' if name != 'deno' else ''}{re.escape(version)}(?:[- ]|$)", line):
            raise ValueError("Tool release version mismatch.")
    if family == "deno":
        native_call(folder / "deno.exe", "eval", "if (2 + 2 !== 4) throw Error()")
        return
    with tempfile.TemporaryDirectory() as work:
        clip = str(Path(work) / "smoke.mp4")
        native_call(folder / "ffmpeg.exe", "-nostdin", "-v", "error", "-n", "-f", "lavfi", "-i",
                    "color=size=64x48:duration=0.15", "-c:v", "libx264", clip)
        info = json.loads(native_call(folder / "ffprobe.exe", "-v", "error", "-of", "json", "-show_streams", clip))
        stream, = info["streams"]
        if (stream["width"], stream["height"], stream["codec_name"]) != (64, 48, "h264"):
            raise ValueError("FFmpeg round trip failed.")


def test_runtime(directory, version, ejs):
    # A short-lived worker talks only to its own loopback server by hostname.
    module = paths.use_verified_engine(directory)
    import yt_dlp_ejs
    from yt_dlp_ejs.yt import solver
    if Version(module.version.__version__) != Version(version) or Version(str(yt_dlp_ejs.version)) != Version(ejs):
        raise ValueError("Incompatible engine or EJS.")
    if not solver.core().strip() or not solver.lib().strip():
        raise ValueError("The engine pair has no local EJS scripts.")

    # Require the same guarded transport used by the linked-profile worker before activation.
    from .media_probe import session_downloader
    linked_engine = session_downloader(module, lambda: None)
    with linked_engine(dict(quiet=True, cachedir=False, proxy="", remote_components=set())) as ydl:
        handlers = ydl._request_director.handlers
        if set(handlers) != {"Linked"}:
            raise ValueError("Incompatible linked-session transport.")
        instance = handlers["Linked"]._get_instance(cookiejar=ydl.cookiejar, legacy_ssl_support=None)
        if instance.trust_env or not callable(instance.send):
            raise ValueError("Incompatible linked-session client.")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/check":
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs=dict(poll_interval=.05), daemon=True)
        thread.start()
        try:
            url = f"http://localhost:{server.server_port}/check"
            for linked in (False, True, False):
                params = dict(quiet=True, no_warnings=True, cachedir=False, proxy="", remote_components=set(),
                              js_runtimes={}, socket_timeout=5)
                if linked:
                    params["cookiefile"] = io.StringIO(
                        "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tYT_151_TEST\tfixture\n")
                with module.YoutubeDL(params) as ydl:
                    if len(ydl.cookiejar) != int(linked):
                        raise ValueError("Session isolation failed.")
                    with ydl.urlopen(url) as response:
                        if response.read(3) != b"ok":
                            raise ValueError("Hostname probe failed.")
        finally:
            server.shutdown()
            thread.join(2)


def smoke_main():
    try:
        # Pipes are inherited from the updater. No caller-supplied scripts, URLs or output paths.
        req = json.loads(sys.stdin.buffer.readline(4096))
        directory = None
        if req.get("generation"):
            ident = req["generation"]
            if not re.fullmatch("[a-f0-9]{32}", ident):
                return 1
            directory = paths.safe_path(paths.APP_DIR, paths.APP_DIR / paths.TOOLS_DIR / ident)
            if not directory.is_dir() or paths.sha256(directory / "yt_dlp" / "__init__.py") != req["entrypoint"]:
                return 1
        test_runtime(directory, req["version"], req["ejs"])
        return 0
    except Exception:
        return 1


def smoke(family, directory, version, ejs=None):
    if family != "engine":
        native_smoke(directory, family, version)
        return
    cmd = [sys.executable]
    if not getattr(sys, "frozen", False):
        cmd.extend(["-B", str(Path(__file__).resolve().parents[1] / "vod_downloader.py")])
    data = dict(generation=directory.name if directory else None, version=version,
                ejs=ejs or dependencies()["yt-dlp-ejs"],
                entrypoint=paths.sha256(directory / "yt_dlp" / "__init__.py") if directory else None)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1", PYTHONDONTWRITEBYTECODE="1")
    subprocess.run([*cmd, "--tool-smoke"], env=env, input=(json.dumps(data) + "\n").encode(),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60, creationflags=NO_WINDOW)


def selected(args):
    component = args.get("component", "all")
    if component not in (*paths.FAMILIES, "all"):
        raise AppError("INVALID_REQUEST")
    return [k for k in paths.FAMILIES if component in (k, "all")]


def active(family, *, activating=False):
    directory, version, origin = paths.resolve_component(paths.APP_DIR, family, activating=activating)
    ejs = None
    if family == "engine":
        ejs = (paths.state_at(paths.APP_DIR)[family]["ejs"] if origin == "verified"
               else dependencies()["yt-dlp-ejs"])
    smoke(family, directory, version, ejs)
    return version + (f" + EJS {ejs}" if ejs else ""), origin


def inventory(names):
    result = []
    for name in names:
        try:
            version, origin = active(name)
            item = dict(name=name, installed=version, origin=origin, verified=True)
        except Exception:
            item = dict(name=name, installed=None, origin="blocked", verified=False)
        if name == "engine":
            item["legacy_override_preserved"] = (paths.APP_DIR / "_pydeps").exists()
        result.append(item)
    return result


@contextmanager
def lease(exclusive):
    try:
        with tool_access(paths.APP_DIR, exclusive=exclusive):
            yield
    except ToolsBusy:
        raise AppError("TOOLS_BUSY") from None


def doctor(args, home):
    with lease(False):
        checks = [dict(name=t["name"], state="ready" if t["verified"] else "needs_repair",
                       action=None if t["verified"] else "Use Update tools to repair the component.")
                  for t in inventory(paths.FAMILIES)]
    output = Path(args.get("output") or home)
    try:
        while not output.exists() and output.parent != output:
            output = output.parent
        writable = output.is_dir() and os.access(output, os.W_OK)
    except OSError:
        writable = False
    checks.append(dict(name="output", state="ready" if writable else "unwritable",
                       action=None if writable else "Choose a writable output directory."))
    return dict(app_version=__version__, platform=sys.platform,
                ready=all(t["state"] == "ready" for t in checks), checks=checks)


def atomic(path, value):
    paths.safe_path(path.parent, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", delete=False, dir=path.parent) as fp:
        fp.write(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
        fp.flush()
        os.fsync(fp.fileno())
    try:
        os.replace(fp.name, path)
    finally:
        Path(fp.name).unlink(missing_ok=True)


def plan_file(home, token):
    if not re.fullmatch("plan_[A-Za-z0-9_-]{6,80}", token):
        raise AppError("CONFLICT")
    return paths.safe_path(home, home / "tool-plans" / (token + ".json"))


def snapshot(names):
    state = paths.state_at(paths.APP_DIR)
    return dict(platform=sys.platform, release=__version__, app=str(paths.APP_DIR.resolve()),
                components={family: state.get(family) for family in names})


def remote(name):
    try:
        return published_component(name)
    except OSError:
        raise AppError("NETWORK", "Unable to contact the approved tool publisher.", retryable=True) from None
    except Exception:
        raise AppError("UPDATE_FAILED", "Invalid publisher response or incompatible tool release.") from None


def version_of(package):
    return package["version"] + (" + EJS " + package["ejs"] if package.get("ejs") else "")


def status(args, home):
    names = selected(args)
    check_remote = bool(args.get("check"))
    with lease(False):
        components = inventory(names)
        answer = dict(checked_remote=check_remote, components=components, plan_id=None, expires_at=None)
        if not check_remote:
            return answer
        try:
            state = snapshot(names)
        except (ValueError, KeyError, TypeError, OSError):
            raise AppError("CONFIG_ERROR", "Repair the local tool inventory.") from None
        pinned = {}
        for component in components:
            name = component["name"]
            if sys.platform != "win32" and name != "engine":
                raise AppError("FORMAT_UNAVAILABLE", "Native updates require Windows x64.")
            pinned[name] = remote(name)
            component["available"] = version_of(pinned[name])
        token = "plan_" + uuid.uuid4().hex
        expiry = int(time.time()) + TTL
        atomic(plan_file(Path(home), token), dict(state=state, sources=pinned, expires=expiry))
        answer.update(plan_id=token, expires_at=datetime.fromtimestamp(expiry, timezone.utc).isoformat().replace("+00:00", "Z"))
        return answer


def require_plan(home, args, names):
    token = args.get("plan_id")
    if not token:
        return {}
    try:
        plan = json.loads(plan_file(Path(home), token).read_bytes())
        if plan["state"] != snapshot(names) or not time.time() < plan["expires"] <= time.time() + TTL:
            raise ValueError
        if set(plan["sources"]) != set(names):
            raise ValueError
        return plan["sources"]
    except (OSError, KeyError, ValueError, TypeError):
        raise AppError("CONFLICT", "The update plan is stale or covers a different tool set.") from None


def download(family, artifact, root, check):
    url = artifact["url"]
    verify_source(url, DOWNLOAD_HOSTS[family])
    filename = artifact["filename"]
    if not re.fullmatch(r"[a-zA-Z0-9._+-]+\.(?:whl|zip)", filename):
        raise ValueError("Invalid artifact name.")
    dest = root / filename
    request = urllib.request.Request(url, headers={"User-Agent": "YTDownloader"})
    check()
    with urllib.request.urlopen(request, timeout=30) as resp, dest.open("xb") as file:
        verify_source(resp.geturl(), DOWNLOAD_HOSTS[family])
        while chunk := resp.read(256 * 1024):
            check()
            file.write(chunk)
            if file.tell() > 512 * 1024 * 1024:
                raise ValueError("Unexpected tool size.")
        if int(resp.headers.get("Content-Length", file.tell())) != file.tell() or not file.tell():
            raise ValueError("Incomplete artifact.")
    if paths.sha256(dest) != artifact["sha256"]:
        raise ValueError("Publisher digest mismatch.")
    return dest


def prepare(family, package, store, check):
    stage = store / uuid.uuid4().hex
    stage.mkdir()
    try:
        with tempfile.TemporaryDirectory(dir=store) as tmp:
            files = [download(family, f, Path(tmp), check) for f in package["files"]]
            if family == "engine":
                stage_engine(files, stage, package)
            else:
                archive, = files
                stage_native(family, archive, stage)
        check()
        hashes = paths.generation_files(stage)
        smoke(family, stage, package["version"], package.get("ejs"))
        if hashes != paths.generation_files(stage):
            raise ValueError("Staged content changed during verification.")
        return dict(version=package["version"], ejs=package.get("ejs"), generation=stage.name, files=hashes,
                    sources=[entry["sha256"] for entry in package["files"]])
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def recover(store):
    journal = paths.safe_path(store, store / "pending.json")
    if not journal.exists():
        return
    tx = json.loads(journal.read_bytes())
    # Only complete family switches exist on disk. A crash before commit always restores the prior pointer.
    state = paths.state_at(paths.APP_DIR)
    if state not in (tx["before"], tx["after"]):
        raise AppError("CONFLICT", "Unexpected active generation during recovery.")
    atomic(store / "active.json", tx["before"])
    active(tx["family"], activating=True)
    journal.unlink()


def activate(family, package, node, before, state, store, check):
    updated = {**state, family: node}
    journal = store / "pending.json"
    atomic(journal, dict(family=family, before=state, after=updated))
    try:
        check()
        if paths.state_at(paths.APP_DIR) != state:
            raise AppError("CONFLICT")
        atomic(store / "active.json", updated)
        check()
        version, source = active(family, activating=True)
        if version != version_of(package) or source != "verified":
            raise ValueError("Post-activation verification failed.")
        journal.unlink()
        return dict(name=family, before=before, after=version, status="updated", verified=True,
                    restart_required=False, error=None)
    except Exception as exc:
        # Keep the inspected generation and its predecessor. Undo only this worker's own pointer.
        try:
            recover(store)
        except Exception:
            raise AppError("UPDATE_FAILED", "Automatic recovery failed. Repair this component.") from None
        if isinstance(exc, AppError):
            raise
        return dict(name=family, before=before, after=before, status="rolled_back", verified=False,
                    restart_required=False, error=AppError("UPDATE_FAILED", "Previous component restored.").as_dict())


def update(args, home, check):
    names = selected(args)
    results = []
    check()
    with lease(True):
        store = paths.safe_path(paths.APP_DIR, paths.APP_DIR / paths.TOOLS_DIR)
        store.mkdir(exist_ok=True)
        recover(store)
        expected = require_plan(home, args, names)
        releases = {}
        failures = {}
        for name in names:
            check()
            try:
                if sys.platform != "win32" and name != "engine":
                    raise AppError("FORMAT_UNAVAILABLE")
                releases[name] = remote(name)
                if expected and expected[name] != releases[name]:
                    raise AppError("CONFLICT", "Publisher changed. Run tools check again.")
            except AppError as exc:
                if exc.code in ("CONFLICT", "CANCELLED"):
                    raise
                failures[name] = exc
        for status_row in inventory(names):
            check()
            name, before = status_row["name"], status_row["installed"]
            try:
                if name in failures:
                    raise failures[name]
                package = releases[name]
                state = paths.state_at(paths.APP_DIR)
                current = state.get(name) if status_row["origin"] == "verified" else None
                signatures = [a["sha256"] for a in package["files"]]
                if before == version_of(package) and same_release(current, name, signatures):
                    results.append(dict(name=name, before=before, after=before, status="unchanged", verified=True,
                                        restart_required=False, error=None))
                    continue
                if before and Version(package["version"]) < Version(before.split()[0]):
                    raise AppError("UPDATE_FAILED", "Publisher version is older than the installed release.")
                node = prepare(name, package, store, check)
                result = activate(name, package, node, before, state, store, check)
                results.append(result)
            except Exception as exc:
                if isinstance(exc, AppError) and exc.code in ("CONFLICT", "CANCELLED", "TOOLS_BUSY"):
                    raise
                err = exc if isinstance(exc, AppError) else AppError("UPDATE_FAILED", "Component validation failed.")
                results.append(dict(name=name, before=before, after=before, status="failed", verified=False,
                                    restart_required=False, error=err.as_dict()))
    return results


def same_release(current, name, signatures):
    if current:
        return current["sources"] == signatures
    if name == "engine":
        deps = Path(__file__).with_name("api_v1") / "bundled-runtime.json"
        if not deps.exists() and not getattr(sys, "frozen", False):
            deps = Path(__file__).resolve().parents[1] / "buildcore" / "provenance" / "runtime-dependencies.json"
        pins = {canonicalize_name(p["name"]): p["sha256"] for p in json.loads(deps.read_bytes())["packages"]}
        return signatures == [pins["yt-dlp"], pins["yt-dlp-ejs"]]
    label = "Deno" if name == "deno" else "FFmpeg"
    return any(t["tool"] == label and [t["sha256"]] == signatures for t in paths.published_tools()["artifacts"])
