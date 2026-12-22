"""Private loopback only. No installed iPhone, tailnet or cloud credential needed."""

import json
import os
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import ANY, Mock
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from windows.private_http import parse
from windows.remote import Companion, Refused, digest, milliseconds
from windows.storage import Model, Profile, Store, encode
from windows.tests.qt_lifetime import dispose


class Phones(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        profile = Profile(Path(temp.name).resolve() / "PM")
        profile.prepare()
        self.db = Store(profile)
        self.addCleanup(self.db.close)
        self.host = QObject()
        self.addCleanup(dispose, self.host)
        self.host.tasks = Mock(running={})
        self.host.tasks.flow.mode.return_value = "chat"
        self.host.chat_changed = Mock()
        self.host.refresh_nav = Mock()
        self.host.closing = False
        self.host.store = self.db
        self.key = self.db.create(model=Model("mock"), title="Share")
        self.hidden = self.db.create(model=Model("mock"), title="Do not share")
        self.conn = Companion(self.host)
        self.addCleanup(self.conn.stop)
        self.assertFalse(self.conn.active)
        self.address = "https://example-device.test-tailnet.ts.net"
        self.conn.start(self.address, port=0)
        self.conn.pair()
        self.token = secrets.token_hex(32)
        self.auth = "Bearer " + self.token
        self.device = str(uuid4())
        self.body = encode(
            dict(version=1, code=self.conn.code, name="Test", deviceID=self.device.upper(), token=self.token)
        ).encode()
        self.conn.share(self.db.chat(self.key), True)

    def approved(self):
        self.assertEqual(self.conn.enroll(self.body)[0], 202)
        self.conn.approve(self.device)
        self.assertEqual(self.conn.authenticate(self.auth), self.device)

    def command(self, **values):
        opts = dict(
            id=str(uuid4()).upper(),
            conversationID=self.key.upper(),
            createdAt=milliseconds(),
            kind="send",
            text="A / B",
        )
        return encode({**opts, **values}).encode()

    def test_real_http(self):
        port = self.conn.http.server.serverPort()

        def http(method, path, body=None, origin=False):
            h = HTTPConnection("127.0.0.1", port, timeout=3)
            headers = {"Content-Type": "application/json", "Authorization": self.auth}
            if origin:
                headers["Origin"] = "https://example.invalid"
            try:
                h.request(method, path, body, headers)
                r = h.getresponse()
                return r.status, json.loads(r.read())
            finally:
                h.close()

        def request(*args):
            with ThreadPoolExecutor(1) as pool:
                f = pool.submit(http, *args)
                while not f.done():
                    self.app.processEvents()
                    time.sleep(0.002)
                return f.result()

        self.assertEqual(request("GET", "/v1/status")[0], 401)
        self.assertEqual(request("POST", "/v1/pair", self.body)[0], 202)
        self.assertEqual(request("GET", "/v1/status")[0], 403)
        self.conn.approve(self.device)
        self.assertEqual(request("GET", "/v1/status")[0], 200)
        self.assertEqual(request("GET", "/v1/chats", None, True)[0], 400)
        self.assertEqual(len(request("GET", "/v1/chats")[1]["chats"]), 1)
        self.assertEqual(request("GET", "/v1/chats/" + self.hidden)[0], 404)
        raw = self.command()
        status, result = request("POST", "/v1/commands", raw)
        self.assertEqual((status, result["status"], result["fingerprint"]), (200, "accepted", digest(raw)))
        self.assertEqual(request("GET", "/v1/commands/" + result["id"])[1], result)
        self.assertEqual(request("POST", "/v1/commands", raw)[1], result)
        self.assertEqual(request("POST", "/v1/commands", raw.replace(b"A / B", b"C"))[0], 409)
        self.host.tasks.start.assert_called_once()
        self.assertTrue(self.host.tasks.start.call_args.kwargs["preserve"])
        self.conn.revoke(self.device)
        self.assertFalse(self.host.tasks.start.call_args.kwargs["authorized"]())
        self.assertEqual(request("GET", "/v1/status")[0], 401)

    def test_expired_and_invalid(self):
        self.conn.expires = milliseconds() - 1
        with self.assertRaises(Refused):
            self.conn.enroll(self.body)
        self.conn.stop()
        for address in (
            "http://localhost",
            "https://wrong.example.com",
            "https://x.y.ts.net/hello",
            "https://x.y.ts.net@other",
        ):
            with self.assertRaises(ValueError):
                self.conn.start(address, port=0)
        valid = b"GET /v1/status HTTP/1.1\r\nHost: localhost\r\n"
        self.assertIsNone(parse(valid))
        for rest in (
            b"Content-Length: 1",
            b"Content-Length: -1",
            b"Transfer-Encoding: chunked",
            b"Host: second",
        ):
            with self.assertRaises(ValueError):
                parse(valid + rest + b"\r\n\r\n")

    def test_access_and_unknown(self):
        self.approved()
        self.host.tasks.start.side_effect = OSError()
        raw = self.command()
        self.assertEqual(self.conn.execute(self.device, raw)["status"], "unknown")
        self.conn.stop()
        self.conn.start(self.address, port=0)
        self.assertEqual(self.conn.execute(self.device, raw)["status"], "unknown")
        self.host.tasks.start.assert_called_once()
        self.db.update(self.key, full=True)
        with self.assertRaises(Refused):
            self.conn.execute(self.device, self.command())
        self.conn.share(self.db.chat(self.key), True)
        cmd = self.command(kind="create", text="Чат")
        reply = self.conn.execute(self.device, cmd)
        created = self.db.chat(reply["createdConversationID"])
        self.assertFalse(created.full)
        self.assertEqual(created.title, "Чат")
        self.assertTrue(self.conn.chat(created.id))
        self.assertNotIn(self.token, encode(self.db.get("phone.devices")))

    def test_phone_stop_during_bridge_preflight_is_reported_as_stopped(self):
        from windows.bridge import Bridge
        from windows.remote import outcome_notice
        from windows.tasks import Tasks
        from windows.tests.test_tasks import dispose as dispose_tasks, until

        class GatedBridge(Bridge):
            def __init__(self, *args):
                super().__init__(*args)
                args = self.process.arguments()
                index = args.index("-m")
                args[index:index + 2] = ["-c", """
from proto_mind import native_bridge as bridge
original = bridge.NativeBackend._process
def gated(self, params, emit, request_id, turn):
    (self.state_dir / "test-preparing").touch()
    if not turn.cancelled.wait(15):
        raise RuntimeError("Test gate timed out")
    return original(self, params, emit, request_id, turn)
bridge.NativeBackend._process = gated
bridge.main()
"""]
                self.process.setArguments(args)

        self.approved()
        tasks = Tasks(self.db)
        self.addCleanup(dispose_tasks, tasks)
        self.host.tasks = self.conn.tasks = tasks
        tasks.factory = GatedBridge
        self.db.update(self.key, draft="Test preparation")
        tasks.start(self.key, "Test preparation")
        run = tasks.running[self.key]
        until(lambda: (self.db.profile.state / "test-preparing").exists())
        self.assertTrue(run.sent)
        response = self.conn.execute(self.device, self.command(kind="stop", text="", expectedRunID=run.turn))
        self.assertEqual(response["code"], "stop_requested")
        until(lambda: self.key not in tasks.running)
        page = self.conn.transcript(self.db.chat(self.key), None)
        self.assertEqual(page["messages"][-1]["role"], "report")
        self.assertEqual(page["messages"][-1]["text"], outcome_notice("stopped"))
        self.assertEqual(self.db.chat(self.key).draft, "Test preparation")

    def test_access_describes_current_task_without_granting_remote_project_edits(self):
        self.approved()
        chat = self.db.chat(self.key)
        self.assertEqual(self.conn.listing(chat)["accessMode"], "chat")
        self.host.tasks.flow.mode.return_value = "project"
        shown = self.conn.listing(chat)
        self.assertEqual(shown["accessMode"], "project")
        self.assertTrue(shown["remoteChatOnly"])
        self.assertFalse(shown["fullAccess"])
        with self.assertRaises(Refused):
            self.conn.execute(self.device, self.command(expectedAccessMode="chat"))
        self.host.tasks.start.assert_not_called()
        self.conn.execute(self.device, self.command(expectedAccessMode="project"))
        self.assertTrue(self.host.tasks.start.call_args.kwargs["chat_only"])
        self.host.tasks.flow.mode.return_value = "full_access"
        self.assertTrue(self.conn.listing(chat)["fullAccess"])
        self.assertEqual(self.conn.listing(chat)["accessMode"], "full_access")

    def test_terminal_notices_are_safe_paginated_and_never_downloadable(self):
        from windows.remote import LIMIT, outcome_notice

        self.approved()
        self.assertEqual(len({outcome_notice(status) for status in ("failed", "stopped", "unknown")}), 3)
        for i in range(17):
            chat = self.db.chat(self.key)
            turn = self.db.begin(chat, f"Question {i}")
            status = ("failed", "stopped", "unknown")[i % 3]
            self.assertTrue(self.db.finish(self.key, turn, status, "private diagnostics" + "x" * LIMIT))
        newest = self.conn.transcript(chat, None)
        self.assertEqual(newest["chat"]["status"], "needs_attention")
        older = self.conn.transcript(chat, newest["before"])
        all_rows = older["messages"] + newest["messages"]
        self.assertEqual(len({r["id"] for r in all_rows}), 34)
        self.assertNotIn("private diagnostics", encode(all_rows))
        for i, row in enumerate(all_rows[1::2]):
            self.assertEqual(row["role"], "report")
            self.assertTrue(row["isError"])
            self.assertFalse(row["truncated"])
            self.assertEqual(row["text"], outcome_notice(("failed", "stopped", "unknown")[i % 3]))
        notice = all_rows[-1]["id"]
        self.assertEqual(self.conn.transcript(chat, notice)["messages"][-1]["text"], "Question 16")
        with self.assertRaises(Refused):
            self.conn.part(self.key, notice, 1)

    def test_stop_and_question(self):
        self.approved()
        turn = str(uuid4())
        run = SimpleNamespace(
            turn=turn,
            chat=self.db.chat(self.key),
            mode="project",
            text="partial",
            done=False,
            unsaved=None,
            stopping=False,
            pending=0,
            steering="ready",
        )
        self.host.tasks.running[self.key] = run
        question = str(uuid4())
        name = "questions." + self.key
        self.db.set(name, [dict(id=question, turn=turn, text="Which?", options=["a"], answer=None)])
        result = self.conn.transcript(run.chat, None)
        self.assertTrue(result["chat"]["canUpdate"])
        self.assertEqual(result["chat"]["accessMode"], "project")
        self.assertNotIn("remoteChatOnly", result["chat"])
        self.assertEqual(result["questions"][0]["id"], question)
        reply = self.command(kind="answer", text="a", expectedRunID=turn, questionID=question)
        self.assertEqual(self.conn.execute(self.device, reply)["code"], "answer_saved")
        self.assertEqual(self.db.get(name)[0]["answer"], "a")
        self.assertEqual(
            self.conn.execute(self.device, self.command(expectedRunID=turn))["code"], "update_queued"
        )
        self.host.tasks.steer.assert_called_once_with(self.key, "A / B", preserve=True, paired_authorization=ANY)
        self.assertTrue(callable(self.host.tasks.steer.call_args.kwargs["paired_authorization"]))
        with self.assertRaises(Refused):
            self.conn.execute(self.device, self.command(kind="stop", text="", expectedRunID="wrong"))
        self.conn.execute(self.device, self.command(kind="stop", text="", expectedRunID=turn))
        self.host.tasks.stop.assert_called_once_with(self.key)
        self.host.tasks.running.clear()
        with self.assertRaises(Refused):
            self.conn.execute(self.device, self.command(expectedRunID=turn))
        self.host.tasks.start.assert_not_called()
