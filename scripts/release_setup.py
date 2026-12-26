"""Produce a one-click, signed front end for exactly the already-tested release ZIP."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from scripts.release_archive import sha256
from scripts.windows_smoke import _environment, _cli

ROOT = Path(__file__).resolve().parents[1]
SETUP = "YouTube-Downloader-Setup.exe"
GUIDES = ("docs/AGENT_INTEGRATION.md", "docs/AGENT_INTEGRATION_HU.md", "examples/agent-stdio.json",
          "docs/USER_GUIDE.md", "docs/USER_GUIDE_HU.md",
          "docs/AI_COMMAND.md", "docs/TECHNICAL_GUIDE.md",
          "examples/client_example.py", "examples/ClientExample.cs", "support/install.ps1", "support/shortcuts.ps1")


def compile_setup(exe, archive, version, digest):
    if (not re.fullmatch(r"\d+\.\d+\.\d+", version) or
            not re.fullmatch(r"[a-f0-9]{64}", digest) or archive.stem != f"YouTube-Downloader-v{version}-win64"):
        raise ValueError("Invalid installer identity.")
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    assets = ROOT / "yt_downloader/assets"
    with tempfile.TemporaryDirectory() as work:
        payload = Path(work) / "Payload.cs"
        payload.write_text('internal static class Payload {\n'
                           f' internal const string Version="{version}", Hash="{digest}", Folder="{archive.stem}";\n'
                           '}\n', encoding="ascii")
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                        "/reference:System.IO.Compression.dll", "/reference:System.Windows.Forms.dll",
                        "/reference:System.Drawing.dll", f"/win32icon:{assets / 'app.ico'}",
                        f"/resource:{archive},payload.zip", f"/resource:{assets / 'logo-256.png'},logo.png",
                        "/out:" + str(exe), str(ROOT / "buildcore/Setup.cs"), str(payload)],
                       check=True, timeout=180, cwd=work)


def verify_setup_install(exe, folder, version, audience):
    with tempfile.TemporaryDirectory(prefix="yt setup check ") as tmp:
        work = Path(tmp)
        local = work / "user's data"
        local.mkdir()
        target = local / "YTDownloader"
        env = _environment(work, local)
        launch = [str(exe), "--quiet", "--no-shortcuts"]
        subprocess.run(launch, cwd=work, env=env, check=True, timeout=180)
        installed = target / "YTDownloader.exe"
        if sha256(installed) != sha256(folder / "app" / installed.name):
            raise ValueError("Setup installed a different application.")
        if _cli(installed, env, work, "--version")["version"] != version:
            raise ValueError("Setup version mismatch.")
        # Test the signed EXE's own payload with a new Windows-local app home.
        # Never provision the client from the developer's machine.
        report_path = work / "fresh-install.json"
        result = subprocess.run([str(installed), "--smoke-test", str(report_path)],
                                cwd=work, env=env, timeout=300, capture_output=True)
        report = json.loads(report_path.read_bytes()) if report_path.exists() else {}
        required = {"gui_publisher_google_client", "gui_google_loopback", "gui_google_refresh", "gui_delete_linked_profile"}
        if (result.returncode or report.get("ok") is not True or report.get("version") != version
                or report.get("google_audience") != audience or not required.issubset(report.get("checks", []))):
            raise ValueError("Fresh setup failed the embedded client or offline Google sign-in test.")
        for name in GUIDES:
            source = name.removeprefix("support/")
            if sha256(target / name) != sha256(folder / source):
                raise ValueError(f"Incorrect setup resource: {name}")
        marker = target / ".installation-id"
        settings = target / "vod_downloader.config.json"
        settings.write_bytes(settings.read_bytes() + b"\n")
        video = target / "downloads/sample.mp4"
        video.parent.mkdir(exist_ok=True)
        video.write_bytes(b"existing test media")
        listing = _cli(installed, env, work, "profiles", "list")["data"]
        _cli(installed, env, work, "profiles", "create", "local-test", "--revision", listing["revision"])
        _cli(installed, env, work, "account", "status", "--profile", "local-test")
        private = (target / "profiles.json", target / "vault/bindings.dat")
        before = {path:path.read_bytes() for path in (settings, video, marker, *private)}
        subprocess.run(launch, cwd=work, env=env, check=True, timeout=180)
        if any(path.read_bytes() != content for path, content in before.items()):
            raise ValueError("Setup repair did not preserve the existing profile.")
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(target / "support/install.ps1"), "-Mode", "Uninstall", "-SkipShortcuts"],
                       check=True, env=env, cwd=work, timeout=120)
        if any((target / name).exists() for name in (*GUIDES, "YTDownloader.exe", marker.name, *private)):
            raise ValueError("Incomplete removal from installed maintenance files.")
        if any(path.read_bytes() != before[path] for path in (settings, video)):
            raise ValueError("User data lost during setup removal.")
        return ["fresh_install", "installed_version", "fresh_google_signin_offline", "agent_guides",
                "repair", "local_uninstall", "profiles_removed", "media_preserved"]


def checksum(path):
    return f"{sha256(path)}  {path.name}\n"


def distribution(directory, version):
    return directory / f"YouTube-Downloader-v{version}-Setup.zip"


def check_signature(sig, fingerprint, exe_hash):
    if (sig.get("Thumbprint") != fingerprint or sig.get("FileSha256") != exe_hash or
            sig.get("Subject") != "CN=Xefande" or sig.get("DigestAlgorithm") != "SHA256" or
            sig.get("FileDigestVerified") is not True or sig.get("CmsSignatureVerified") is not True):
        raise ValueError("Invalid setup signature evidence.")


def build_setup(folder, archive, meta, sign, signtool, timestamp):
    directory = folder.parent / "Setup"
    directory.mkdir()
    version = meta["version"]
    fingerprint = meta["signing"]["certificate_thumbprint"]
    exe = directory / SETUP
    digest = sha256(archive)
    compile_setup(exe, archive, version, digest)
    signature = sign("SignSetup", directory, fingerprint, signtool, timestamp)
    check_signature(signature, fingerprint, sha256(exe))
    checks = verify_setup_install(exe, folder, version, meta["google_audience"])
    single = distribution(directory, version)
    with zipfile.ZipFile(single, "x", compression=zipfile.ZIP_STORED) as out:
        out.write(exe, SETUP)
    for path in (exe, single):
        path.with_name(path.name + ".sha256").write_text(checksum(path), encoding="ascii")
    report = dict(version=version, source_commit=meta["source_commit"], payload_sha256=digest,
                  google_audience=meta["google_audience"],
                  exe_sha256=sha256(exe), zip_sha256=sha256(single), signature=signature, checks=checks)
    (directory / "setup.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def validate_setup(folder, meta, sign):
    directory = folder.parent / "Setup"
    exe = directory / SETUP
    single = distribution(directory, meta["version"])
    report = json.loads((directory / "setup.json").read_bytes())
    for path in (exe, single):
        if path.with_name(path.name + ".sha256").read_text(encoding="ascii") != checksum(path):
            raise ValueError(f"Setup checksum mismatch: {path.name}")
    digest = sha256(exe)
    if (report.get("version") != meta["version"] or report.get("source_commit") != meta["source_commit"]
            or report.get("payload_sha256") != sha256(folder.parent / (folder.name + ".zip"))
            or report.get("exe_sha256") != digest or report.get("zip_sha256") != sha256(single)
            or report.get("google_audience") != meta["google_audience"]
            or report.get("checks") != ["fresh_install", "installed_version", "fresh_google_signin_offline", "agent_guides", "repair",
                                       "local_uninstall", "profiles_removed", "media_preserved"]):
        raise ValueError("Setup does not match the tested release.")
    fingerprint = meta["signing"]["certificate_thumbprint"]
    check_signature(report["signature"], fingerprint, digest)
    check_signature(sign("VerifySetup", directory, fingerprint), fingerprint, digest)
    with zipfile.ZipFile(single) as archive:
        if archive.namelist() != [SETUP]:
            raise ValueError("The user ZIP must contain a single setup EXE.")
        with archive.open(SETUP) as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                raise ValueError("Setup ZIP does not contain the signed installer.")
    print(f"Verified one-file setup, ZIP and isolated install: {exe}")
