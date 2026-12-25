"""Windows release inventory, archive verification and same-volume publication."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def files_in(folder: Path) -> list[Path]:
    return sorted((p for p in folder.rglob("*") if p.is_file()), key=lambda p: p.relative_to(folder).as_posix())


def manifest_entries(folder: Path) -> dict:
    return {
        p.relative_to(folder).as_posix(): {"sha256": sha256(p), "size": p.stat().st_size}
        for p in files_in(folder) if p not in (folder / "release.json", folder / "SHA256SUMS.txt")
    }


def checksum_list(folder: Path, entries: dict) -> str:
    hashes = {name: entry["sha256"] for name, entry in entries.items()}
    hashes["release.json"] = sha256(folder / "release.json")
    return "".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items()))


def write_manifest(folder: Path, metadata: dict) -> None:
    entries = manifest_entries(folder)
    manifest = {**metadata, "files": entries}
    (folder / "release.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (folder / "SHA256SUMS.txt").write_text(checksum_list(folder, entries), encoding="utf-8")


def verify_inventory(folder: Path, metadata: dict) -> None:
    entries = manifest_entries(folder)
    if metadata.get("files") != entries:
        raise ValueError("Release manifest file hashes, sizes or inventory do not match.")
    if (folder / "SHA256SUMS.txt").read_text(encoding="utf-8") != checksum_list(folder, entries):
        raise ValueError("Release checksum manifest does not match.")


def verify_archive(folder: Path) -> None:
    archive = folder.parent / f"{folder.name}.zip"
    checksum = archive.with_suffix(".zip.sha256")
    if checksum.read_text(encoding="ascii") != f"{sha256(archive)}  {archive.name}\n":
        raise ValueError("ZIP checksum does not match the distributed SHA-256 file.")
    expected = {p.relative_to(folder.parent).as_posix(): p for p in files_in(folder)}
    with zipfile.ZipFile(archive) as zipped:
        members = zipped.infolist()
        if len(members) != len(expected) or {m.filename for m in members} != expected.keys():
            raise ValueError("ZIP inventory differs from the release folder.")
        for member in members:
            path = expected[member.filename]
            if member.file_size != path.stat().st_size:
                raise ValueError(f"ZIP size mismatch: {member.filename}")
            with zipped.open(member) as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if actual != sha256(path):
                raise ValueError(f"ZIP content mismatch: {member.filename}")


def archive_release(folder: Path) -> Path:
    archive = folder.parent / f"{folder.name}.zip"
    checksum = archive.with_suffix(".zip.sha256")
    if checksum.exists():
        raise FileExistsError(checksum)
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for path in files_in(folder):
            output.write(path, path.relative_to(folder.parent).as_posix())
    with checksum.open("x", encoding="ascii") as stream:
        stream.write(f"{sha256(archive)}  {archive.name}\n")
    verify_archive(folder)
    return archive


def publish_release(staged: Path, output: Path, package_name: str) -> None:
    if not output.exists():
        staged.rename(output)
        return
    # Custom destinations can also hold other releases. Windows rename fails
    # on collision. Expose the ZIP last and roll back only our own moves.
    published = []
    try:
        names = [package_name, f"{package_name}-smoke.json", f"{package_name}.zip.sha256"]
        if (staged / "Setup").is_dir():
            names.append("Setup")
        for name in [*names, f"{package_name}.zip"]:
            target = output / name
            if target.exists():
                raise FileExistsError(target)
            (staged / name).rename(target)
            published.append(target)
    except OSError:
        for target in reversed(published):
            target.rename(staged / target.name)
        raise
