import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

from windows.storage import Model, Profile, Store
from windows.tasks import Tasks


def dispose(tasks):
    from PySide6.QtCore import QCoreApplication, QEvent

    tasks.close()
    tasks.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def until(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise TimeoutError("UI never reached expected state.")
        QApplication.processEvents(QEventLoop.AllEvents, 20)
        time.sleep(0.01)


class TaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.profile = Profile(self.folder / "профиль")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.tasks = Tasks(self.store)
        self.addCleanup(dispose, self.tasks)

    def test_missing_worker_does_not_strand_a_turn(self):
        key = self.store.create(model=Model("mock"))
        pipe = self.tasks._bridge(key, "")
        pipe.process.setProgram(str(self.folder / "missing-service.exe"))
        self.tasks.start(key, "First request")
        until(lambda: not self.tasks.busy)
        self.assertFalse(pipe.pending)
        self.assertEqual(self.store.messages(key)[-1]["status"], "failed")
        self.tasks.start(key, "Next request")
        until(lambda: not self.tasks.busy)
        self.assertEqual(self.store.messages(key)[-1]["status"], "complete")

    def test_two_processes(self):
        project = self.folder / "Мой проект"
        project.mkdir()
        key = self.store.project(project)
        a, b = [self.store.create(key, Model("mock")) for _ in range(2)]
        self.store.update(a, draft="Only A")
        self.tasks.visible = lambda c: c == b
        proof = []
        self.tasks.completed.connect(lambda *args: proof.append(args))
        self.tasks.start(a, "Red project", preserve=True)
        self.tasks.start(b, "Blue project")
        self.assertEqual(len(self.tasks.running), 2)
        with self.assertRaises(ValueError):
            self.tasks.start(a, "wrong")
        until(lambda: len(proof) == 2)
        for k in (a, b):
            self.assertEqual(
                self.store.messages(k)[-1]["status"], "complete", self.store.messages(k)[-1]["text"]
            )
        self.assertNotIn("Blue project", self.store.messages(a)[-1]["text"])
        self.assertIn("Red project", self.store.messages(a)[-1]["text"])
        self.assertTrue(self.store.chat(a).unread)
        self.assertFalse(self.store.chat(b).unread)
        self.assertEqual(self.store.chat(a).draft, "Only A")
        self.tasks.start(b, "Second question")
        until(lambda: not self.tasks.busy)
        self.assertEqual(self.store.messages(b)[-1]["status"], "complete", self.store.messages(b)[-1]["text"])

    def test_local_tool_result_and_answer_projection(self):
        import json
        from hashlib import sha256

        from PySide6.QtCore import QObject

        from windows.agent import Workspace
        from windows.fixture import page

        def plan(replies, url):
            if not replies:
                return "list_projects", {}
            if len(replies) == 1:
                if replies[0].get("projects", [{}])[0].get("name") != "Workshop":
                    return "Invalid project scope"
                return "create_task", dict(
                    title="Independent", project_path=replies[0]["projects"][0]["path"]
                )
            if len(replies) == 2:
                if replies[1].get("status") != "new":
                    return "Child was started automatically"
                return "task_status", dict(conversation_id=replies[1]["id"])
            if len(replies) == 3:
                if replies[2].get("status") != "new":
                    return "Missing child"
                return "offer_continuation", dict(next_step="Check the budget")
            return "Only this answer" if replies[-1].get("saved") else "Unknown"

        with page(plan) as url:
            project = self.folder / "Workshop"
            project.mkdir()
            (project / "demo.txt").write_bytes(b"demo")
            self.store.set(
                "api_connections", dict(test=dict(endpoint=url + "v1", format="chat_completions", tools=True))
            )
            self.store.set("consent", True)
            key = self.store.create(self.store.project(project), Model("api", "test", connection="test"))
            self.store.update(
                key,
                attachments=[
                    dict(kind="files", spec=dict(path="demo.txt", sha256=sha256(b"demo").hexdigest()))
                ],
            )
            host = QObject()
            self.addCleanup(host.deleteLater)
            host.store = self.store
            host.tasks = self.tasks
            host.refresh_nav = lambda: None
            host.chat_changed = lambda k: None
            host.closing = False
            router = Workspace(host)
            self.tasks.tool.connect(router.receive)
            turn = self.tasks.start(key, "Test")
            until(lambda: not self.tasks.busy)
            msg = self.store.messages(key)[-1]
            self.assertEqual(msg["text"], "Only this answer")
            self.assertEqual(json.loads(msg["detail"])["turn_reference"]["run_id"], turn)
            self.assertEqual(self.store.get("continue." + key)["text"], "Check the budget")
            self.assertFalse(router.calls or router.spawned)
            self.assertEqual(len(self.store.chats()), 1)
            router.close()

    def test_no_accidental_cloud_turn(self):
        key = self.store.create()
        with self.assertRaises(ValueError):
            self.tasks.start(key, "No")
        self.assertFalse(self.tasks.bridges)
        self.assertFalse(self.store.messages(key))
        self.assertFalse(self.tasks.busy)

    def test_dead_worker_no_replay(self):
        key = self.store.create(model=Model("mock"))
        self.tasks.start(key, "not delivered")
        self.tasks.running[key].pipe.process.kill()
        until(lambda: not self.tasks.running)
        self.assertEqual(self.store.messages(key)[-1]["status"], "unknown")
        self.assertEqual(len(self.store.messages(key)), 2)

    def test_disk_failure_keeps_exact_answer_without_replay(self):
        from sqlite3 import OperationalError
        from unittest.mock import patch

        key = self.store.create(model=Model("mock"))
        notices = []
        done = []
        self.tasks.warning.connect(lambda k, v: notices.append(k))
        self.tasks.completed.connect(lambda *args: done.append(args))
        with patch.object(self.store, "finish", side_effect=OperationalError("disk full")):
            turn = self.tasks.start(key, "Test local save")
            until(lambda: notices)
        self.assertFalse(done)
        run = self.tasks.running[key]
        self.assertTrue(run.done and run.text)
        self.tasks.persist(key, "unrelated")
        self.assertTrue(run.unsaved)
        self.tasks.persist(key, turn)
        self.tasks.persist(key, turn)
        self.assertEqual(len(self.store.messages(key)), 2)
        self.assertEqual(self.store.messages(key)[-1]["text"], run.text)
        self.assertEqual(done, [(key, turn, "complete")])
        self.assertFalse(self.tasks.busy)
