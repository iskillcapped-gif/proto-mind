import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from windows import shelf
from windows.storage import Profile, Store


class ShelfTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.profile = Profile(base / "Testing")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.folder = base / "Notes"
        self.folder.mkdir()
        self.key = self.store.create(self.store.project(self.folder))
        self.value = "Новая версия 💙".encode()
        self.file = self.folder / "Задача.md"
        self.file.write_bytes(self.value)
        self.item = {
            "kind": "files",
            "spec": {"path": self.file.name, "sha256": sha256(self.value).hexdigest()},
        }
        self.store.update(
            self.key, attachments=[self.item, {"kind": "project_memory", "spec": {"id": "unrelated"}}]
        )

    def send(self, preserve=False):
        run = self.store.begin(self.store.chat(self.key), "test", preserve=preserve)
        self.store.finish(self.key, run, "complete", "ok")
        return run

    def test_only_attachments_from_this_message(self):
        self.send(True)
        self.assertFalse(shelf.entries(self.store))
        run = self.send()
        self.assertEqual(len(shelf.entries(self.store)), 1)
        (row,) = shelf.entries(self.store, turn=run)
        self.assertEqual(row["name"], self.file.name)
        self.assertFalse(row["retained"])
        self.assertEqual(self.store.messages(self.key)[2]["filenames"], self.file.name)
        self.assertFalse(shelf.entries(self.store, project="no"))
        self.assertEqual(shelf.read_source(self.profile, row), self.value)
        with self.assertRaises(ValueError):
            shelf.copy_bytes(self.store, row)
        self.file.write_text("different")
        with self.assertRaises(ValueError):
            shelf.read_source(self.profile, row)
        with self.assertRaises(ValueError):
            shelf.source(dict(row, path="../Задача.md"))

    def test_store_original_and_steering_refs(self):
        run = self.store.begin(self.store.chat(self.key), "test")
        seq = self.store.steer(self.key, run, "add", attachments=[self.item])
        self.assertEqual(shelf.entries(self.store, seq=seq)[0]["pending"], 1)
        self.store.delivered(seq, True)
        first, second = shelf.entries(self.store)
        self.assertEqual(first["pending"], 0)
        for row in (first, second):
            shelf.retain(self.store, row, self.value)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM file_copies").fetchone()[0], 1)
        self.file.unlink()
        shelf.remove(self.store, first)
        with self.assertRaises(ValueError):
            shelf.copy_bytes(self.store, first)
        self.assertEqual(shelf.copy_bytes(self.store, second), self.value)
        shelf.remove(self.store, second, forget=True)
        with self.assertRaises(ValueError):
            shelf.retain(self.store, second, self.value)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM file_copies").fetchone()[0], 0)
        self.assertEqual(len(shelf.entries(self.store)), 1)

    def test_abort_on_quota_or_mismatch(self):
        self.send()
        (row,) = shelf.entries(self.store)
        with self.assertRaises(ValueError):
            shelf.retain(self.store, row, b"wrong")
        with patch.object(shelf, "MAX_STORAGE", 1), self.assertRaises(ValueError):
            shelf.retain(self.store, row, self.value)
        self.assertFalse(shelf.entries(self.store)[0]["retained"])
        shelf.retain(self.store, row, self.value)
        with self.store.db:
            self.store.db.execute("UPDATE file_copies SET content=?", (b"tampered",))
        with self.assertRaises(ValueError):
            shelf.copy_bytes(self.store, row)

    def test_closure_does_not_change_pending_history(self):
        turn = self.store.begin(self.store.chat(self.key), "test")
        seq = self.store.steer(self.key, turn, "unsent", attachments=[self.item])
        self.store.close()
        loaded = Store(self.profile)
        self.addCleanup(loaded.close)
        self.assertEqual(shelf.entries(loaded, seq=seq)[0]["pending"], -1)
        self.assertEqual(loaded.messages(self.key)[-1]["status"], "unknown")
