import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from proto_mind.native_bridge import NativeBackend, ProtoMindConfig
from windows.design import Sheet
from windows.storage import Model, Profile, Store
from windows.suggestions import pending, request, review
from windows.tasks import Tasks
from windows.tests.qt_lifetime import dispose

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class Offline:
    """Substitute only the network boundary. Exercise the same receipts as a real Codex chat."""

    def __init__(self, state):
        self.home = state / "codex-profile"
        self.last_thread_info = None

    def thread_status(self, *args, **kw):
        return {
            "schema": "proto_mind.native_codex_thread_status.v1",
            "linked": False,
            "workspace_matches": True,
            "thread_id_short": "",
            "notice": "test",
        }

    def prepare_turn(self):
        pass

    def answer(self, prompt, instructions, model, on_delta, **kw):
        on_delta("Example result.")
        return "Example result."

    def interrupt(self):
        pass

    def close(self):
        pass


class LocalBridge(QObject):
    progress = Signal(object)

    def __init__(self, profile, account, parent):
        super().__init__(parent)
        self.account = account
        self.pending = {}
        self.shutting = False
        self.backend = NativeBackend(profile.core, profile.state, subscription_factory=Offline)

    def request(self, method, params, callback, *, key=None):
        value = self.backend.dispatch(method, params, self.progress.emit, key or str(uuid4()))
        callback(value, None)

    def shutdown(self):
        self.backend.close()


class NoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        profile = self.profile = Profile(base / "Offline")
        profile.prepare()
        self.store = Store(profile)
        self.addCleanup(self.store.close)
        self.store.set("consent", True)
        self.store.set("memory_suggestions", True)
        self.tasks = Tasks(self.store, factory=LocalBridge)
        self.addCleanup(dispose, self.tasks)
        self.addCleanup(self.tasks.close)
        cfg = patch.object(
            ProtoMindConfig,
            "from_env",
            return_value=ProtoMindConfig(data_dir=profile.core / "proto_mind" / "data"),
        )
        cfg.start()
        self.addCleanup(cfg.stop)
        self.project = base / "Студия"
        self.project.mkdir()
        self.key = self.store.create(self.store.project(self.project), Model("codex", "fixture-model"))
        self.note = "Мы решили использовать бирюзовую палитру."
        self.prompt = "Привет 💙.\n" + self.note

    def generate(self):
        self.tasks.start(self.key, self.prompt, use_plan=True)
        row = self.store.messages(self.key)[-1]
        self.assertEqual(row["status"], "complete", row["text"])
        report = json.loads(row["detail"])["memory_suggestions"]
        (selected,) = pending(self.store, self.store.chat(self.key), row, report)
        return row, report, selected

    def test_true_roundtrip(self):
        row, report, selected = self.generate()
        _params, exact = request(self.store, self.key, row["turn"], selected)
        self.assertEqual(exact, self.note)
        parent = QWidget()
        self.addCleanup(dispose, parent)
        self.addCleanup(parent.close)
        parent.tasks = self.tasks
        parent.store = self.store
        parent.closing = False
        events = []
        parent.chat_changed = events.append
        parent.toast = lambda *args: None
        review(parent, parent, self.key, row["turn"], selected)
        window = parent.findChild(Sheet)
        self.assertIsNotNone(window)
        self.assertFalse((self.profile.state / "project_memory").exists())
        next(b for b in window.findChildren(QPushButton) if b.objectName() == "primary").click()
        self.assertEqual(events, [self.key])
        self.assertFalse(pending(self.store, self.store.chat(self.key), row, report))
        self.assertTrue((self.profile.state / "project_memory").is_dir())
        with self.assertRaises(ValueError):
            request(self.store, self.key, row["turn"], selected)

    def test_tamper(self):
        row, _report, selected = self.generate()
        with self.assertRaises(ValueError):
            request(self.store, self.key, row["turn"], dict(selected, start=0))
        with self.store.db:
            self.store.db.execute("UPDATE messages SET text=? WHERE role='user'", ("different",))
        with self.assertRaises(ValueError):
            request(self.store, self.key, row["turn"], selected)
        self.assertFalse((self.profile.state / "project_memory").exists())

    def test_remote_no_suggestion(self):
        self.tasks.start(self.key, self.prompt, preserve=True)
        row = self.store.messages(self.key)[-1]
        self.assertEqual(row["status"], "complete", row["text"])
        self.assertNotIn("memory_suggestions", json.loads(row["detail"]))
