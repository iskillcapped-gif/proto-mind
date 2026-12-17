"""Real media, Qt workers, SQLite and local PM bridge with no account or network."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget, QPushButton

from proto_mind.config import ProtoMindConfig
from proto_mind.native_bridge import NativeBackend
from proto_mind.native_chat_videos import ChatVideos
from windows import video_files, video_view
from windows.files import Attachments
from windows.storage import Model, Profile, Store
from windows.tasks import Tasks
from windows.fixture import make_video
from windows.tests.test_task_flow import Inert
from windows.tests.test_tasks import dispose, until


class LocalCodex:
    def __init__(self, state):
        self.home = state / "codex-profile"
        self.last_thread_info = None

    def answer(self, prompt, instructions, model, on_delta, *, media, **kwargs):
        assert isinstance(media, ChatVideos)
        for i in range(len(media.batches)):
            media.progress(i+1, len(media.batches))
            assert any(v["type"] == "image" for v in media.inputs_for(i))
        on_delta("Compared.")
        return "Compared."

    def thread_status(self, *args, **kwargs):
        return dict(schema="proto_mind.native_codex_thread_status.v1", linked=False,
                    workspace_matches=True, thread_id_short="", notice="test")

    def prepare_turn(self):
        pass

    def interrupt(self):
        pass

    def close(self):
        pass


class View(Attachments, QWidget):
    closing = False

    def __init__(self, tasks, key):
        super().__init__()
        self.tasks = tasks
        self.store = tasks.store
        self.key = key
        self.host = self
        self.errors = []

    def toast(self, message, parent):
        self.errors.append(message)

    def chat_changed(self, key):
        pass


class VideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp).resolve()
        self.profile = Profile(self.root / "private")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.store.set("consent", True)
        self.chat = self.store.create(model=Model("codex", "test", account="alt"))
        self.store.update(self.chat, draft="Compare")
        self.tasks = Tasks(self.store, factory=Inert)
        self.addCleanup(dispose, self.tasks)
        self.view = View(self.tasks, self.chat)
        self.addCleanup(self.view.deleteLater)
        self.short = self.root / "Куб.avi"
        make_video(self.short)

    def attach(self, *paths):
        self.view.attach(self.chat, self.view, paths)
        self.assertIn(self.chat, self.tasks.importing_videos)
        with self.assertRaises(ValueError):
            self.tasks.start(self.chat, "Too soon")
        until(lambda: self.chat not in self.tasks.importing_videos)
        self.assertEqual(self.view.errors, [])
        return self.store.chat(self.chat).attachments

    def verify_models(self, accept=("image", "audio")):
        self.tasks.services["alt"].finish(dict(models=[dict(id="test", input_modalities=list(accept))]))

    def test_batch_chat_with_history_and_cleanup(self):
        long = self.root / "one frame per second.avi"
        make_video(long, frames=185, fps=1)
        items = self.attach(long, self.short)
        videos = video_files.specs(items)
        self.assertEqual(len(videos), 2)
        self.assertEqual(len(video_files.plan(videos)), 2)
        self.assertTrue(video_files.poster(videos[0]["sha256"]))
        self.assertNotIn("jpeg", json.dumps(videos))
        for edit in (True, False):
            strip = video_view.strip(self.view, videos, editing=edit)
            self.assertEqual(len(strip.findChildren(QPushButton)), 4 if edit else 2)
            strip.deleteLater()
        turn = self.tasks.start(self.chat, "Compare")
        self.verify_models()
        pipe = self.tasks.bridges[self.chat]
        until(lambda: pipe.requests or self.chat not in self.tasks.running)
        self.assertTrue(pipe.requests, self.store.messages(self.chat)[-1]["text"])
        name, params, rid = pipe.requests[0]
        self.assertEqual((name, rid), ("process", turn))
        self.assertEqual(params["show_me"]["requests"], 2)
        self.assertNotIn(str(self.root), str(params))
        self.assertNotIn("jpeg", str(params))
        self.assertNotIn("videos", params)
        self.assertEqual(self.store.chat(self.chat).attachments, [])
        self.assertEqual(json.loads(self.store.messages(self.chat)[0]["videos"]), videos)
        backend = NativeBackend(self.profile.core, self.profile.state, subscription_factory=LocalCodex)
        self.addCleanup(backend.close)
        with patch.object(ProtoMindConfig, "from_env", return_value=ProtoMindConfig(
                data_dir=self.profile.core / "proto_mind/data")):
            result = backend.dispatch("process", params, pipe.progress.emit, turn)
        self.assertIn("2/2", self.tasks.running[self.chat].video_status)
        pipe.finish(result)
        self.assertNotIn(self.chat, self.tasks.running)
        rows = self.store.messages(self.chat)
        self.assertEqual([m["role"] for m in rows], ["user", "assistant"], rows[-1]["text"])
        self.assertIn("Earlier video", self.store.history(self.chat)[0]["content"])
        self.assertNotIn(str(self.root), str(self.store.history(self.chat)))
        self.assertEqual(list((self.profile.state / "ShowMePackets").glob("*.json")), [])

    def test_six_movies_two_hours_including_audio(self):
        paths = []
        for n, seconds in enumerate([3600, 1800, 900, 540, 180, 180]):
            path = self.root / f"Видео {n + 1}.avi"
            make_video(path, frames=seconds, fps=1, audio=n in (3, 5))
            paths.append(path)
        state = self.profile.state
        stop = threading.Event()
        videos = video_files.specs(video_files.inspect(paths, self.profile.root, stop))
        self.assertEqual(sum(item["duration"] for item in videos), 7_200_000)
        checks = []
        ref = video_files.prepare(videos, state, self.profile.root, self.chat, "chat", stop,
                                  lambda position, total: checks.append((position, total)))
        try:
            batch = ChatVideos.read(state, ref, conversation=self.chat, mode="chat",
                                    question="Compare", progress=lambda *_: None)
            self.assertEqual(checks, [(i+1, 40) for i in range(40)])
            self.assertEqual(len(batch.batches), 40)
            for group in batch.batches:
                (index, number), = group
                segment = batch.segment(index, number)
                self.assertEqual(len(segment.frames), 48)
                self.assertEqual(segment.frames[0]["ms"], segment.start)
                self.assertEqual(segment.frames[-1]["ms"], segment.end - 1000)
                self.assertEqual(bool(segment.audio), index in (3, 5))
        finally:
            video_files.cleanup(state, ref)
        self.assertFalse(list((state / "ShowMePackets").glob("*.json")))

    def test_invalid_late_clip_keeps_selection_and_cleans_first(self):
        second = self.root / "changed.avi"
        make_video(second)
        items = self.attach(self.short, second)
        second.write_bytes(b"changed")
        self.tasks.start(self.chat, "Compare")
        self.verify_models()
        until(lambda: self.chat not in self.tasks.running)
        self.assertEqual(self.tasks.bridges[self.chat].requests, [])
        self.assertEqual(self.store.chat(self.chat).attachments, items)
        self.assertEqual(self.store.chat(self.chat).draft, "Compare")
        self.assertEqual(list((self.profile.state / "ShowMePackets").glob("*.json")), [])

    def test_no_silent_unsupported_model_or_override_of_a_new_draft(self):
        self.attach(self.short)
        self.tasks.start(self.chat, "Compare")
        self.store.update(self.chat, draft="New")
        self.verify_models(["text"])
        self.assertEqual(self.tasks.bridges[self.chat].requests, [])
        self.assertNotIn(self.chat, self.tasks.running)
        self.assertEqual(self.store.chat(self.chat).draft, "New")
        self.assertEqual(self.store.chat(self.chat).attachments, [])

    def test_reject_six_plus_one_and_stop_before_delivery(self):
        items = self.attach(self.short)
        with self.assertRaises(ValueError):
            video_files.plan([dict(items[0]["spec"], path=str(self.root / f"{i}.mp4")) for i in range(7)])
        self.tasks.start(self.chat, "Compare")
        self.verify_models()
        self.tasks.stop(self.chat)
        until(lambda: self.chat not in self.tasks.running)
        self.assertEqual(self.tasks.bridges[self.chat].requests, [])
        self.assertEqual(self.store.chat(self.chat).attachments, items)
        self.assertEqual(self.store.messages(self.chat)[-1]["status"], "stopped")

    def test_draft_never_flows_to_other_providers_or_commands(self):
        self.attach(self.short)
        self.store.update(self.chat, model=Model("claude"))
        with self.assertRaises(ValueError):
            self.tasks.start(self.chat, "Compare")
        with self.assertRaises(ValueError):
            self.tasks.start(self.chat, "/help")
        self.assertFalse(self.store.messages(self.chat))
        self.assertFalse(self.tasks.running)

    def test_fingerprint_and_cancel(self):
        items = self.attach(self.short)
        video = items[0]["spec"]
        with self.assertRaises(ValueError):
            video_files.fingerprint(self.short, self.root)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            video_files.inspect([self.short], self.profile.root, cancel)
        with self.assertRaises(ValueError):
            video_files.verified_copy(dict(video, sha256="0"*64), self.profile.root, self.profile.state)
