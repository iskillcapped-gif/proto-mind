"""No credentials. These checks use a disposable local PM bridge or an inert pipe."""

from __future__ import annotations

from hashlib import sha256
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from windows.storage import Model, Profile, Store
from windows.tasks import Tasks
from windows.task_flow import turn_ref
from windows.tests.test_tasks import dispose, until


class Inert(QObject):
    progress = Signal(object)

    def __init__(self, profile, account, parent):
        super().__init__(parent)
        self.account = account
        self.shutting = False
        self.pending = {}
        self.requests = []

    def request(self, method, params, callback, *, key=None):
        request = key or str(uuid4())
        self.pending[request] = callback
        self.requests.append((method, params, request))
        return request

    def finish(self, data, error=None):
        self.pending.pop(self.requests[-1][2])(data, error)

    def close(self):
        self.shutting = True

    dispose = close
    shutdown = close


class FlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory(prefix="proto-native-checks-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.profile = Profile(self.root / "pm")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.project = self.store.project(self.folder)
        self.key = self.store.create(self.project, Model("mock"))
        self.tasks = Tasks(self.store)
        self.addCleanup(dispose, self.tasks)
        self.flow = self.tasks.flow

    def test_queue_waits_for_steering_and_live_controls_in_either_order(self):
        from windows.tests.test_tasks import steer_receipt

        self.tasks.factory = Inert
        self.store.set("consent", True)
        for case in ("accepted", "steer_first", "control_first", "unknown", "paused", "edited", "access"):
            with self.subTest(case=case):
                key = self.store.create(model=Model("mock"))
                self.tasks.start(key, "Initial")
                run = self.tasks.running[key]
                run.steering = "ready"
                pipe = run.pipe
                self.flow.enqueue(key, "Next")
                self.tasks.steer(key, "Correction")
                _, payload, correction = pipe.requests[-1]
                receipt = steer_receipt(payload)
                if case in ("steer_first", "control_first"):
                    run.flow["features"] = ["terminals"]
                    self.flow.live(run, "terminals", lambda *_: None)
                    control = pipe.requests[-1][-1]
                pipe.pending.pop(run.turn)({"conversation_id": key, "text": "First answer"}, None)
                self.store.update(key, draft="New unsent text")
                self.app.processEvents()
                self.assertNotIn(key, self.tasks.running)
                self.assertIn(key, self.flow.leases)
                if case == "paused":
                    self.flow.pause(key)
                elif case == "edited":
                    self.flow.edit(key, self.flow.queue(key)[0], text="Different")
                elif case == "access":
                    self.store.invalidate(key)
                elif case == "unknown":
                    receipt["status"] = "unknown"
                elif case == "control_first":
                    pipe.pending.pop(control)({}, None)
                    self.app.processEvents()
                    self.assertNotIn(key, self.tasks.running)
                done = pipe.pending.pop(correction)
                done(receipt, None)
                done(receipt, None)
                self.app.processEvents()
                if case == "steer_first":
                    self.assertNotIn(key, self.tasks.running)
                    pipe.pending.pop(control)({}, None)
                    self.app.processEvents()
                if case in ("accepted", "steer_first", "control_first"):
                    self.assertEqual(self.tasks.running[key].prompt, "Next")
                    self.assertEqual(len([m for m, _, _ in pipe.requests if m == "process"]), 2)
                    self.assertFalse(self.flow.queue(key))
                    self.tasks.stop(key)
                    self.tasks._finish(self.tasks.running[key], None, {"message": "Done"})
                else:
                    self.assertNotIn(key, self.tasks.running)
                    self.assertNotIn(key, self.flow.leases)
                    self.assertEqual(len(self.flow.queue(key)), 1)
                self.assertEqual(self.store.chat(key).draft, "New unsent text")

    def test_queue_edits_reorder_delete_and_keep_later_draft(self):
        key = self.key
        self.tasks.start(key, "First")
        for text in ("Remove", "Second", "Priority"):
            self.store.update(key, draft=text)
            self.flow.enqueue(key, text)
            self.assertFalse(self.store.chat(key).draft)
        remove, second, priority = self.flow.queue(key)
        self.flow.edit(key, remove, remove=True)
        self.flow.edit(key, priority, move=-1)
        self.flow.edit(key, second, text="Third")
        with self.assertRaises(ValueError):
            self.flow.edit(key, second, remove=True)
        with self.assertRaises(ValueError):
            self.flow.enqueue(key, "/clear")
        self.store.update(
            key, draft="This stays", attachments=[{"spec": {"path": "unsent"}, "kind": "files"}]
        )
        until(lambda: not self.tasks.busy and not self.flow.queue(key))
        chat = self.store.chat(key)
        self.assertEqual(chat.draft, "This stays")
        self.assertEqual(chat.attachments[0]["spec"]["path"], "unsent")
        self.assertEqual(
            [row["text"] for row in self.store.messages(key) if row["role"] == "user"],
            ["First", "Priority", "Third"],
        )
        self.assertFalse(self.flow.armed(chat))

    def test_cancel_changed_settings_and_restart_never_replay(self):
        key = self.key
        self.tasks.start(key, "X")
        self.flow.enqueue(key, "Queued")
        self.tasks.stop(key)
        until(lambda: not self.tasks.busy)
        self.assertEqual(self.flow.queue(key)[0]["text"], "Queued")
        self.assertFalse(self.flow.armed(self.store.chat(key)))
        other = self.store.create(self.project, Model("mock"))
        self.tasks.start(other, "One")
        self.flow.enqueue(other, "Two")
        self.store.update(other, model=Model("mock", "changed"))
        until(lambda: not self.tasks.busy)
        self.assertFalse(self.flow.armed(self.store.chat(other)))
        self.assertEqual(self.flow.queue(other)[0]["text"], "Two")
        self.assertEqual(len(self.store.messages(other)), 2)
        separate = Tasks(self.store)
        self.addCleanup(dispose, separate)
        QApplication.processEvents()
        self.assertFalse(separate.busy)
        self.assertFalse(separate.flow.armed(self.store.chat(key)))
        separate.flow.resume(key)
        until(lambda: not separate.busy)
        self.assertFalse(self.flow.queue(key))
        self.assertEqual(self.store.messages(key)[-2]["text"], "Queued")

    def test_recovery_links_one_answer_and_preserves_interruption(self):
        key = self.store.create(self.project, Model("codex", account="one"))
        source = self.store.begin(self.store.chat(key), "Hello", mode="chat")
        self.store.finish(key, source, "unknown", "timeout", detail={"access_mode": "chat"})
        chat = self.store.chat(key)
        ref = turn_ref(chat, self.store.messages(key)[-1])
        self.assertEqual(ref["run_id"], source)
        value = dict(ref, status="recovered", text="Done", input_sha256="bad", usage={"used": 1212})
        with self.assertRaises(ValueError):
            self.store.recover_answer(chat, ref, value)
        value["input_sha256"] = sha256(b"Hello").hexdigest()
        self.store.recover_answer(chat, ref, value)
        self.assertEqual([r["role"] for r in self.store.messages(key)], ["user", "notice", "assistant"])
        self.assertEqual(self.store.messages(key)[-1]["status"], "unknown")
        self.assertEqual(self.flow.latest(chat)[1], {"used": 1212})
        with self.assertRaises(ValueError):
            self.store.recover_answer(chat, ref, value)
        self.store.update(key, model=Model("codex", account="two"))
        self.assertIsNone(turn_ref(self.store.chat(key), self.store.messages(key)[-1]))

    def test_late_question_requires_the_original_chat_generation(self):
        self.tasks.factory = Inert
        self.store.set("consent", True)
        for change in (False, True):
            key = self.store.create(self.project, Model("codex", "gpt-6.2-sol", "low"))
            self.tasks.start(key, "Test question")
            run = self.tasks.running[key]
            run.steering = "active"
            run.flow["features"] = ["ask"]
            got = []
            self.flow.live(run, "ask", lambda data, err: got.append((data, err)), text="How?")
            run.pipe.pending.pop(run.turn)(None, {"unknown": True, "message": "Disconnect"})
            if change:
                self.store.invalidate(key)
            run.pipe.finish({"text": "Private response"})
            self.assertEqual(key in self.flow.outputs, not change)
            self.assertEqual(got[0][0] is None, change)

    def test_project_controls_bound_to_one_turn(self):
        self.tasks.factory = Inert
        self.store.set("consent", True)
        key = self.store.create(self.project, Model("codex", "gpt-6.2-sol", "low"))
        self.flow.project(key, True)
        self.tasks.start(key, "Test project")
        run = self.tasks.running[key]
        pipe = run.pipe
        self.assertEqual(pipe.requests[-1][1]["mode"], "project")
        pipe.finish({"token": "test-grant"})
        request = pipe.requests[-1][1]
        self.assertEqual(request["access_mode"], "project")
        self.assertNotIn("workspace_tools_version", request)
        self.assertNotIn("windows_screen_tools", request)

        def event(name, **fields):
            pipe.progress.emit(dict(request_id=run.turn, event=name, conversation_id=key, **fields))

        event("steering_ready", token="active")
        event(
            "codex_controls",
            run_id=run.turn,
            mode="project",
            capabilities=["switch", "ask"],
            account_ref="proof",
        )
        event("codex_approval", details="Private request", challenge="local")
        self.assertEqual(run.flow["approval"]["challenge"], "local")
        self.flow.live(run, "switch", lambda *_: None, model="gpt-6.3-astra", effort="high")
        request = pipe.requests[-1][1]
        self.assertEqual(
            (request["conversation_id"], request["request_id"], request["token"]), (key, run.turn, "active")
        )
        pipe.finish(dict(status="applied", model="gpt-6.3-astra", effort="high"))
        self.assertIn("astra", run.flow["applied"])
        self.assertEqual(self.store.chat(key).model.model, "gpt-6.2-sol")
        event("codex_approval_closed")
        self.assertNotIn("approval", run.flow)
        self.assertFalse(run.log)
        pipe.pending.pop(run.turn)(None, {"unknown": True, "message": "Disconnect"})
        self.assertNotIn("Private request", str(self.store.messages(key)))
        self.assertNotIn("test-grant", str(self.store.messages(key)))
        with self.assertRaises(ValueError):
            self.flow.live(run, "ask", lambda *_: None, text="Late")
        self.store.update(key, model=Model("codex", "gpt-6.3-astra"))
        self.assertEqual(self.flow.mode(self.store.chat(key)), "chat")

    def test_fork_has_own_window_no_empty_listing_and_no_inherited_access(self):
        self.tasks.factory = Inert
        self.store.set("consent", True)
        parent = self.store.create(self.project, Model("codex", "gpt-6.2-sol"))
        self.store.update(parent, full=True)
        source = self.store.begin(self.store.chat(parent), "Original", mode="full_access")
        self.store.finish(parent, source, "complete", "Ready", detail={"access_mode": "full_access"})
        ref = turn_ref(self.store.chat(parent), self.store.messages(parent)[-1])
        selected = []
        self.flow.fork(parent, ref, False, lambda child, err: selected.append((child, err)))
        pipe = self.tasks.bridges[parent]
        self.assertEqual(pipe.requests[-1][1]["run_id"], source)
        pipe.finish(dict(ref, status="completed"))
        child, err = selected[0]
        self.assertIsNone(err)
        self.assertFalse(self.store.chat(child).full)
        self.assertNotIn(child, [c.id for c in self.store.chats()])
        with self.assertRaises(ValueError):
            self.tasks.start(child, "Alternate")
        self.store.update(child, full=True)
        self.tasks.start(child, "Alternate")
        pipe = self.tasks.running[child].pipe
        pipe.finish({"token": "new-grant"})
        self.assertEqual(pipe.requests[-1][1]["branch_from"], ref)
        self.assertIn(child, [c.id for c in self.store.chats()])
        self.assertEqual(len(self.store.messages(parent)), 2)
        pipe.finish(None, {"message": "test"})

    def test_bridge_preserves_large_windows_ids_in_nested_events(self):
        from windows.bridge import Bridge

        bridge = Bridge(self.profile, parent=self.tasks)
        received = []
        bridge.progress.connect(lambda frame: self.tasks.tool.emit(None, frame))
        self.tasks.tool.connect(lambda _, frame: received.append(frame))
        event = {"event": "workspace_tool", "project": {"dev": 2**64 - 2, "ino": 2**89 + 47}}
        bridge.progress.emit(event)
        self.assertEqual(received, [event])

    def test_excerpt_confirmation_merges_the_latest_attachments_and_rechecks_scope_and_limits(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from windows.files import attach_result, MAX_CONTEXT_FILE_CHARS, MAX_CONTEXT_FILES

        host = SimpleNamespace(store=self.store, closing=False, chat_changed=lambda *_: None)
        key = self.key
        data = dict(path="large.txt", sha256="a" * 64, characters=MAX_CONTEXT_FILE_CHARS + 1)
        path = self.folder / data["path"]

        def image_arrives(*_):
            attach_result(host, key, Path("image.png"), {"image": dict(path="image.png", size_bytes=120)}, None)
            self.store.update(key, draft="Keep this draft")
            return True

        with patch("windows.files.ask", image_arrives):
            self.assertTrue(attach_result(host, key, path, data, None))
            self.assertTrue(attach_result(host, key, path, data, None))
        self.assertEqual([item["name"] for item in self.store.chat(key).attachments], ["image.png", "large.txt"])
        self.assertEqual(self.store.chat(key).draft, "Keep this draft")
        many = [dict(name=str(i), kind="files", spec=dict(path=str(i))) for i in range(MAX_CONTEXT_FILES)]
        for change in ({"attachments": many}, {"archived": True}):
            def changed(*_):
                self.store.update(key, **change)
                return True

            with patch("windows.files.ask", changed), self.assertRaises(ValueError):
                attach_result(host, key, path, data, None)
            self.assertEqual(self.store.chat(key).attachments, many)

    def test_file_page_nested_fuzzy_atomic_replace_and_stale_attachment(self):
        from types import SimpleNamespace
        from windows.files import FilePage

        folder = self.folder / "Sources"
        folder.mkdir()
        source = folder / "FoldingWindowPreview.swift"
        source.write_text("old")
        # Stage on the same volume outside the watched folder. Creating the
        # temporary file must not race the observer before the actual rename.
        replacement = self.root / "replacement.swift"
        replacement.write_text("new")
        host = SimpleNamespace(
            tasks=self.tasks,
            store=self.store,
            closing=False,
            chat_changed=lambda *_: None,
            toast=lambda *_: None,
        )
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        page = FilePage(SimpleNamespace(host=host), self.key)
        page.setParent(parent)
        until(lambda: page.listing.count() == 1)
        page.filter.setText("flwndprv")
        until(lambda: page.listing.count() == 1 and "FoldingWindow" in page.listing.item(0).text())
        page.activate(page.listing.item(0))
        until(lambda: page.preview_data is not None)
        page.attach()
        original = self.store.chat(self.key).attachments
        replacement.replace(source)
        until(lambda: page.preview_data.get("preview") == "new", timeout=5)
        self.assertIn("-old", page.updates.change["patch"])
        self.assertEqual(original, self.store.chat(self.key).attachments)
        source.write_text("newer")
        until(lambda: page.preview_data.get("preview") == "newer", timeout=5)
        page.close_preview()
        self.assertFalse(page.updates.watcher.files())
        self.assertFalse(page.updates.watcher.directories())

    @unittest.skipUnless(os.getenv("PM_CODEX_LOOPBACK") == "1" and shutil.which("codex"), "local CLI opt-in")
    def test_real_qprocess_and_cli(self):
        from windows.bridge import Bridge

        class FixtureBridge(Bridge):
            def __init__(self, *args):
                super().__init__(*args)
                cmd = self.process.arguments()
                i = cmd.index("-m")
                cmd[i : i + 2] = [
                    "-c",
                    """
import functools
from proto_mind import native_bridge as b
from proto_mind.tests.codex_transport import FixtureSubscription
b.NativeBackend = functools.partial(b.NativeBackend, subscription_factory=FixtureSubscription)
b.main()
""",
                ]
                self.process.setArguments(cmd)

        self.tasks.factory = FixtureBridge
        self.store.set("consent", True)
        key = self.store.create(self.project, Model("codex", "gpt-6.2-sol", "low"))
        self.flow.project(key, True)
        self.tasks.start(key, "Do the check")
        run = self.tasks.running[key]
        try:
            until(
                lambda: (
                    (self.root / "ready").exists()
                    and "switch" in run.flow.get("features", ())
                    or key not in self.tasks.running
                )
            )
            self.assertIn(key, self.tasks.running, self.store.messages(key)[-1]["text"][:220])
            calls = []

            def response(data, error):
                calls.append((data, error))

            self.flow.live(run, "switch", response, model="gpt-6.3-astra", effort="high")
            until(lambda: len(calls) == 1)
            self.assertIsNone(calls[-1][1])
            self.assertEqual(calls[-1][0]["status"], "applied")
            self.assertEqual(self.store.chat(key).model.model, "gpt-6.2-sol")
            self.flow.live(run, "ask", response, text="What's next?")
            until(lambda: len(calls) == 2)
            self.assertIsNone(calls[-1][1])
            self.assertEqual(self.flow.outputs[key][1], "Reply 2")
            self.flow.enqueue(key, "Check again")
        finally:
            (self.root / "proceed").touch()
        until(lambda: not self.tasks.busy and not self.flow.armed(self.store.chat(key)))
        self.assertEqual((self.folder / "probe.txt").read_text(), "expected")
        self.assertEqual(
            [m["text"] for m in self.store.messages(key) if m["role"] == "assistant"], ["Reply 3", "Reply 4"]
        )
        ref, usage = self.flow.latest(self.store.chat(key))
        self.assertEqual(usage["used"], 12014)
        self.flow.manage(key, "compact", ref, response)
        until(lambda: len(calls) == 3)
        self.assertIsNone(calls[-1][1])
        self.assertEqual(calls[-1][0]["status"], "compacted")
        self.assertIsNone(self.flow.latest(self.store.chat(key))[1])
