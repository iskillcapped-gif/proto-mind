import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from windows.storage import Model, Profile, Store
from windows.telegram import Telegram, permitted_update, token_valid


class BotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Profile(Path(d.name).resolve() / "test")
        p.prepare()
        self.store = Store(p)
        self.addCleanup(self.store.close)
        self.host = QObject()
        from windows.tests.qt_lifetime import dispose

        self.addCleanup(dispose, self.host)
        self.host.tasks = Mock(running={})
        self.host.store = self.store
        self.host.refresh_nav = Mock()
        self.key = self.store.create(model=Model("mock"), title="Allowed")
        self.bot = b = Telegram(self.host)
        self.addCleanup(b.stop)
        self.assertFalse(b.active)
        self.wire = Mock()
        self.replies = []
        info = {"getMe": dict(id=456, is_bot=True, username="pm_test_bot"), "getWebhookInfo": dict(url="")}

        def reply(method, data, callback):
            if method == "sendMessage":
                self.replies.append(data)
                callback({"message_id": 123})
            elif method in info:
                callback(info[method])

        self.wire.call.side_effect = reply
        with patch("windows.telegram.BotHTTP", return_value=self.wire):
            b.start()
        self.assertTrue(b.active)
        b.share(self.store.chat(self.key), True)

    def event(self, i, text, uid=512, **other):
        message = dict(text=text, chat=dict(type="private", id=uid), date=int(time.time()) + 2)
        message["from"] = dict(id=uid, is_bot=False, first_name="Test")
        message.update(other)
        return dict(update_id=i, message=message)

    def pair(self):
        b = self.bot
        b.consume(self.event(1, "/start pm_" + b.code))
        self.assertEqual(b.peer_request["id"], 512)
        b.approve(512)

    def test_envelope(self):
        self.assertFalse(token_valid("not-a-token"))
        self.assertTrue(token_valid("12345:" + "q" * 30))
        for mods in (
            dict(chat=dict(type="group", id=512)),
            dict(forward_origin={}),
            dict(date=5),
            dict(text="\0"),
            dict(via_bot=True),
            {"from": dict(is_bot=True, id=512)},
        ):
            msg = self.event(1, "hello")
            msg["message"].update(mods)
            self.assertIsNone(permitted_update(msg, time.time(), time.time() - 30))

    def test_private_command_once(self):
        self.pair()
        b = self.bot
        b.consume(self.event(2, "ignore", uid=111))
        b.consume(self.event(3, "ignored", forward_origin={}))
        self.host.tasks.start.assert_not_called()
        turn = str(uuid4())
        self.host.tasks.start.return_value = turn
        b.consume(self.event(4, "Hello!"))
        b.consume(self.event(4, "Again"))
        self.host.tasks.start.assert_called_once()
        self.assertEqual(self.host.tasks.start.call_args.args, (self.key, "Hello!"))
        kwargs = self.host.tasks.start.call_args.kwargs
        self.assertTrue(kwargs["preserve"] and kwargs["chat_only"] and kwargs["authorized"]())
        self.assertEqual(b.basic()["offset"], 5)
        self.assertEqual(self.replies[0]["chat_id"], 512)
        b.stop()
        self.assertFalse(kwargs["authorized"]())

    def test_changed_authority_and_stop(self):
        self.pair()
        b = self.bot
        self.host.tasks.running[self.key] = SimpleNamespace(
            turn="a", chat=self.store.chat(self.key), stopping=False, done=False
        )
        b.consume(self.event(3, "/stop"))
        self.host.tasks.stop.assert_called_once_with(self.key)
        b.consume(self.event(4, "more"))
        self.host.tasks.steer.assert_called_once_with(self.key, "more", preserve=True)
        self.store.update(self.key, full=True)
        self.store.update(self.key, full=False)
        self.assertFalse(b.allowed(self.key))
        b.consume(self.event(5, "/stop"))
        self.host.tasks.stop.assert_called_once()

    def test_create_has_no_full_access(self):
        self.pair()
        b = self.bot
        self.store.update(self.key, full=True)
        b.share(self.store.chat(self.key), True)
        b.consume(self.event(7, "/new private"))
        new = self.store.chat(b.basic()["selected"])
        self.assertEqual(new.title, "private")
        self.assertFalse(new.full)
        self.assertTrue(b.allowed(new.id))
        b.consume(self.event(8, "/use 1"))
        self.assertEqual(b.basic()["selected"], self.key)
        self.host.tasks.start.assert_not_called()

    def test_exact_completion_and_revocation(self):
        self.pair()
        b = self.bot
        turn = self.store.begin(self.store.chat(self.key), "Request")
        self.store.finish(self.key, turn, "complete", "Answer")
        b.watching[self.key] = turn
        b.completed(self.key, "other", "complete")
        self.assertFalse(self.replies)
        b.completed(self.key, turn, "complete")
        self.assertTrue(self.replies[-1]["text"].endswith("Answer"))
        b.share(self.store.chat(self.key), False)
        b.reply("do not send", (self.key,))
        self.assertEqual(len(self.replies), 1)
