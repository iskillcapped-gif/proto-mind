"""Isolated real QProcess checks on Windows, also runnable with the offscreen Qt platform."""
import os
from pathlib import Path
import tempfile
import time
import unittest

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from proto_mind import automation_jobs as jobs
from windows.automations import Automations, BOOK
from windows.shell import Desktop
from windows.storage import Model, Profile, Store
from windows.tests.qt_lifetime import dispose

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class VaultFixture:
    def __init__(self):
        self.values = {}
    def read(self, key):
        return self.values.get(key, "")
    def put(self, key, value):
        self.values[key] = value
    def delete(self, key):
        self.values.pop(key, None)
    def has(self, key):
        return key in self.values


class ScheduleWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.profile = Profile(Path(folder.name) / "test")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.store.set("default_model", {"provider": "mock"})
        self.window = Desktop(self.store, testing=True)
        self.window.start()
        self.m = self.window.automations
        if os.name != "nt":
            self.m.vault = VaultFixture()
        self.m.start()

    def tearDown(self):
        if self.m.active:
            self.m.stop()
        self.window.close()
        dispose(self.window)

    def until(self, ready):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            QApplication.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            if ready():
                return
            time.sleep(0.01)
        self.fail("No schedule event")

    def test_create_from_chat_and_check_restart(self):
        key = self.window.active_chat()
        self.store.update(key, draft="Напомни мне завтра в 14:30 сделать перерыв")
        self.window.active_view().send()
        self.until(lambda: self.m.panel and self.m.panel.editor.isVisible())
        dialog = self.m.panel.editor
        self.assertEqual(dialog.kind.currentData(), "once")
        self.assertFalse(dialog.use_model.isChecked())
        self.assertFalse(self.m.records)
        self.assertFalse(self.window.tasks.running)
        dialog.acceptButton.click()
        self.until(lambda: self.m.records or dialog.acceptButton.isEnabled())
        self.assertTrue(self.m.records)
        self.assertFalse(self.store.chat(key).draft)
        job = next(iter(self.m.records.values()))
        self.assertTrue(job["enabled"])
        self.m.start_run(job["id"], True)
        self.until(lambda: not self.m.active)
        self.assertTrue(self.window.cube.unread)
        self.assertIn("14:30", self.m.records[job["id"]]["runs"][0]["text"])
        self.m.panel.history(job["id"])
        self.assertFalse(self.window.cube.unread)
        entry = self.m.records[job["id"]]["runs"][0]
        home = self.store.home("Pulse")
        self.store.update(home, model=Model())
        self.m.panel.detail.discuss(entry)
        self.assertEqual(self.window.active_chat(), home)
        self.assertFalse(self.window.tasks.running)
        self.assertIn(entry["id"], self.store.chat(home).draft)
        self.assertNotIn("14:30", self.store.chat(home).draft)
        self.assertNotIn("сделать перерыв", self.store.chat(home).draft)
        restored = Automations(self.window, vault=self.m.vault)
        restored.start()
        self.assertIn(job["id"], restored.records)
        self.assertFalse(restored.records[job["id"]]["enabled"])
        self.assertEqual(len(restored.records[job["id"]]["runs"]), 1)
        restored.shutdown()
        self.m.control(job["id"], "delete")
        self.assertFalse(self.m.records)

    def test_send_original_without_booking_or_leaking_the_form(self):
        key = self.window.active_chat()
        message = "Каждый день проверяй новости"
        self.store.update(key, draft=message)
        self.window.active_view().send()
        self.until(lambda: self.m.panel and self.m.panel.editor.isVisible())
        dialog = self.m.panel.editor
        dialog.prompt.setPlainText("Only typed in the form")
        dialog.password.setText("never forward this")
        dialog.original.click()
        self.until(lambda: self.store.chat(key).has_messages and not self.window.tasks.running)
        self.assertFalse(self.m.records)
        record = self.store.db.execute("SELECT text FROM messages WHERE chat=? AND role='user'", (key,)).fetchall()
        self.assertEqual([r[0] for r in record], [message])

    def test_cancel_and_unrelated_draft(self):
        key = self.window.active_chat()
        self.store.update(key, draft="Never replace this")
        self.assertTrue(self.m.propose(key, "Check Gmail every 30 minutes", voice=True))
        self.assertEqual(self.m.panel.editor.source.currentData(), "mail")
        self.m.panel.editor.reject()
        self.m.panel.reject()
        self.assertFalse(self.m.records)
        self.assertEqual(self.store.chat(key).draft, "Never replace this")

    def test_first_tick_after_a_break_runs_exactly_once(self):
        active = self.window.active_chat()
        self.store.update(active, draft="Unsent while away")
        spec = jobs.specification({"title": "Local reminder", "instruction": "Water the plants",
                                   "schedule": {"kind": "interval", "minutes": 30}})
        past = int(time.time()) - 7 * 1800 - 80
        row = jobs.edited(spec, past, "", "")
        self.m._commit(None, row)
        self.m.shutdown()
        runner = Automations(self.window, vault=self.m.vault)
        self.window.automations = self.m = runner
        runner.start()
        self.until(lambda: runner.records[row["id"]]["runs"] and not runner.active)
        runner.tick()
        renewed = runner.records[row["id"]]
        self.assertEqual(renewed["next"], past + 8 * 1800)
        self.assertEqual(len(renewed["runs"]), 1)
        self.assertFalse(renewed["runs"][0]["manual"])
        self.assertEqual(renewed["runs"][0]["text"], "Water the plants")
        self.assertFalse(renewed["pending"])
        self.assertFalse(self.window.tasks.running)
        self.assertEqual(self.window.active_chat(), active)
        self.assertEqual(self.store.chat(active).draft, "Unsent while away")

    def test_credentials_are_committed_with_job_and_cannot_move(self):
        from proto_mind.automation_schedule import Invalid
        from unittest.mock import patch
        now = int(time.time())
        spec = jobs.specification({"title": "Mail", "instruction": "Summary", "source": "mail",
            "target": "test@example.invalid", "host": "imap.example.invalid",
            "schedule": {"kind": "interval", "minutes": 120}})
        job = jobs.edited(spec, now, "", "")
        self.m._commit(None, job, "old fixture password")
        self.assertNotIn("old fixture password", str(self.m.records))
        self.assertEqual(list(self.m._credentials().values()), ["old fixture password"])
        changed = jobs.edited(dict(spec, host="other.example.invalid"), now, "", "", job)
        with self.assertRaisesRegex(Invalid, "password"):
            self.m._commit(job, changed)
        self.assertFalse(self.m.blocked)
        self.assertEqual(list(self.m._credentials().values()), ["old fixture password"])
        with patch.object(self.m.vault, "put", side_effect=OSError("fixture")):
            with self.assertRaisesRegex(Invalid, "storage"):
                self.m._commit(job, changed, "replacement")
        self.m.shutdown()
        self.m = Automations(self.window, vault=self.m.vault)
        self.window.automations = self.m
        self.m.start()
        self.assertEqual(self.m.records[job["id"]], job)
        self.assertEqual(list(self.m._credentials().values()), ["old fixture password"])
        self.m._commit(job, changed, "replacement")
        self.assertEqual(list(self.m._credentials().values()), ["replacement"])
        self.m.control(job["id"], "delete")
        self.assertEqual(self.m._credentials(), {})

    def test_replacement_of_active_book_prevents_writes(self):
        from proto_mind.automation_schedule import Invalid
        job = jobs.edited(jobs.specification(dict(
            title="Watch", instruction="Test", schedule=dict(kind="interval", minutes=15))), int(time.time()), "", "")
        self.m._commit(None, job)
        self.m.vault.put(BOOK, "replaced externally")
        with self.assertRaisesRegex(Invalid, "storage"):
            self.m.control(job["id"], "pause")
        self.assertTrue(self.m.blocked)
        self.assertEqual(self.m.vault.read(BOOK), "replaced externally")

    def test_storage_rejection_fails_closed(self):
        vault = VaultFixture()
        vault.put(BOOK, "incomplete")
        controller = Automations(self.window, vault=vault)
        controller.start()
        self.assertEqual(controller.blocked, "storage")
        self.assertFalse(controller.clock.isActive())
        self.assertEqual(vault.read(BOOK), "incomplete")
        controller.shutdown()
