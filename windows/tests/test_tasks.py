import os
import time
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

from windows.storage import Model, Profile, Store
from windows.tasks import Tasks


def steer_receipt(payload):
    return dict(schema="proto_mind.task_update.v1", request_id=payload["request_id"],
                conversation_id=payload["conversation_id"], message_id=payload["message_id"],
                status="accepted", text_sha256=sha256(payload["text"].encode()).hexdigest(),
                attachments=payload.get("attachments"))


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

    def test_progress_is_interleaved_with_corrections_and_survives_completion(self):
        from windows import language
        from windows.chat_activity import activity_text, live_items, live_log, segments, stream_tail
        from windows.tasks import Execution

        class Pipe:
            @staticmethod
            def request(method, payload, callback):
                callback(steer_receipt(payload), None)

        self.addCleanup(language.use, language.current)
        language.use("en")
        self.store.set("consent", True)
        key = self.store.create(model=Model("mock"))
        chat = self.store.chat(key)
        turn = self.store.begin(chat, "Initial")
        run = self.tasks.running[key] = Execution(chat, turn, Pipe(), steering="token")
        initial = dict(id="c:1", kind="commentary", text="Inspecting the toolbar")
        first = dict(id="tool:one", kind="tool", tool_kind="commandExecution", tool_id="one", status="completed")
        item = dict(id="one", kind="commandExecution", status="completed", command="NOT A CAPTION",
                    activity=dict(en="Reading Toolbar.swift", ru="Чтение Toolbar.swift"))
        log = dict(schema="proto_mind.native_work_log.v1", id="example", public_only=True,
                   entries=[initial, first], stage="working")
        self.tasks._event(key, dict(event="agent_activity", request_id=turn, item=item))
        self.tasks._event(key, dict(event="work_log", request_id=turn, log=log))
        self.assertEqual(activity_text(live_log(run), live_items(run)), "Reading Toolbar.swift")
        self.tasks.steer(key, "Also narrow windows")
        rows = self.store.messages(key)
        seq = rows[-1]["seq"]
        self.assertEqual(segments(rows, run)[turn, seq], ["Inspecting the toolbar", "Reading Toolbar.swift"])
        language.use("ru")
        self.assertEqual(activity_text(live_log(run), live_items(run)), "Чтение Toolbar.swift")
        run.text = "Draft"
        self.tasks.steer(key, "Keep button sizes")
        live = self.store.messages(key)
        next_seq = live[-1]["seq"]
        self.assertEqual(stream_tail(run), str(next_seq))
        later = dict(id="commentary:earlier-answer:x", kind="commentary", text="Draft")
        status = dict(id="c:3", kind="commentary", text="Checking narrow windows")
        final_log = {**log, "entries": [initial, first, later, status]}
        self.tasks._event(key, dict(event="answer_reset", request_id=turn))
        self.tasks._event(key, dict(event="work_log", request_id=turn, log=final_log))
        self.assertIsNone(stream_tail(run))
        self.assertEqual(segments(live, run)[turn, next_seq], ["Draft"])
        self.tasks._finish(run, dict(conversation_id=key, text="Done", work_log=final_log,
                                     agent_run=dict(items=[item])), None)
        saved = self.store.messages(key)
        projected = segments(saved, None)
        self.assertEqual(projected[turn, seq], ["Inspecting the toolbar", "Чтение Toolbar.swift"])
        self.assertEqual(projected[turn, next_seq], ["Draft"])
        self.assertEqual(projected[turn, saved[-1]["seq"]], ["Checking narrow windows"])
        self.assertEqual([m["content"] for m in self.store.history(key)],
                         ["Initial", "Also narrow windows", "Keep button sizes", "Done"])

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

    def test_viewer_ownership_stop_expiry_and_late_callbacks(self):
        from PySide6.QtGui import QImage
        from windows.action_preview import Observation

        a, b = [self.store.create(model=Model("mock")) for _ in range(2)]
        self.tasks.start(a, "First")
        self.tasks.start(b, "Second")
        first, second = self.tasks.running[a], self.tasks.running[b]
        frame = QImage(64, 32, QImage.Format_RGB32)
        frame.fill(0xff0088ff)
        obs = Observation("screen", "Private test target", "inspect", frame, region=(-400, 30, 320, 120))
        item = obs.stepped("click", (-320, 90))
        self.assertEqual(item.marker, (0.25, 0.5))
        self.assertIsNone(obs.stepped("click", (0, 0)).marker)
        self.assertIsNone(item.stepped("type", None).marker)
        self.tasks.show_preview(first, item)
        self.assertIsNone(second.preview)
        self.tasks._event(a, dict(request_id=first.turn, event="computer_preview", frame="PRIVATE"))
        self.assertEqual(first.log, [])
        self.tasks.show_preview(second, Observation("browser", "example.invalid", "open", updated=time.monotonic() - 46))
        self.tasks.flush()
        self.assertIsNone(second.preview)
        self.assertIs(first.preview, item)
        self.tasks.stop(a)
        self.assertIsNone(first.preview)
        self.tasks.show_preview(first, item)
        self.assertIsNone(first.preview)
        self.tasks.show_preview(second, obs)
        until(lambda: not self.tasks.busy)
        self.tasks.show_preview(second, obs)
        self.assertIsNone(second.preview)
        self.assertNotIn("Private test target", repr(self.store.messages(b)))

    def test_follow_up_inspection_preserves_only_a_recent_same_page_click(self):
        from dataclasses import replace
        from windows.action_preview import Observation

        viewport = (3, 142, 890, 420)
        click = Observation.page("tab", "example.test", "click", viewport, None, [0.25, 0.6])
        inspect = Observation.page("tab", "example.test", "inspect", viewport, click)
        self.assertIsNone(inspect.marker)
        painted = inspect.painted(None, "example.test", viewport)
        self.assertEqual(painted.action, "click")
        self.assertEqual(painted.marker, (0.25, 0.6))
        for changed in [(4, 142, 890, 420), (3, 98, 890, 420), (3, 142, 910, 420)]:
            self.assertIsNone(inspect.painted(None, "example.test", changed).marker)
            self.assertIsNone(Observation.page("tab", "example.test", "inspect", changed, click).hit)
        self.assertIsNone(Observation.page("other", "example.test", "inspect", viewport, click).hit)
        expired = replace(click, hit=(click.hit[0], time.monotonic() - 3))
        self.assertIsNone(Observation.page("tab", "example.test", "inspect", viewport, expired).hit)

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

    def test_preparation_stop_consumes_no_grant_and_restores_only_its_draft(self):
        from windows.tests.test_task_flow import Inert

        self.tasks.factory = Inert
        self.store.set("consent", True)
        for new_draft in ("", "I started a different draft"):
            key = self.store.create(model=Model("codex"))
            self.store.update(key, full=True, draft="Dispatch test")
            self.tasks.start(key, "Dispatch test")
            pipe = self.tasks.running[key].pipe
            self.assertEqual(pipe.requests[-1][0], "agent_access")
            if new_draft:
                self.store.update(key, draft=new_draft)
            self.tasks.stop(key)
            self.assertNotIn(key, self.tasks.running)
            pipe.finish({"token":"late"})
            self.assertEqual([r[0] for r in pipe.requests], ["agent_access"])
            self.assertEqual(self.store.chat(key).draft, new_draft or "Dispatch test")
            self.assertEqual(self.store.messages(key)[-1]["status"], "stopped")

    def test_bridge_confirms_stop_before_dispatch_without_overwriting_a_new_draft(self):
        from windows.tests.test_task_flow import Inert

        self.tasks.factory = Inert
        self.store.set("consent", True)
        for new in ("", "Newer draft"):
            key = self.store.create(model=Model("mock"))
            self.store.update(key, draft="Original")
            self.tasks.start(key, "Original")
            run = self.tasks.running[key]
            self.assertTrue(run.sent)
            self.tasks.stop(key)
            if new:
                self.store.update(key, draft=new)
            run.pipe.finish({"cancel_requested": True})
            run.pipe.pending.pop(run.turn)(None, {"cancelled": True, "before_dispatch": True})
            self.assertNotIn(key, self.tasks.running)
            self.assertEqual(self.store.chat(key).draft, new or "Original")
            self.assertEqual(self.store.messages(key)[-1]["status"], "stopped")

    def test_unconfirmed_stop_and_late_steering_never_affect_next_execution(self):
        from unittest.mock import patch
        from windows.tests.test_task_flow import Inert

        self.tasks.factory = Inert
        self.store.set("consent", True)
        key = self.store.create(model=Model("mock"))
        self.tasks.start(key, "Original")
        run = self.tasks.running[key]
        run.steering, run.control = "ready", True
        for field in ("request_id", "conversation_id", "message_id", "text_sha256", "attachments", "schema"):
            self.tasks.steer(key, "Pending reply")
            result = steer_receipt(run.pipe.requests[-1][1])
            result[field] = "wrong"
            run.pipe.finish(result)
            self.assertEqual(self.store.messages(key)[-1]["pending"], -1)
            self.assertFalse(run.operator_updates)
        self.tasks.steer(key, "External text",preserve=True)
        run.pipe.finish(steer_receipt(run.pipe.requests[-1][1]))
        self.assertFalse(run.operator_updates)
        with patch.object(run.pipe, "request", side_effect=RuntimeError("closed")):
            self.tasks.stop(key)
        self.assertFalse(run.stopping)
        self.tasks.stop(key)
        run.pipe.finish(None)
        self.assertFalse(run.stopping)
        self.assertEqual(run.steering, "ready")
        self.tasks.steer(key, "Late reply")
        receipt = steer_receipt(run.pipe.requests[-1][1])
        callback = run.pipe.pending.pop(run.pipe.requests[-1][2])
        self.tasks._finish(run, None, {"message": "ended"})
        run.pipe.pending.clear()
        self.tasks.start(key, "A new request")
        self.store.update(key, draft="Keep this")
        callback(receipt, None)
        self.assertFalse(run.operator_updates)
        self.assertEqual(self.store.chat(key).draft, "Keep this")
        self.assertIsNot(self.tasks.running[key], run)
        self.tasks.running[key].pipe.pending.clear()
        self.tasks._finish(self.tasks.running[key], None, {"message":"cleanup"})

    def test_dead_worker_no_replay(self):
        key = self.store.create(model=Model("mock"))
        self.tasks.start(key, "not delivered")
        self.tasks.running[key].pipe.process.kill()
        until(lambda: not self.tasks.running)
        self.assertEqual(self.store.messages(key)[-1]["status"], "unknown")
        self.assertEqual(len(self.store.messages(key)), 2)

    def test_invalid_bridge_frame_resolves_every_pending_request_once(self):
        from unittest.mock import patch
        from windows.bridge import Bridge

        for payload in (b'{"id":[],"result":{}}', b'{"event":"delta","request_id":{}}',
                        b'{"id":"a"}', b'{"id":"a","error":"broken"}'):
            replies = []
            bridge = Bridge(self.profile)
            bridge.pending = {k: (lambda value, err, key=k: replies.append((key, value, err))) for k in ("a", "b")}
            bridge.data.extend(payload + b'\n{"id":"a","result":true}\n')
            with patch.object(bridge.process, "readAllStandardOutput", return_value=b""):
                bridge._read()
                bridge._finished()
            self.assertEqual([k for k, _, _ in replies], ["a","b"])
            self.assertTrue(all(val is None and err["unknown"] for _,val,err in replies))
            self.assertTrue(bridge.shutting)
            bridge.dispose()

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
