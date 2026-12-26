import io
import os
import struct
import tempfile
import unittest
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from yt_downloader import owner_archive as archive
from yt_downloader.contracts import AppError

ID = "abc_123-XYZ"
CHANNEL = "UC" + "t" * 22
URL = "https://bucket.storage.googleapis.com/export.zip?signature=never-print"
PART = "https://storage.googleapis.com/bucket/part2.zip?signature=never-print"
MOVIE = "Title [" + ID + "].mp4"
OTHER = b"unrelated media" * 200
CSV = "Video ID,Channel ID,Video Title (Original)\n" + ID + "," + CHANNEL + ",Title\n"


def make_zip(entries, compression=zipfile.ZIP_STORED):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression) as output:
        for name, data in entries.items():
            output.writestr(name, data)
    return stream.getvalue()


class SelectiveArchive(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "selected.tmp"
        self.media = os.urandom(archive._CHUNK + 93)
        self.video = dict(id=ID, channel_id=CHANNEL, title="Title", filename=None, size=len(self.media))
        self.raw = make_zip({"videos.csv": CSV, "first.mp4": OTHER, MOVIE: self.media, "last.mov": OTHER})
        self.reads = []
        self.bundles = {}
        self.bundle_reads = {}
        self.progress = []
        self.http = self.enterContext(patch.object(archive.http.client, "HTTPSConnection"))
        connection = self.http.return_value
        connection.request.side_effect = self.request
        self.response = connection.getresponse.return_value
        self.response.status = 206
        self.modify = lambda headers: None

    def request(self, method, target, headers):
        self.assertEqual(method, "GET")
        self.assertEqual(headers["Accept-Encoding"], "identity")
        first, last = headers["Range"].removeprefix("bytes=").split("-")
        raw = self.bundles.get(target, self.raw)
        size = len(raw)
        if first:
            self.assertEqual(headers["If-Match"], '"stable"')
            start, end = int(first), int(last) + 1
        else:
            start, end = size - int(last), size
        self.reads.append((start, end))
        self.bundle_reads.setdefault(target, []).append((start, end))
        info = Message()
        info["Content-Length"] = str(end - start)
        info["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
        info["ETag"] = '"stable"'
        self.modify(info)
        self.response.headers = info
        self.response.read.return_value = raw[start:end]

    def fetch(self, urls=None, check=lambda: None):
        archive.fetch(urls or [URL], self.video, self.path, check, self.progress.append)

    def rejected(self, **kwargs):
        with self.assertRaises(AppError) as error:
            self.fetch(**kwargs)
        self.assertNotIn("never-print", str(error.exception))
        self.assertFalse(self.path.exists())

    def assert_selective(self):
        self.assertTrue(self.reads)
        for start, end in self.reads:
            self.assertLess(end - start, len(self.raw))
            for position in (self.raw.index(OTHER), self.raw.rindex(OTHER)):
                self.assertTrue(end <= position or start >= position + len(OTHER), (start, end, position))

    def test_only_selected_video_between_two_other_uploads(self):
        self.fetch()
        self.assert_selective()
        self.assertEqual(self.path.read_bytes(), self.media)
        self.assertEqual(self.progress, [
            dict(phase="fetching", downloaded_bytes=n, total_bytes=len(self.media))
            for n in (archive._CHUNK, len(self.media))])

    def test_id_directory_and_deflate(self):
        self.raw = make_zip({ID + "/videos.csv": CSV, ID + "/Original.mov": self.media}, zipfile.ZIP_DEFLATED)
        self.fetch()
        self.assertEqual(self.path.read_bytes(), self.media)

    def test_zip64_index_does_not_probe_adjacent_media(self):
        *_, count, length, offset, _ = struct.unpack("<4s4H2LH", self.raw[-22:])
        end = len(self.raw) - 22
        record = struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, count, count, length, offset)
        locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, end, 1)
        tail = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, count, count, 0xffffffff, 0xffffffff, 0)
        self.raw = self.raw[:end] + record + locator + tail
        self.fetch()
        self.assert_selective()
        self.assertEqual(self.path.read_bytes(), self.media)

    def test_zip64_with_complete_legacy_offsets_and_conflicting_offsets(self):
        *_, count, length, offset, _ = struct.unpack("<4s4H2LH", self.raw[-22:])
        end = len(self.raw) - 22
        record = struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, count, count, length, offset)
        locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, end, 1)
        self.raw = self.raw[:end] + record + locator + self.raw[-22:]
        self.fetch()
        self.assert_selective()
        self.assertEqual(self.path.read_bytes(), self.media)
        self.path.unlink()
        self.raw = self.raw[:-22] + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, count, count,
                                               length - 1, offset + 1, 0)
        self.reads.clear()
        self.rejected()
        self.assertEqual(len(self.reads), 2)

    def test_reuses_tls_checks_last_segment_and_limits_profile_lock_polls(self):
        with patch.object(archive, "_RANGE", 65536), patch.object(archive.time, "monotonic", return_value=1), \
                patch.object(archive.ssl, "create_default_context") as context:
            checks = []
            self.fetch(check=lambda: checks.append(True))
            context.assert_called_once()
            self.http.assert_called_once()
            self.http.return_value.close.assert_called_once()
            self.assertEqual(len(checks), 3)
            self.assert_selective()
            self.path.unlink()
            last_block = self.reads[-1]
            self.modify = lambda info: info.add_header("ETag", '"other"') if self.reads[-1] == last_block else None
            self.rejected()
            self.assertEqual(self.reads[-1], last_block)
            self.assertEqual(self.response.read.call_count, len(self.reads) - 1)

    def test_retries_a_closed_keepalive_once_with_the_same_range_and_etag(self):
        connection = self.http.return_value
        response = connection.getresponse.return_value
        connection.getresponse.side_effect = [response, archive.http.client.RemoteDisconnected()] + [response] * 7
        self.fetch()
        self.assertEqual(self.reads[1], self.reads[2])
        self.assertEqual(self.path.read_bytes(), self.media)
        self.assert_selective()
        self.assertEqual(connection.close.call_count, 2)

    def test_conflicting_id_and_wrong_size_are_not_downloaded(self):
        for entries in ({ID + "/Title [abcdefghijk].mp4": self.media},
                        {"videos.csv": CSV, "Title.mp4": self.media + b"x"}):
            self.raw = make_zip(entries)
            self.reads.clear()
            self.rejected()
            self.assertEqual(len(self.reads), 2)

    def test_encrypted_flag_and_zip_comments_fail_closed(self):
        position = self.raw.index(b"PK\x01\x02") + 8
        self.raw = self.raw[:position] + b"\x01" + self.raw[position + 1:]
        self.rejected()
        self.reads.clear()
        self.raw += b"comment"
        self.rejected()
        self.assertEqual(len(self.reads), 1)

    def test_unique_title_size_and_channel_mapping(self):
        self.raw = make_zip({"first.mp4": OTHER, "videos.csv": CSV, "Title.mov": self.media, "last.mp4": OTHER})
        self.fetch()
        self.assert_selective()
        self.assertEqual(self.path.read_bytes(), self.media)

    def test_explicit_id_also_requires_google_csv_and_original_size_before_reading_media(self):
        for entries in ({MOVIE: self.media}, {MOVIE: self.media, "videos.csv": "Video ID\n" + ID},
                        {MOVIE: self.media, "videos.csv": CSV.replace(ID, "abcdefghijk").replace(",Title", ",Other")},
                        {MOVIE: self.media + b"x", "videos.csv": CSV}):
            with self.subTest(files=list(entries)):
                self.raw = make_zip(entries)
                self.reads.clear()
                with self.assertRaises(AppError) as caught:
                    self.fetch()
                if entries[MOVIE] == self.media:
                    self.assertIn("video and channel IDs", caught.exception.message)
                self.assertFalse(self.path.exists())
                position = self.raw.index(self.media)
                self.assertTrue(all(end <= position or start >= position + len(self.media)
                                    for start, end in self.reads))

    def test_per_video_and_split_tables_resolve_one_row_only(self):
        for name in (ID + ".csv", MOVIE + ".csv", "Title.csv", "videos-002.csv", "videos (2).csv"):
            with self.subTest(name=name):
                self.raw = make_zip({"videos/videos-001.csv": CSV.replace(ID, "abcdefghijk").replace(",Title", ",Other"),
                                     "videos/" + name: CSV, "videos/" + MOVIE: self.media})
                self.fetch()
                self.assertEqual(self.path.read_bytes(), self.media)
                self.path.unlink()

    def test_duplicate_ownership_rows_across_parts_never_select_a_video(self):
        self.bundles["/bucket/part2.zip?signature=never-print"] = make_zip({"videos/videos-002.csv": CSV})
        self.rejected(urls=[URL, PART])
        position = self.raw.index(self.media)
        self.assertTrue(all(end <= position or start >= position + len(self.media)
                            for start, end in self.bundle_reads["/export.zip?signature=never-print"]))

    def test_separate_video_csv_and_different_original_name(self):
        self.video["filename"] = "camera source.mov"
        self.bundles["/bucket/part2.zip?signature=never-print"] = make_zip({
            "Takeout/YouTube and YouTube Music/videos/videos.csv": "\ufeff" + CSV})
        for name in ("camera source.mov", "Title.mp4"):
            with self.subTest(name=name):
                self.raw = make_zip({"first.mp4": OTHER, "videos/" + name: self.media, "last.mov": OTHER})
                self.reads.clear()
                self.bundle_reads.clear()
                self.fetch([URL, PART])
                self.assertEqual(self.path.read_bytes(), self.media)
                self.assertEqual(len(self.bundle_reads), 2)
                self.reads = self.bundle_reads["/export.zip?signature=never-print"]
                self.assert_selective()
                self.path.unlink()

    def test_competing_filename_title_or_csv_other_bundle_stops_before_media(self):
        self.video["filename"] = "source.mov"
        for rival in ({"Title.mp4": self.media}, {"videos.csv": CSV + "abcdefghijk," + CHANNEL + ",source\n"},
                      {"videos.csv": CSV.replace(CHANNEL, "UC" + "b" * 22)}):
            with self.subTest(rival=list(rival)):
                self.raw = make_zip({"videos.csv": CSV, "source.mov": self.media})
                self.bundles["/bucket/part2.zip?signature=never-print"] = make_zip(rival)
                self.bundle_reads.clear()
                self.rejected(urls=[URL, PART])
                for target, spans in self.bundle_reads.items():
                    raw = self.bundles.get(target, self.raw)
                    if self.media in raw:
                        offset = raw.index(self.media)
                        self.assertTrue(all(beg >= offset + len(self.media) or end <= offset for beg, end in spans))

    def test_exact_id_never_overrules_conflicting_creator_or_visibility(self):
        for data in (CSV.replace(CHANNEL, "UC" + "z" * 22),
                     CSV.replace("Title (Original)", "Title (Original),Privacy").replace(",Title\n", ",Title,Public\n")):
            self.raw = make_zip({MOVIE: self.media, "videos.csv": data})
            self.reads.clear()
            self.rejected()
            self.assertTrue(all(end <= self.raw.index(self.media) or beg >= self.raw.index(self.media) + len(self.media)
                                for beg, end in self.reads))

    def test_duplicate_range_headers_and_truncation_are_rejected(self):
        self.modify = lambda info: info.add_header("Content-Range", info["Content-Range"])
        self.rejected()
        self.response.read.assert_not_called()
        self.modify = lambda info: None
        self.response.read.side_effect = lambda count: b"x" * (count - 1)
        self.rejected()
        self.response.read.assert_called_once_with(22)

    def test_no_guessing_from_title_or_other_channel(self):
        for metadata in ("", CSV.replace(CHANNEL, "UC" + "x" * 22), CSV.replace(ID, "abcdefghijk"),
                         CSV + "abcdefghijk," + CHANNEL + ",Title\n"):
            with self.subTest(metadata=metadata):
                self.raw = make_zip({"videos.csv": metadata, "Title.mp4": self.media})
                self.rejected()
                self.assertTrue(all(beg >= self.raw.index(self.media) + len(self.media)
                                    or end <= self.raw.index(self.media) for beg, end in self.reads))
                self.reads.clear()

    def test_duplicates_and_unsafe_layouts(self):
        self.rejected(urls=[URL, URL + "2"])
        self.assert_selective()
        for files in ({MOVIE: self.media, ID + ".mov": OTHER}, {"../" + MOVIE: OTHER},
                      {MOVIE: b"a" * 100000}, {"other.mp4": OTHER}):
            self.raw = make_zip(files, zipfile.ZIP_DEFLATED)
            self.rejected()

    def test_rejects_untrusted_hosts_before_connect(self):
        for url in ("http://storage.googleapis.com/a", "https://storage.googleapis.com.evil.invalid/a",
                    "https://name@storage.googleapis.com/a", "https://storage.googleapis.com:444/a"):
            self.rejected(urls=[url])
        self.http.assert_not_called()

    def test_no_redirect_or_full_body_fallback(self):
        for status in (200, 302, 416):
            self.response.status = status
            self.rejected()
        self.response.read.assert_not_called()

    def test_rejects_wrong_ranges_encoding_and_version_changes(self):
        for field, value in (("Content-Range", "bytes 0-21/999"), ("Content-Encoding", "gzip"), ("ETag", '"other"')):
            def alter(info):
                if len(self.reads) == 2:
                    del info[field]
                    info[field] = value
            self.modify = alter
            self.reads.clear()
            self.rejected()
            self.assertEqual(len(self.reads), 2)

    def test_cancel_crc_failure_and_existing_file(self):
        def check():
            if self.progress:
                raise AppError("CANCELLED")

        with self.assertRaises(AppError) as caught:
            self.fetch(check=check)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertFalse(self.path.exists())
        self.raw = self.raw.replace(self.media, b"x" * len(self.media))
        self.rejected()
        self.path.write_bytes(b"keep")
        with self.assertRaises(AppError):
            self.fetch()
        self.assertEqual(self.path.read_bytes(), b"keep")
