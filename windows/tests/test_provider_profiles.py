"""Temporary profiles only, including legacy duplicate ChatGPT labels."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QInputDialog

from windows import language
from windows.providers import Connections, Limits, Picker, account_labels, choices
from windows.storage import Model, Profile, Store
from windows.tests.qt_lifetime import dispose


class FixtureTasks(QObject):
    cloudChanged = Signal(bool)

    def __init__(self):
        super().__init__()
        self.running = {}
        self.service = Mock()


class ProfileListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(language.use, language.current)
        language.use("ru")
        tmp = TemporaryDirectory(prefix="pm-profiles-")
        self.addCleanup(tmp.cleanup)
        profile = Profile(Path(tmp.name).resolve() / "profile")
        profile.prepare()
        self.store = Store(profile)
        self.addCleanup(self.store.close)
        self.host = SimpleNamespace(store=self.store, tasks=FixtureTasks(), chat_changed=Mock())
        self.first, self.second = str(uuid4()), str(uuid4())
        self.accounts = {self.first: "GPT", self.second: "GPT"}
        self.store.set("accounts", self.accounts)
        self.chat = self.store.create(model=Model(account=self.second))
        self.view = self.own(Connections(self.host, self.store.chat(self.chat).model, Mock()))
        self.confirm = self.enterContext(patch("windows.providers.ask", return_value=True))
        self.warn = self.enterContext(patch("windows.providers.warn"))

    def own(self, widget):
        self.addCleanup(dispose, widget)
        return widget

    def test_hide_then_restore_the_exact_duplicate_without_cloud_access(self):
        self.assertEqual(self.view.source.currentText(), "ChatGPT · GPT (2)")
        self.assertTrue(self.view.restore_profile.isHidden())
        self.store.update(self.chat, draft="Unsent")
        before = self.store.chat(self.chat)
        self.view.hide_profile.click()
        self.assertIn("GPT (2)", self.confirm.call_args.args[1])
        self.assertEqual(self.store.get("hidden_accounts"), [self.second])
        self.assertEqual(self.store.get("accounts"), self.accounts)
        self.assertEqual(self.store.chat(self.chat), before)
        self.assertIsNone(self.store.get("default_model"))
        self.assertEqual(self.view.source.itemText(1), "ChatGPT · GPT (1)")
        self.assertEqual(self.view.source.findText("ChatGPT · GPT (2)"), -1)
        self.assertFalse(self.view.restore_profile.isHidden())
        self.assertTrue(self.view.hide_profile.isHidden())
        with patch("windows.providers.pop") as popup:
            self.view.restore_profile.click()
            menu = popup.call_args.args[1]
            self.assertEqual([a.text() for a in menu.actions()], ["ChatGPT · GPT (2)"])
            menu.actions()[0].trigger()
        self.assertEqual(self.view.source.currentData(), ("codex", self.second, ""))
        self.assertEqual(self.store.get("hidden_accounts"), [])
        self.assertTrue(self.view.restore_profile.isHidden())
        self.assertEqual(self.store.chat(self.chat), before)
        self.host.tasks.service.assert_not_called()

    def test_reopen_keeps_the_bound_profile_in_its_chat_and_limits_only(self):
        self.view.hide_account()
        reopened = Store(self.store.profile)
        self.addCleanup(reopened.close)
        self.host.store = reopened
        self.assertNotIn(("codex", self.second, ""), dict(choices(reopened)).values())
        picker = self.own(Picker(self.host, self.chat, None))
        self.assertEqual(picker.selected_source(), Model(account=self.second))
        self.assertIn("Скрыт", picker.origin.currentText())
        self.assertFalse(picker.default.isEnabled())
        picker.origin.setCurrentIndex(0)
        self.assertTrue(picker.default.isEnabled())
        picker.default.setChecked(True)
        picker.origin.setCurrentIndex(2)
        self.assertFalse(picker.default.isChecked())
        limits = self.own(Limits(None, self.host, reopened.chat(self.chat).model))
        self.assertEqual(limits.combo.currentData(), ("codex", self.second, ""))
        self.assertIn("Скрыт", limits.combo.currentText())
        self.assertEqual(reopened.chat(reopened.create()).model, Model())

    def test_cancel_default_active_task_and_primary_are_protected(self):
        self.confirm.return_value = False
        self.view.hide_account()
        self.assertIsNone(self.store.get("hidden_accounts"))
        self.confirm.return_value = True
        self.store.set("default_model", {"account": self.second})
        self.view.hide_account()
        self.assertEqual(self.store.chat(self.store.create()).model.account, self.second)
        self.store.set("default_model", {})
        self.host.tasks.running[self.chat] = SimpleNamespace(chat=self.store.chat(self.chat))
        self.view.hide_account()
        self.assertEqual(self.warn.call_count, 2)
        for model in (Model(), Model("claude"), Model("mock")):
            self.view.repopulate(model)
            self.assertTrue(self.view.hide_profile.isHidden())
            self.view.hide_account()
        self.assertEqual(self.confirm.call_count, 1)
        self.assertIsNone(self.store.get("hidden_accounts"))

    def test_revalidate_after_confirmation(self):
        def change(*args):
            self.store.set("default_model", {"account": self.second})
            return True

        self.confirm.side_effect = change
        self.view.hide_account()
        self.warn.assert_called_once()
        self.assertIsNone(self.store.get("hidden_accounts"))

    def test_picker_closing_settings_returns_to_previous_source(self):
        key = self.store.create(model=Model("mock"))
        picker = self.own(Picker(self.host, key, None, initial=Model(account=self.second)))
        self.view.hide_account()
        picker.reload()
        self.assertEqual(picker.selected_source(), Model("mock"))
        self.assertEqual(self.store.chat(key).model, Model("mock"))

    def test_stale_picker_cannot_apply_a_profile_hidden_in_another_window(self):
        key = self.store.create(model=Model("mock"))
        self.store.set("consent", True)
        self.host.tasks.service.side_effect = lambda method, args, done, **kw: done(
            {"models": ["demo"]}, None
        )
        picker = self.own(Picker(self.host, key, None, initial=Model(account=self.second)))
        self.assertTrue(picker.acceptButton.isEnabled())
        picker.default.setChecked(True)
        self.view.hide_account()
        picker.apply()
        self.warn.assert_called_once()
        self.assertEqual(self.store.chat(key).model, Model("mock"))
        self.assertEqual(picker.selected_source(), Model("mock"))
        self.assertIsNone(self.store.get("default_model"))

    def test_prevent_copying_visible_hidden_or_generated_labels(self):
        self.view.hide_account()
        for name in (" gpt  ", "GPT   (2)", "PRIMARY", "основной"):
            with patch.object(QInputDialog, "getText", return_value=(name, True)):
                self.view.add_account()
        self.assertEqual(self.warn.call_count, 4)
        self.assertEqual(self.store.get("accounts"), self.accounts)
        with patch.object(QInputDialog, "getText", return_value=("  My   Work  ", True)):
            self.view.add_account()
        self.assertEqual(self.view.source.currentText(), "ChatGPT · My Work")
        self.assertEqual(self.store.get("hidden_accounts"), [self.second])

    def test_legacy_numbered_names_and_both_locales(self):
        self.store.set("accounts", dict(self.accounts, extra="GPT (1)", other="primary"))
        self.assertEqual(
            list(account_labels(self.store).values()), ["GPT (2)", "GPT (3)", "GPT (1)", "primary (1)"]
        )
        language.use("en")
        self.store.set("hidden_accounts", [self.first, self.second])
        self.assertIn("ChatGPT · GPT (2) · Hidden", dict(choices(self.store, active=self.first)))
        self.view.restore_account(self.second)
        self.assertEqual(self.store.get("hidden_accounts"), [self.first])
        self.assertEqual(self.view.source.currentText(), "ChatGPT · GPT (3)")
