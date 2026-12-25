"""Prepare native, version-checked tools for a macOS release on a Mac.

Intel archives were SHA-256 pinned from the provider's HTTPS downloads on
2026-10-22. Deno digests are the official GitHub release asset digests.
ARM FFmpeg uses the installed Homebrew 9.0.2 bottle; its dependent dylibs
must remain installed until PyInstaller finishes collecting them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DENO_VERSION = "2.9.8"
FFMPEG_VERSION = "9.0.2"
DENO = {
    "arm64": ("aarch64", "9f0bf660393da2eaff044cdc7444cb08c73f235849b61d224d825a194ce7c98e"),
    "x86_64": ("x86_64", "4b2f5edd2639b7470f034238b321d7002d8dfb4726d8558f52c17afac370eb2c"),
}
INTEL_FFMPEG = {
    "ffmpeg": "4acc0be580f9b2788029eb7bd4d645ff87968911b0a62aeeb3940d42d54558d5",
    "ffprobe": "24a9c968cd4da72d99c7245e914b921815835eb6dff01d99868031aebaf1d439",
}


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "YTDownloader-release"})
    with urllib.request.urlopen(request, timeout=120) as response, destination.open("wb") as stream:
        shutil.copyfileobj(response, stream)


def fetch_binary(url: str, expected_hash: str, name: str, output: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="ytd-macos-tool-") as temporary:
        archive = Path(temporary) / "tool.zip"
        download(url, archive)
        actual = sha256(archive)
        if actual != expected_hash:
            raise RuntimeError(f"SHA-256 mismatch for {url}: {actual}")
        with zipfile.ZipFile(archive) as zipped:
            # Copy only the expected executable; never extract arbitrary archive paths.
            with zipped.open(name) as source, (output / name).open("wb") as target:
                shutil.copyfileobj(source, target)
        (output / name).chmod(0o755)
    return {"tool": name, "url": url, "archive_sha256": actual}


def copy_homebrew_licenses(formula: str, prefix: Path, output: Path) -> list[str]:
    copied = []
    candidates = list(prefix.iterdir())
    for directory in (prefix / "share/doc", prefix / "share/licenses"):
        if directory.is_dir():
            candidates.extend(directory.rglob("*"))
    for path in sorted(set(candidates)):
        if not path.is_file() or not any(word in path.name.lower() for word in
                                        ("license", "copying", "copyright", "notice")):
            continue
        relative = Path("licenses/homebrew") / formula.replace("/", "_") / path.relative_to(prefix)
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied.append(relative.as_posix())
    return copied


def prepare(arch: str, output: Path) -> dict:
    if platform.system() != "Darwin":
        raise RuntimeError("Native macOS tools must be prepared on macOS.")
    if platform.machine() != arch:
        raise RuntimeError(f"Run on native {arch} macOS, not {platform.machine()}.")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise RuntimeError(f"Output must be a new or empty directory: {output}")
    output.mkdir(parents=True, exist_ok=True)
    licenses = output / "licenses"
    licenses.mkdir()
    for filename in ("Deno-LICENSE.md", "FFmpeg-LICENSE.txt"):
        shutil.copy2(ROOT / "buildcore/provenance/vendor" / filename, licenses / filename)
    deno_arch, deno_hash = DENO[arch]
    artifacts = [fetch_binary(
        f"https://github.com/denoland/deno/releases/download/v{DENO_VERSION}/deno-{deno_arch}-apple-darwin.zip",
        deno_hash, "deno", output)]
    metadata = {
        "platform": f"macOS {arch}", "artifacts": artifacts,
        "sources": {
            "Deno": f"https://github.com/denoland/deno/tree/v{DENO_VERSION}",
            "FFmpeg": f"https://ffmpeg.org/releases/ffmpeg-{FFMPEG_VERSION}.tar.xz",
        },
    }
    if arch == "x86_64":
        for name, digest in INTEL_FFMPEG.items():
            artifacts.append(fetch_binary(
                f"https://evermeet.cx/ffmpeg/{name}-{FFMPEG_VERSION}.zip", digest, name, output))
            with urllib.request.urlopen(
                f"https://evermeet.cx/ffmpeg/info/{name}/{FFMPEG_VERSION}", timeout=60
            ) as response:
                provider = json.load(response)
            if provider.get("version") != FFMPEG_VERSION or provider.get("name") != name:
                raise RuntimeError(f"Unexpected Evermeet metadata for {name}")
            metadata[f"{name}_provider_metadata"] = provider
        metadata["ffmpeg_provider"] = "https://evermeet.cx/ffmpeg/"
        metadata["archive_pin_provenance"] = "SHA-256 of HTTPS provider downloads, checked 2026-10-22"
    else:
        prefix = Path(run("brew", "--prefix", "ffmpeg"))
        for name in ("ffmpeg", "ffprobe"):
            shutil.copy2(prefix / "bin" / name, output / name)
        formulas = ["ffmpeg", *run("brew", "deps", "--installed", "ffmpeg").splitlines()]
        metadata["homebrew"] = json.loads(run("brew", "info", "--json=v2", "--installed", *formulas))
        metadata["homebrew_license_files"] = []
        for formula in formulas:
            formula_prefix = Path(run("brew", "--prefix", formula))
            metadata["homebrew_license_files"].extend(copy_homebrew_licenses(formula, formula_prefix, output))
        metadata["ffmpeg_provider"] = "https://formulae.brew.sh/formula/ffmpeg"
    metadata["binaries"] = []
    for name, version in (("deno", DENO_VERSION), ("ffmpeg", FFMPEG_VERSION), ("ffprobe", FFMPEG_VERSION)):
        path = output / name
        architectures = run("lipo", "-archs", str(path)).split()
        if arch not in architectures:
            raise RuntimeError(f"Wrong architecture for {name}: {architectures}")
        version_output = run(str(path), "--version" if name == "deno" else "-version")
        fields = version_output.splitlines()[0].split()
        actual_version = fields[1] if name == "deno" else fields[2]
        expected_build = f"{version}-tessus" if arch == "x86_64" and name != "deno" else version
        if actual_version != expected_build:
            raise RuntimeError(f"Expected {name} {expected_build}, found {actual_version}")
        metadata["binaries"].append({
            "name": name, "version": version, "build_version": actual_version, "architectures": architectures,
            "sha256": sha256(path), "version_output": version_output,
        })
    run(str(output / "deno"), "eval", "if (1 + 1 !== 2) Deno.exit(1)")
    metadata["ffmpeg_license_output"] = run(str(output / "ffmpeg"), "-L")
    (output / "tools.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", required=True, choices=tuple(DENO))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        prepare(args.arch, args.output.resolve())
    except (OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"macOS tool preparation failed: {exc}\n")
    print(f"Prepared verified {args.arch} macOS tools: {args.output}")


if __name__ == "__main__":
    main()
