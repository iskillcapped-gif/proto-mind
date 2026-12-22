"""No live user state, networks or CLI logins."""
import importlib.util
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from windows import history_cipher as cipher
from windows.credentials import Credentials
from windows.privacy import apply, preview, sizes
from windows.storage import Model, Profile, Store


class PrivacyTests(unittest.TestCase):
    def test_temporary_web_profile_retries_a_delayed_directory_write_only(self):
        import shutil
        from windows.privacy import after_web_close, cleanup_temporary_profile

        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        self.addCleanup(temp.cleanup)
        tries = []
        remove = shutil.rmtree

        def late_write(path, *args, **kw):
            tries.append(Path(path))
            if len(tries) == 1:
                (root / "late").write_text("pending")
                error = OSError("directory not empty")
                error.winerror = 145
                raise error
            return remove(path, *args, **kw)

        with patch("windows.privacy.shutil.rmtree", side_effect=late_write), patch("windows.privacy.time.sleep"):
            cleanup_temporary_profile(temp)
            self.assertFalse(root.exists())
            self.assertEqual(tries[:2], [root,root])
            with self.assertRaisesRegex(OSError, "unrelated"):
                after_web_close(lambda: (_ for _ in ()).throw(OSError("unrelated")))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "Guest Test"
        self.profile = Profile(self.root)
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(lambda: self.store.close())
        self.uid = str(uuid4())
        self.extra = self.profile.state / "codex-accounts" / self.uid
        self.extra.mkdir(parents=True)
        self.store.set("accounts", {self.uid: "Spare"})
        self.store.set("hidden_accounts", [self.uid])

    def chat(self, model=Model()):
        st = self.store
        key = st.create(model=model)
        turn = st.begin(st.chat(key), "needle message")
        st.finish(key, turn, "complete", "synthetic reply")
        st.update(key, draft="local draft", full=True)
        return key, turn

    def test_remove_hidden_leave_chats(self):
        st = self.store
        first, _ = self.chat()
        target, _ = self.chat(Model(account=self.uid))
        st.update(target, archived=True)
        st.set("default_model", {"provider": "codex", "account": self.uid})
        st.set("phone.shared", {first: "keep", target: "remove"})
        st.set("bot", dict(selected=target, shared={target: "remove"}))
        st.set("queue." + target, [{"text": "do not send"}])
        plan = preview(st, "profile", "codex", self.uid)
        self.assertEqual((plan.chats, plan.messages), ((target,), 2))
        self.assertTrue(self.extra.exists())
        apply(st, plan)
        self.assertFalse(self.extra.exists())
        self.assertEqual(st.get("hidden_accounts"), [])
        self.assertEqual(st.get("accounts"), {})
        self.assertEqual(st.get("phone.shared"), {first: "keep"})
        self.assertEqual(st.get("bot"), {"shared": {}})
        self.assertIsNone(st.get("queue." + target))
        self.assertTrue(st.get("detached." + target))
        self.assertTrue(st.chat(first).full)
        self.assertFalse(st.chat(target).full)
        self.assertEqual(st.chat(target).model, Model("mock"))
        self.assertEqual(st.chat(target).draft, "local draft")
        self.assertEqual(st.chat(st.create()).model.provider, "mock")
        st.update(target, model=Model("ollama"))
        self.assertFalse(st.get("detached." + target))

    def test_one_of_six_hidden_profiles_without_label_or_login(self):
        st = self.store
        hidden = [self.uid] + [str(uuid4()) for _ in range(5)]
        st.set("hidden_accounts", hidden)
        target, _ = self.chat(Model("codex", account=hidden[2]))
        other, _ = self.chat(Model("codex", account=self.uid))
        plan = preview(st, "profile", "codex", hidden[2])
        self.assertEqual(plan.chats, (target,))
        apply(st, plan)
        self.assertEqual(st.get("hidden_accounts"), hidden[:2] + hidden[3:])
        self.assertEqual(st.get("accounts"), {self.uid: "Spare"})
        self.assertEqual(st.chat(other).model.account, self.uid)
        self.assertTrue(st.get("detached." + target))
        self.assertTrue(self.extra.exists())

    def test_browser_download_sources(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QUrl
        from windows.downloads import web_source
        telegram = SimpleNamespace(url=lambda: QUrl("https://web.telegram.org/"))
        self.assertTrue(web_source(QUrl("blob:https://web.telegram.org/id"), telegram))
        self.assertFalse(web_source(QUrl("blob:https://web.telegram.org:9443/id"), telegram))
        self.assertFalse(web_source(QUrl("blob:https://other.invalid/id"), telegram))
        self.assertFalse(web_source(QUrl("file:///local"), telegram))
        self.assertTrue(web_source(QUrl("https://cdn.example.org/download"), telegram))

    def test_private_downloads_do_not_evict_or_persist_over_normal_history(self):
        from PySide6.QtCore import QObject
        from windows.downloads import Downloads, LIMIT

        host = QObject()
        host.store = self.store
        records = [dict(id=str(i), path=f"entry-{i}", status="done") for i in range(LIMIT)]
        self.store.set("downloads", records)
        book = Downloads(host)
        for i in range(LIMIT + 3):
            book.rows.insert(0, dict(id=f"temp-{i}", private=True, status="done"))
        book.save()
        self.assertEqual(self.store.get("downloads"), records)
        self.assertEqual(len(book.rows), 2 * LIMIT)
        book.clear()
        self.assertEqual(self.store.get("downloads"), [])

    def test_download_text_draft_limits(self):
        from windows.downloads import suggested, text_draft

        path = self.root.parent / "source.txt"
        self.assertEqual(suggested("..\\unsafe/path/CON.txt"), "download.txt")
        path.write_bytes("Привет".encode("utf-8-sig"))
        self.assertEqual(text_draft(path, "draft"), "draft\n\n«source.txt»\nПривет")
        with self.assertRaises(ValueError):
            text_draft(path, "x" * 20_000)
        for sample in (b"", b"\x00bin", b"\xff", b"x" * 80_002):
            path.write_bytes(sample)
            with self.assertRaises(ValueError):
                text_draft(path, "")

    def test_remove_claude_with_backups_and_chats(self):
        st = self.store
        first, _ = self.chat()
        target, turn = self.chat(Model("claude"))
        backups = self.profile.state / "claude-profile" / "backups"
        backups.mkdir(parents=True)
        for n in range(5):
            (backups / ("sample-" + str(n))).write_bytes(b"test identity")
        logs = self.profile.state / "work_sessions"
        logs.mkdir()
        (logs / (turn + ".json")).write_bytes(b"task")
        st.set("window_chats", [first, target])
        apply(st, preview(st, "profile", "claude", delete_chats=True))
        self.assertEqual(st.get("window_chats"), [first])
        self.assertEqual(st.chat(first).draft, "local draft")
        with self.assertRaises(KeyError):
            st.chat(target)
        self.assertFalse(backups.exists())
        self.assertTrue(self.extra.exists())
        self.assertFalse(list(logs.iterdir()))
        self.assertEqual(st.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_preview_counts_only_visible_chats_and_detects_edits(self):
        st = self.store
        for _ in range(3):
            st.create()
        archived, _ = self.chat()
        st.update(archived, archived=True)
        draft = st.create()
        st.update(draft, draft="working")
        st.update(st.create(), attachments=[{"kind": "images", "spec": {"path": "sample"}}])
        st.create(title="Named before first turn")
        plan = preview(st, "reset")
        self.assertEqual((plan.listed, plan.messages, len(plan.chats)), (4, 2, 7))
        st.update(draft, draft="changed while reviewing")
        with self.assertRaises(ValueError):
            apply(st, plan)
        self.assertEqual(st.chat(draft).draft, "changed while reviewing")

    def test_stale_review_and_rollback(self):
        st = self.store
        plan = preview(st, "profile", "codex", self.uid)
        self.chat(Model(account=self.uid))
        with self.assertRaises(ValueError):
            apply(st, plan)
        with patch.object(st, "_unshare", side_effect=RuntimeError("fault injection")):
            with self.assertRaises(RuntimeError):
                apply(st, preview(st, "profile", "codex", self.uid))
        self.assertTrue(self.extra.is_dir())
        self.assertEqual(st.get("accounts"), {self.uid: "Spare"})
        self.assertFalse(list(self.root.glob(".pm-removing-*")))

    def test_local_reset_and_scoped_cleanup(self):
        st = self.store
        external = self.root.parent / "source"
        external.mkdir()
        st.project(external)
        (external / "doc").write_bytes(b"keep")
        studio = self.profile.state / "studio-v1"
        studio.mkdir()
        defaults = self.profile.state / "studio-defaults.json"
        defaults.write_bytes(b"{}")
        (studio / "song.wav").write_bytes(b"copy")
        before = preview(st, "reset")
        self.assertEqual(before.studio_bytes, 6)
        self.assertEqual(sizes(self.profile)["studio"], 6)
        (studio / "song.wav").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            apply(st, before)
        self.assertTrue(defaults.exists())
        (self.root / "other").write_bytes(b"keep")
        cache = self.root / "web"
        cache.mkdir()
        (cache / "test").write_bytes(b"web")
        st.set("addresses.test", ["example.test"])
        st.set("bookmarks.test", ["example.test"])
        self.assertEqual(sizes(self.profile)["web"], 3)
        apply(st, preview(st, "web"))
        self.assertFalse(cache.exists())
        self.assertFalse(st.get("addresses.test"))
        self.assertEqual(st.get("bookmarks.test"), ["example.test"])
        key, turn = self.chat()
        logs = self.profile.state / "work_sessions"
        logs.mkdir()
        (logs / (turn + ".json")).write_bytes(b"task")
        (logs / "another.json").write_bytes(b"unknown")
        apply(st, preview(st, "logs"))
        self.assertFalse((logs / (turn + ".json")).exists())
        self.assertTrue((logs / "another.json").exists())
        self.assertEqual(st.chat(key).draft, "local draft")
        with st.db:
            st.db.execute("INSERT INTO file_copies VALUES ('sample', ?)", (b"retained",))
        apply(st, preview(st, "copies"))
        self.assertEqual(st.db.execute("SELECT count(*) FROM file_copies").fetchone()[0], 0)
        work = self.extra / "codex-empty-workspace" / "document.md"
        work.parent.mkdir()
        work.write_text("preserve")
        core = self.profile.core / "proto_mind/data"
        (core / "unrelated.md").write_text("preserve")
        (core / "working_memory.json").write_text("sensitive")
        (self.extra / "codex-profile").mkdir()
        (self.extra / "codex-profile" / "auth.json").write_bytes(b"sample")
        (self.profile.secrets / ("e" * 64 + ".dpapi")).write_bytes(b"secret")
        apply(st, preview(st, "reset"))
        self.assertFalse(studio.exists())
        self.assertFalse(defaults.exists())
        self.assertEqual(work.read_text(), "preserve")
        self.assertEqual((core / "unrelated.md").read_text(), "preserve")
        self.assertFalse((core / "working_memory.json").exists())
        self.assertFalse((self.extra / "codex-profile/auth.json").exists())
        self.assertNotIn(self.uid, sizes(self.profile)["disk_accounts"])
        self.assertFalse(list(self.profile.secrets.glob("*.dpapi")))
        self.assertEqual((external / "doc").read_bytes(), b"keep")
        self.assertEqual((self.root / "other").read_bytes(), b"keep")
        self.assertFalse((self.root / cipher.DB).exists())
        self.profile.prepare()
        self.store = Store(self.profile)
        self.assertEqual(self.store.chats(), [])
        self.assertFalse(self.store.get("accounts"))

    def test_orphaned_login_can_be_removed_without_recreation(self):
        self.store.set("accounts", {})
        work = self.extra / "codex-empty-workspace" / "draft.txt"
        work.parent.mkdir()
        work.write_text("keep")
        (self.extra / "codex-profile").mkdir()
        (self.extra / "codex-profile/auth.json").write_bytes(b"sample")
        self.assertIn(self.uid, sizes(self.profile)["disk_accounts"])
        plan = preview(self.store, "profile", "codex", self.uid)
        self.assertIn(self.uid[:8], plan.name)
        apply(self.store, plan)
        self.assertNotIn(self.uid, sizes(self.profile)["disk_accounts"])
        self.assertEqual(work.read_text(), "keep")
        self.assertFalse(self.store.get("accounts"))

    def test_busy_and_unmanaged_files(self):
        st = self.store
        key = st.create()
        turn = st.begin(st.chat(key), "working")
        with self.assertRaises(ValueError):
            apply(st, preview(st, "reset"))
        st.finish(key, turn, "complete")
        with self.assertRaises(ValueError):
            apply(st, replace(preview(st, "reset"), folders=(str(self.extra),)))
        stage = self.root / cipher.STAGE
        stage.write_bytes(b"unrelated")
        cipher.discard_stage(self.root)
        self.assertEqual(stage.read_bytes(), b"unrelated")
        try:
            (self.root / "web").symlink_to(self.extra, target_is_directory=True)
        except OSError:
            return
        with self.assertRaises(ValueError):
            apply(st, preview(st, "web"))
        self.assertTrue(self.extra.exists())

    @unittest.skipUnless(os.name == "nt" or importlib.util.find_spec("sqlcipher3"), "SQLCipher wheel")
    def test_cipher_search_export_resume_and_key_loss(self):
        from windows.find import hits
        from windows.history import export_archive

        if os.name != "nt":
            self.enterContext(patch("windows.credentials._transform", lambda data, protect: data[::-1]))
        st = self.store
        key, _ = self.chat()
        with st.db:
            st.db.execute("INSERT INTO file_copies VALUES ('sample', ?)", (b"retained bytes",))
        db = self.root / cipher.DB
        apply(st, preview(st, "encrypt"))
        vault = Credentials(self.profile.secrets)
        saved_key = vault.read(cipher.KEY)
        self.assertNotIn(b"needle message", db.read_bytes())
        self.assertNotIn(b"retained bytes", db.read_bytes())
        self.assertTrue(cipher.encrypted(db))
        vault.delete(cipher.KEY)
        with self.assertRaises(ValueError):
            Store(self.profile)
        vault.put(cipher.KEY, saved_key)
        self.store = st = Store(self.profile)
        self.assertEqual(st.chat(key).draft, "local draft")
        self.assertTrue(hits(db, key, "needle"))
        export_archive(self.profile, self.root.parent / "export")
        st.update(key, draft="after encryption")
        st.close()
        with patch("windows.history_cipher.os.replace", side_effect=OSError("fault injection")):
            with self.assertRaises(OSError):
                cipher.convert_database(self.root, False)
        self.assertTrue(cipher.encrypted(db))
        self.assertFalse((self.root / cipher.STAGE).exists())
        cipher.convert_database(self.root, False)
        self.assertFalse(vault.has(cipher.KEY))
        self.assertFalse(cipher.encrypted(db))
        self.store = Store(self.profile)
        self.assertEqual(self.store.chat(key).draft, "after encryption")
        self.assertTrue(hits(db, key, "needle"))

    def test_guest_supervised_disposable_profile(self):
        from windows.__main__ import guest_session

        seen = []
        def run(args, **kwargs):
            self.assertIn("--guest-window", args)
            folder = Path(args[-1])
            seen.append(folder)
            self.assertNotEqual(folder, self.root)
            self.assertTrue(folder.is_dir())
            (folder / "test").write_bytes(b"guest")
            return 0

        with patch("subprocess.call", run):
            self.assertEqual(guest_session(), 0)
        self.assertFalse(seen[0].exists())
        self.assertTrue(self.extra.exists())
