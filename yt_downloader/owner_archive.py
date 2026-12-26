"""Read only ZIP indexes, ownership metadata and a single selected upload."""
import csv
import http.client
import io
import re
import ssl
import struct
import time
import zipfile
import zlib
from contextlib import ExitStack
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from .contracts import AppError

_CHUNK = 512 * 1024
_RANGE = 8 * 1024 * 1024
_INDEX = 16 * 1024 * 1024
_MEDIA = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".mpeg", ".mpg", ".3gp", ".wmv", ".flv", ".mts"}
_MAX_VIDEO = 256 * 1024 ** 3


def _require(condition):
    if not condition:
        raise AppError("UNAVAILABLE", "Cannot safely isolate this video in the Google archive.")


class _Remote:
    def __init__(self, url, check, context, stack):
        _require(isinstance(url, str) and url.isascii() and all(32 < ord(c) < 127 for c in url))
        parts = urlsplit(url)
        _require(parts.scheme == "https" and re.fullmatch(
            r"(?:[a-z0-9][a-z0-9-]{0,62}\.)*storage\.googleapis\.com", parts.netloc)
            and parts.path.startswith("/") and not parts.path.startswith("//")
            and "\\" not in url and "#" not in url)
        self.host = parts.netloc
        self.target = parts.path + ("?" + parts.query if parts.query else "")
        self.check = check
        self.etag = None
        self.size = None
        self.connection = http.client.HTTPSConnection(self.host, timeout=20, context=context)
        stack.callback(self.connection.close)
        self.tail = self.request("-22", 22)

    def request(self, span, length):
        self.check()
        headers = {"Range": "bytes=" + span, "Accept-Encoding": "identity"}
        if self.etag:
            headers["If-Match"] = self.etag
        # A previous keep-alive socket may have expired while indexing another
        # bundle. Retry only an interrupted GET, pinned to the same object.
        for attempt in range(2):
            try:
                self.connection.request("GET", self.target, headers=headers)
                response = self.connection.getresponse()
            except (ConnectionError, http.client.IncompleteRead):
                self.connection.close()
                if attempt:
                    raise
                self.check()
                continue
            with response:
                _require(response.status == 206)
                info = response.headers
                _require(not info.get_all("Transfer-Encoding") and
                         info.get_all("Content-Encoding", ["identity"]) == ["identity"] and
                         info.get_all("Content-Length") == [str(length)])
                tags = info.get_all("ETag", [])
                _require(len(tags) == 1 and re.fullmatch(r'"[!#-~]{1,256}"', tags[0]))
                ranges = info.get_all("Content-Range", [])
                _require(len(ranges) == 1)
                match = re.fullmatch(r"bytes ([0-9]{1,14})-([0-9]{1,14})/([0-9]{1,14})", ranges[0])
                _require(match)
                first, last, size = map(int, match.groups())
                if self.size is None:
                    _require(22 < size <= 2 ** 44 and first == size - length and last == size - 1)
                    self.size, self.etag = size, tags[0]
                _require(size == self.size and tags[0] == self.etag and last - first + 1 == length)
                _require(span == "-22" or span == f"{first}-{last}")
                data = response.read(length)
                _require(len(data) == length)
                return data

    def read_at(self, offset, length):
        _require(0 <= offset < offset + length <= self.size and length <= _INDEX)
        return self.request(f"{offset}-{offset + length - 1}", length)

    def index(self):
        magic, disk, start, entries, count, length, offset, comment = struct.unpack("<4s4H2LH", self.tail)
        _require(magic == b"PK\x05\x06" and not (disk or start or comment) and entries == count)
        end = self.size - 22
        # Some writers emit the ZIP64 end records even when all legacy fields
        # still fit. Only inspect the exact gap, never probe preceding media.
        if count == 65535 or 0xffffffff in (length, offset) or offset + length + 76 == end:
            legacy = count, length, offset
            end -= 76
            record = self.read_at(end, 76)
            marker, volume, position, volumes = struct.unpack("<4sLQL", record[56:])
            _require(marker == b"PK\x06\x07" and volume == 0 and position == end and volumes == 1)
            signature, size, _, _, disk, start, entries, count, length, offset = struct.unpack(
                "<4sQ2H2L4Q", record[:56])
            _require(signature == b"PK\x06\x06" and size == 44 and not (disk or start) and entries == count)
            _require(legacy[0] in (65535, count) and legacy[1] in (0xffffffff, length)
                     and legacy[2] in (0xffffffff, offset))
        _require(0 < count <= 50000 and 0 < length <= _INDEX and offset + length == end)
        directory = self.read_at(offset, length)
        # ZipFile probes before the directory for ZIP64. Keep that probe entirely in memory.
        tail = struct.pack("<4s4H2LH", magic, 0, 0, count, count, length, 0, 0)
        with zipfile.ZipFile(io.BytesIO(directory + tail)) as archive:
            members = sorted(archive.infolist(), key=lambda item: item.header_offset)
        _require(len(members) == count and members[0].header_offset == 0)
        for i, member in enumerate(members):
            name = member.orig_filename
            path = PurePosixPath(name)
            _require(name and name == member.filename and not path.is_absolute()
                     and not any(c in name for c in "\\:\x00") and ".." not in path.parts
                     and str(path) + ("/" if member.is_dir() else "") == name
                     and not member.volume and not (member.flag_bits & ~0x80e)
                     and (member.external_attr >> 28) in (0, 4, 8))
            limit = members[i + 1].header_offset if i + 1 < count else offset
            _require(member.header_offset + 30 + member.compress_size <= limit)
            yield path, member, limit

    def chunks(self, member, limit, maximum):
        length = member.compress_size
        _require(0 < member.file_size <= maximum and 0 < length <= maximum
                 and member.file_size <= length * 100)
        header = self.read_at(member.header_offset, 30)
        magic, _, flags, method, _, _, _, _, _, names, extra = struct.unpack("<4s5H3L2H", header)
        _require(magic == b"PK\x03\x04" and flags == member.flag_bits and method == member.compress_type
                 and method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
        start = member.header_offset + 30
        remaining = limit - (start + names + extra + length)
        # A data descriptor is 12 or 20 bytes, with an optional four-byte signature.
        _require(names > 0 and remaining in ((12, 16, 20, 24) if flags & 8 else (0,)))
        _require(method or length == member.file_size)
        name = self.read_at(start, names).decode("utf8" if flags & 2048 else "cp437")
        _require(name == member.filename)
        start += names + extra
        inflater = zlib.decompressobj(-15) if method else None
        total = crc = 0
        for position in range(0, length, _RANGE):
            segment = memoryview(self.read_at(start + position, min(_RANGE, length - position)))
            # zlib copies unconsumed_tail. Feed smaller slices so it never copies
            # a whole network segment for each bounded output block.
            while segment:
                data, segment = segment[:_CHUNK], segment[_CHUNK:]
                while data:
                    self.check()
                    if inflater:
                        block = inflater.decompress(data, _CHUNK)
                        data = inflater.unconsumed_tail
                        _require(not inflater.unused_data)
                    else:
                        block, data = data, b""
                    total += len(block)
                    _require(total <= member.file_size)
                    crc = zlib.crc32(block, crc)
                    yield block
            del segment
        _require((not inflater or inflater.eof) and total == member.file_size and crc == member.CRC)


def _missing_metadata():
    raise AppError("UNAVAILABLE", "Google's export lacks the video and channel IDs needed to verify this upload.",
                   "Request an export that includes the videos CSV for the linked channel.")


def _mapping(content, video, stems, explicit_id):
    """Google's videos table identifies the upload and creator, but has no filename column."""
    rows = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    headers = rows.fieldnames or []
    _require(len(headers) == len(set(headers)))
    if not {"Video ID", "Channel ID"} <= set(headers):
        _missing_metadata()
    if not explicit_id and "Video Title (Original)" not in headers:
        _missing_metadata()
    matched = False
    for row in rows:
        _require(None not in row and None not in row.values())
        title = row.get("Video Title (Original)")
        if row["Video ID"] == video["id"]:
            _require(not matched and row["Channel ID"] == video["channel_id"]
                     and (title is None or title == video["title"]) and row.get("Privacy", "Private") == "Private")
            matched = True
        else:
            _require(title not in stems)
    return matched


def _video_table(path, video):
    """Support the videos table, numbered shards and an individual upload's sidecar."""
    stem = path.stem
    ident = video["id"]
    return (re.fullmatch(r"videos(?:[ _-]?\d+| \(\d+\))?", stem.casefold())
            or stem in (ident, video["title"], video.get("filename"))
            or f"[{ident}]" in stem or ident in path.parent.parts
            or (video.get("filename") and stem == PurePosixPath(video["filename"]).stem))


def _select(urls, video, check, stack):
    ident = video["id"]
    _require(re.fullmatch(r"[A-Za-z0-9_-]{11}", ident)
             and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", video["channel_id"])
             and isinstance(urls, list) and 0 < len(urls) <= 32)
    exact, candidates, metadata = [], [], []
    context = ssl.create_default_context()
    for url in urls:
        remote = _Remote(url, check, context, stack)
        for path, member, limit in remote.index():
            entry = remote, member, limit
            if member.is_dir():
                continue
            if path.suffix.casefold() == ".csv" and _video_table(path, video):
                _require(len(metadata) < 64)
                metadata.append(entry)
            if path.suffix.casefold() not in _MEDIA:
                continue
            ids = set(re.findall(r"\[([a-zA-Z0-9_-]{11})\]", path.stem))
            if re.fullmatch(r"[a-zA-Z0-9_-]{11}", path.stem):
                ids.add(path.stem)
            if ident in path.parent.parts or ident in ids:
                _require(not (ids - {ident}) and video.get("size") == member.file_size)
                exact.append(entry)
            elif (not ids and video.get("size") == member.file_size and video["title"]
                  and (path.stem == video["title"] or path.name == video.get("filename"))):
                candidates.append(entry)
            _require(len(exact) + len(candidates) <= 1)
    # Treat a second plausible member in another part as ambiguous, even if a
    # single bundle considered in isolation would have yielded a unique match.
    _require(len(exact) + len(candidates) == 1)
    selected = (exact or candidates)[0]
    if not metadata:
        _missing_metadata()
    _require(sum(member.file_size for _, member, _ in metadata) <= 32 * 1024 ** 2)
    stems = {video["title"], PurePosixPath(selected[1].filename).stem}
    matches = 0
    for remote, member, limit in metadata:
        if not member.file_size:
            _missing_metadata()
        matches += _mapping(b"".join(remote.chunks(member, limit, _INDEX)), video, stems, bool(exact))
        _require(matches <= 1)
    if not matches:
        _missing_metadata()
    return selected


def _periodic(check):
    """The worker check acquires profile and job locks. Bound polling during fast inflation."""
    deadline = 0.0

    def poll():
        nonlocal deadline
        now = time.monotonic()
        if now >= deadline:
            check()
            deadline = now + .25

    return poll


def fetch(urls, video, path, check, progress):
    """Create the caller's exclusive temporary file only after an unambiguous selection."""
    created = complete = False
    try:
        with ExitStack() as stack:
            remote, member, limit = _select(urls, video, _periodic(check), stack)
            check()
            with path.open("xb") as out:
                created = True
                for block in remote.chunks(member, limit, _MAX_VIDEO):
                    out.write(block)
                    progress(dict(phase="fetching", downloaded_bytes=out.tell(), total_bytes=member.file_size))
                check()
        complete = True
        return
    except AppError:
        raise
    except Exception:
        pass
    finally:
        if created and not complete:
            path.unlink(missing_ok=True)
    raise AppError("UNAVAILABLE", "Could not read the selected video from Google storage.")
