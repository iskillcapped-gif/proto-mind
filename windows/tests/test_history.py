import hashlib
import json
import sqlite3
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from proto_mind.native_chat_history import exact_turn_history
from windows.history import export_archive, merge, read_archive
from windows.storage import Model, Profile, Store


def sample(folder):
    profile = Profile(folder / "Временные данные")
    profile.prepare()
    db = Store(profile)
    db.set("private", "never-export-setting")
    db.set("default_model", dict(provider="api", connection="never-export-api"))
    key = db.create(db.project(folder), Model("codex", "model", "high", str(uuid4())))
    db.update(key, full=True)
    turn = db.begin(db.chat(key), "Привет 😎")
    db.finish(key, turn, "complete", "Hello, World!", {"t": "never-export-tool"})
    turn = db.begin(db.chat(key), "Review")
    seq = db.steer(key, turn, "Add more")
    db.delivered(seq, False)
    db.finish(key, turn, "unknown", "Check")
    db.update(key, draft="черновик", attachments=[dict(path="never-export-path")])
    return db, key


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db, self.key = sample(self.root)
        self.addCleanup(self.db.close)
        self.dest = self.root / "Вывоз"
        self.assertEqual(export_archive(self.db.profile, self.dest), 1)
        self.manifest = self.dest / "conversations.json"
        self.objects = self.dest / "chat_objects"
        self.item = next(self.objects.glob("*.json"))

    def test_transfer(self):
        raw = exact_turn_history(
            self.manifest.read_bytes(), self.key, lambda name: (self.objects / name).read_bytes()
        )
        self.assertNotIn(b"never-export", raw)
        self.assertNotIn(self.db.chat(self.key).model.account.encode(), raw)
        chat = json.loads(raw)["conversations"][0]
        self.assertFalse("workspacePath" in chat)
        self.assertEqual(chat["messages"][0]["text"], "Привет 😎")
        before = self.db.chat(self.key)
        records = read_archive(self.dest)
        new = merge(self.db, records)
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new[0], self.key)
        copied = self.db.chat(new[0])
        self.assertFalse(copied.full or copied.project or copied.attachments)
        self.assertEqual(copied.draft, "черновик")
        self.assertEqual(copied.model, Model())
        self.assertEqual(self.db.history(copied.id), self.db.history(self.key))
        self.assertEqual(len(self.db.messages(copied.id)), 5)
        self.assertEqual(self.db.chat(self.key), before)
        self.assertEqual(merge(self.db, records), [])

    def test_native_metadata_and_updates(self):
        v = json.loads(self.item.read_bytes())
        v.update(workspacePath="/another/computer", codexAccountID=str(uuid4()), provider="claude")
        v["messages"][0]["taskUpdates"] = [
            dict(state=s, text=s, createdAt=7) for s in ("accepted", "unknown")
        ]
        data = json.dumps(v).encode()
        sha = hashlib.sha256(data).hexdigest()
        m = json.loads(self.manifest.read_bytes())
        m["conversations"][0].update(sha256=sha, bytes=len(data))
        self.manifest.write_text(json.dumps(m))
        (self.objects / (sha + ".json")).write_bytes(data)
        record = read_archive(self.dest)[0]
        self.assertEqual(record.lines[1][:2], ("user", "accepted"))
        self.assertEqual(record.lines[2][:2], ("notice", "unknown"))
        self.assertFalse("another/computer" in str(record))

    def test_atomic(self):
        row = read_archive(self.dest)[0]
        with self.assertRaises(sqlite3.IntegrityError):
            merge(self.db, [row, replace(row, title=None, digest="A" * 64)])
        self.assertEqual(len(self.db.chats()), 1)
        self.assertEqual(len(merge(self.db, [row])), 1)

    def test_tamper(self):
        data = self.item.read_bytes()
        self.item.write_bytes(data.replace(b"Hello", b"Fail!"))
        with self.assertRaises(ValueError):
            read_archive(self.dest)
        with self.assertRaises(ValueError):
            export_archive(self.db.profile, self.dest)
        self.assertIn(b"Fail!", self.item.read_bytes())

    def test_live(self):
        self.db.begin(self.db.chat(self.key), "unfinished")
        with self.assertRaises(ValueError):
            export_archive(self.db.profile, self.root / "next")
        self.assertFalse((self.root / "next").exists())
        self.assertFalse(list(self.root.glob(".pm-text-*")))
