"""Exercise the actual core from a pristine Windows user profile."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from proto_mind.native_bridge import NativeBackend
from proto_mind.native_private_records import PrivateRecordStore
from proto_mind.native_workspace import WorkspaceReader
from proto_mind.platform_files import fcntl
from proto_mind.platform_files import os as files


class CoreTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="pm-win-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.folder = self.base / "Проект 1"
        self.folder.mkdir()
        self.state = self.base / "private"
        self.core = self.base / "core"

    def test_workspace(self):
        (self.folder / "План.txt").write_text("Две задачи", encoding="utf-8")
        ws = WorkspaceReader(str(self.folder))
        self.assertEqual(ws.status()["name"], "Проект 1")
        self.assertEqual(ws.list_directory()["entries"][0]["name"], "План.txt")
        self.assertEqual(ws.read_file("План.txt")["preview"], "Две задачи")
        for path in ("../escape.txt", "a\\b", ".env"):
            with self.assertRaises(ValueError):
                ws.read_file(path)

    def test_immutable_records(self):
        store = PrivateRecordStore(self.state, "project_memory")
        row = {"text": "Unchanged"}
        record, created = store.save(row, lambda _: None)
        self.assertTrue(created)
        self.assertEqual(store.get(record["id"], lambda _: None), record)
        self.assertFalse(store.save(row, lambda _: None)[1])

    def test_one_writer(self):
        lock = self.base / ".writer.lock"
        fd = files.open(lock, files.O_RDWR | files.O_CREAT | files.O_NOFOLLOW)
        other = files.open(lock, files.O_RDWR | files.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            files.close(fd)
            files.close(other)

    def test_windows_private_file_compares_handle_times_through_reopen(self):
        from proto_mind import native_private_backup as backup

        path = self.folder / "session.json"
        path.write_bytes(b"fixture")

        class Handles:
            name = "nt"

            def __getattr__(self, key):
                return getattr(files, key)

            def fstat(self, fd):
                info = files.fstat(fd)
                # A Windows path lookup can return a different ctime than a
                # handle for the same unchanged file. Preserve all six fields.
                return SimpleNamespace(
                    st_dev=info.st_dev,
                    st_ino=info.st_ino,
                    st_mode=info.st_mode,
                    st_size=info.st_size,
                    st_mtime_ns=info.st_mtime_ns,
                    st_ctime_ns=next(self.times),
                )

        handles = Handles()
        with patch.object(backup, "os", handles):
            handles.times = iter((10, 10, 10))
            self.assertEqual(backup.read_file(path), b"fixture")
            for times in ((10, 11, 10), (10, 10, 11)):
                handles.times = iter(times)
                with self.subTest(times=times), self.assertRaisesRegex(ValueError, "изменился"):
                    backup.read_file(path)

    def test_claude_session_survives_reopen_until_relogin(self):
        from windows.selfcheck import check_claude_session

        check_claude_session(self.state)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_reparse_and_streams(self):
        dest = self.base / "other"
        dest.mkdir()
        (dest / "secret.txt").write_text("not in scope")
        junction = self.folder / "outside"
        subprocess.run(
            ["cmd", "/d", "/c", "mklink", "/J", str(junction), str(dest)],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        ws = WorkspaceReader(str(self.folder))
        with self.assertRaises((ValueError, OSError)):
            ws.read_file("outside/secret.txt")
        with self.assertRaises((ValueError, OSError)):
            files.open(self.folder / "x:stream", files.O_CREAT | files.O_WRONLY)
        check = self.folder / "same-user.txt"
        check.write_bytes(b"test")
        with os.fdopen(files.open(check, files.O_RDONLY), "rb") as stream:
            self.assertTrue(files.owned_file(stream.fileno()))

    def test_real_bridge_turn(self):
        backend = NativeBackend(self.core, self.state)
        self.addCleanup(backend.close)
        self.assertGreater(backend.bootstrap()["registry_count"], 0)
        self.assertFalse(self.state.exists())
        request = dict(
            conversation_id=str(uuid4()), text="Доброе утро", provider="mock", workspace_root=str(self.folder)
        )
        for i in range(2):
            result = backend.dispatch("process", request, lambda _: None, str(uuid4()))
            self.assertIn(request["text"], result["text"])
            self.assertEqual(result["conversation_id"], request["conversation_id"])
        with self.assertRaises(ValueError):
            backend.dispatch("process", dict(request, provider="codex"), lambda _: None, str(uuid4()))


if __name__ == "__main__":
    unittest.main()
