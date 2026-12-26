"""A media playlist is only useful after YouTube has authorized a request."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from yt_downloader import linked_vod, media_probe
from yt_downloader.contracts import AppError


BASE = "https://a.googlevideo.com/test/"
LIST = BASE + "index.m3u8"
MEDIA = b"#EXTM3U\n#EXTINF:2.000,\nchunk.ts\n#EXT-X-ENDLIST"


class Reply(io.BytesIO):
    def __init__(self, data, url=LIST, length=None):
        super().__init__(data)
        self.url = url
        self.status = 200
        self.headers = {"Content-Length": str(len(data) if length is None else length)}


class DirectMedia(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "media.mp4"

    def test_only_complete_plaintext_media_playlists(self):
        for unsafe in (b'#EXT-X-KEY:METHOD=SAMPLE-AES,URI="ignored"', b"#EXT-X-GAP",
                       b"#EXT-X-STREAM-INF:BANDWIDTH=200", b"#EXT-X-BYTERANGE:123@456",
                       b"#EXT-X-DISCONTINUITY", b"#EXT-X-PLAYLIST-TYPE:EVENT"):
            manifest = MEDIA.replace(b"chunk.ts", unsafe + b"\nchunk.ts")
            opener = Mock(return_value=Reply(manifest))
            with self.subTest(tag=unsafe), self.assertRaises(AppError):
                linked_vod.download(self.path, {"url": LIST}, opener, Mock(), Mock())
            opener.assert_called_once_with(LIST)
            self.assertFalse(self.path.exists())
        for body in (MEDIA[:-3], b"#EXTM3U\n#EXT-X-ENDLIST", MEDIA.replace(b"2.000", b"nan")):
            with self.assertRaises(AppError):
                linked_vod.playlist(LIST, body)
        with self.assertRaisesRegex(AppError, "length"):
            linked_vod.playlist(LIST, MEDIA, 120)

    def test_reject_all_offsite_parts_before_any_transfer(self):
        for uri in (b"//example.invalid/part", b"http://a.googlevideo.com/part",
                    b"https://user@a.googlevideo.com/part", b"https://a.googlevideo.com:89/part",
                    b"https://a.googlevideo.com.invalid/part", b"https://www.youtube.com/watch",
                    b"file:///tmp/part", b"https://127.0.0.1/part"):
            body = MEDIA.replace(b"#EXT-X-ENDLIST", b"#EXTINF:1,\n" + uri + b"\n#EXT-X-ENDLIST")
            opener = Mock(return_value=Reply(body))
            with self.subTest(uri=uri), self.assertRaises(AppError) as error:
                linked_vod.download(self.path, {"url": LIST}, opener, Mock(), Mock())
            self.assertEqual(error.exception.code, "POLICY_DENIED")
            opener.assert_called_once_with(LIST)
            self.assertFalse(self.path.exists())

    def test_no_modification_of_existing_files_and_no_partial_after_cancellation(self):
        self.path.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            linked_vod.download(self.path, {"url": LIST}, Mock(return_value=Reply(MEDIA)), Mock(), Mock())
        self.assertEqual(self.path.read_bytes(), b"keep")
        part = b"G" + bytes(187)
        for progress, length in ((Mock(side_effect=AppError("CANCELLED")), 188), (Mock(), 376)):
            destination = self.path.with_name("another.mp4")
            opener = Mock(side_effect=[Reply(MEDIA), Reply(part, BASE + "chunk.ts", length)])
            with self.assertRaises(AppError):
                linked_vod.download(destination, {"url": LIST}, opener, Mock(), progress)
            self.assertFalse(destination.exists())

    def test_init_segment_precedes_fragment_and_drm_is_refused_before_network(self):
        body = MEDIA.replace(b"#EXTINF", b'#EXT-X-MAP:URI="init.mp4"\n#EXTINF')
        init, chunk = bytes(4) + b"ftyp", bytes(4) + b"moof"
        opener = Mock(side_effect=[Reply(body), Reply(init, BASE + "init.mp4"), Reply(chunk, BASE + "chunk.ts")])
        for key in ("has_drm", "hls_aes", "is_live"):
            with self.assertRaises(AppError):
                linked_vod.download(self.path, {"url": LIST, key: True}, opener, Mock(), Mock())
        opener.assert_not_called()
        linked_vod.download(self.path, {"url": LIST}, opener, Mock(), Mock())
        self.assertEqual(self.path.read_bytes(), init + chunk)
        self.assertEqual([call.args[0] for call in opener.call_args_list], [LIST, BASE + "init.mp4", BASE + "chunk.ts"])

    def test_prioritize_existing_direct_tracks_and_preserve_guest_selection(self):
        ydl = Mock()
        url = "https://youtu.be/abcdefghijk"
        direct = dict(format_id="1", width=1280, height=720, vcodec="avc1", acodec="mp4a",
                      protocol="https", url=BASE + "source")
        formats = [direct, dict(direct, format_id="2", protocol="m3u8_native", url=LIST)]
        ydl.extract_info.return_value = dict(id="abcdefghijk", formats=formats)
        self.assertEqual(media_probe.metadata(ydl, url, Mock(), True)["formats"], [direct])
        self.assertEqual(media_probe.metadata(ydl, url, Mock(), False)["formats"], formats)
        direct["acodec"] = "none"
        self.assertEqual(media_probe.metadata(ydl, url, Mock(), True)["formats"], formats)
        ydl.extract_info.return_value["playabilityStatus"] = {"status": "CONTENT_CHECK_REQUIRED"}
        with self.assertRaises(AppError) as err:
            media_probe.metadata(ydl, url, Mock(), True)
        self.assertEqual(err.exception.code, "AUTH_REQUIRED")
