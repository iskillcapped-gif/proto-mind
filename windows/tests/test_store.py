import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from windows.credentials import Credentials
from windows.storage import Model, Profile, Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = Profile(Path(self.tmp.name).resolve() / "PM")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(lambda: self.store.close())

    def test_concurrent_tasks_and_receipts(self):
        st = self.store
        a, b = st.create(), st.create()
        self.assertEqual(st.chats(), [])
        st.update(a, draft="note")
        ta = st.begin(st.chat(a), "Hi", preserve=True)
        tb = st.begin(st.chat(b), "Hello")
        seq = st.steer(b, tb, "Which day?")
        self.assertFalse(st.finish(b, ta, "complete", "no"))
        st.finish(a, ta, "complete", "Good morning", unread=True)
        st.finish(b, tb, "complete", "Tuesday")
        self.assertFalse(st.finish(a, ta, "complete", "duplicate"))
        st.delivered(seq, True)
        self.assertTrue(st.chat(a).unread)
        self.assertEqual(st.chat(a).draft, "note")
        self.assertEqual([m["content"] for m in st.history(b)], ["Hello", "Which day?", "Tuesday"])
        self.assertEqual([r.id for r in st.chats("Tuesday")], [b])
        st.begin(st.chat(a), "Do not replay")
        st.close()
        self.store = Store(self.profile)
        self.assertEqual(self.store.messages(a)[-1]["status"], "unknown")
        self.assertEqual(len(self.store.history(a)), 2)

    def test_revoked_consent_does_not_restore_previous_authority(self):
        st = self.store
        st.set("consent", True)
        cloud, local = st.create(model=Model("claude")), st.create(model=Model("ollama"))
        st.update(cloud, full=True)
        grants = {cloud: "old", local: "local"}
        st.set("phone.shared", grants)
        st.set("bot", dict(selected=cloud, shared=grants, offset=14))
        st.set("consent", False)
        st.set("consent", True)
        self.assertFalse(st.chat(cloud).full)
        self.assertEqual(st.get("phone.shared"), {local: "local"})
        self.assertEqual(st.get("bot"), dict(shared={local: "local"}, offset=14))

    def test_projects(self):
        st = self.store
        folder = Path(self.tmp.name)
        for p in ("alpha", "бета"):
            (folder / p).mkdir()
        a, b = (st.project(folder / p) for p in ("alpha", "бета"))
        st.order_projects([b, a])
        self.assertEqual([x["id"] for x in st.projects()], [b, a])
        key = st.create(a)
        st.update(key, full=True)
        st.update(key, model=Model("mock"))
        self.assertFalse(st.chat(key).full)
        (folder / "alpha").rename(folder / "beta")
        (folder / "alpha").mkdir()
        with self.assertRaises(ValueError):
            st.begin(st.chat(key), "Don't run")

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_dpapi(self):
        vault = Credentials(self.profile.secrets)
        sample = "local-test-value"
        vault.put("connection", sample)
        self.assertEqual(vault.read("connection"), sample)
        self.assertNotIn(sample.encode(), next(self.profile.secrets.iterdir()).read_bytes())
        vault.delete("connection")
        self.assertFalse(vault.has("connection"))
