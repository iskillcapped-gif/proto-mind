import base64
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtGui import QImage

from proto_mind.native_show_me import ShowMe
from windows.fixture import make_video
from windows.clip import container, packet, selection, wave_bytes
from windows.media import decode, frame_at, validate_media_url


class ClipTests(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.key = str(uuid4())

    def test_selected_frames_only(self):
        movie = self.base / "Куб.avi"
        make_video(movie)
        with container(movie) as (_, _, _, info):
            self.assertTrue(info["video"])
        clip = selection(movie, 200, 1790, False, info["fingerprint"])
        rows = clip["frames"]
        covered = selection(movie, 0, info["duration"], False, info["fingerprint"], cover_end=True)
        self.assertEqual((covered["frames"][0]["ms"], covered["frames"][-1]["ms"]), (0, 2300))
        self.assertGreater(len(rows), 2)
        self.assertEqual(sorted(set(r["ms"] for r in rows)), [r["ms"] for r in rows])
        for row in rows:
            self.assertTrue(200 <= row["ms"] < 1790)
            decoded = QImage.fromData(base64.b64decode(row["jpeg"]))
            self.assertEqual(decoded.width(), 320)
            self.assertEqual((decoded.logicalDpiX(), decoded.logicalDpiY()), (96, 96))
        ref = packet(self.base, self.key, clip)
        result = ShowMe.read(self.base, ref, conversation=self.key, mode="chat")
        self.assertEqual(frame_at(result, 200)["ms"], rows[0]["ms"])
        with self.assertRaises(ValueError):
            frame_at(result, 1790)
        with self.assertRaises(ValueError):
            frame_at(result, 199)
        meta = decode(movie)
        isolated = decode(movie, "select", start=200, end=1790, audio=False, fingerprint=meta["fingerprint"])
        self.assertEqual(rows, isolated["frames"])
        with self.assertRaises(ValueError):
            ShowMe.read(self.base, ref, conversation=self.key, mode="full_access")
        with self.assertRaises(ValueError):
            ShowMe.read(self.base, ref, conversation=str(uuid4()), mode="chat")
        path = self.base / "ShowMePackets" / (ref["id"] + ".json")
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            ShowMe.read(self.base, ref, conversation=self.key, mode="chat")
        with self.assertRaises(ValueError):
            selection(movie, 40, 1700, False, [])
        with self.assertRaises(ValueError):
            selection(movie, 0, 181000)

    def test_audio_boundaries(self):
        audio = self.base / "speech.wav"
        audio.write_bytes(wave_bytes(b"\x08\x00" * 16000 + b"\x01\x00" * 32000 + b"\x02\x00" * 16000))
        clip = selection(audio, 1300, 2650, True)
        self.assertFalse(clip["frames"])
        decoded = base64.b64decode(clip["audio"])
        self.assertEqual(decoded[44:], b"\x01\x00" * (1350 * 16))
        self.assertTrue(packet(self.base, self.key, clip))
        with self.assertRaises(ValueError):
            selection(audio, 0, 100, False)

    def test_links(self):
        allowed = "https://example.invalid/file.mp4?v=12"
        self.assertEqual(validate_media_url(allowed), allowed)
        for link in (
            "https://name@invalid/video",
            "file:///C:/Users/clip",
            "http://invalid/movie.mp4",
            "https://host/movie\n",
        ):
            with self.assertRaises(ValueError):
                validate_media_url(link)
