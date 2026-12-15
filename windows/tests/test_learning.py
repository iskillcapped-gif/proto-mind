"""Both learning modes through the desktop task controller and actual Qt sheets."""
import json
import unittest

from PySide6.QtWidgets import QApplication, QWidget

from windows.learning import LearningLibrary, LearningOffer
from windows.tests import test_suggestions as fixture
from windows.tests.qt_lifetime import dispose


class ProjectExperienceTests(unittest.TestCase):
    setUp = fixture.NoteTests.setUp

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def host(self):
        parent = QWidget()
        self.addCleanup(dispose, parent)
        self.addCleanup(parent.close)
        parent.tasks = self.tasks
        parent.store = self.store
        parent.chat_changed = lambda *_: None
        parent.closing = False
        return parent

    def run_turn(self, text, **kwargs):
        self.tasks.start(self.key, text, use_plan=True, **kwargs)
        row = self.store.messages(self.key)[-1]
        self.assertEqual(row["status"], "complete", row["text"])
        return row["turn"], json.loads(row["detail"])

    def test_offer_read_only_until_checked_then_rating_hides_and_restores(self):
        self.store.set("learning_mode", "review")
        host = self.host()
        turn, detail = self.run_turn(self.prompt + "\nЯ предпочитаю короткие ответы.")
        self.assertEqual(detail["learning"], {"state": "review", "count": 2})
        self.assertNotIn("memory_suggestions", detail)
        dialog = LearningOffer(host, host, self.key, turn)
        dialog.show()
        self.assertEqual(len(dialog.checks), 2)
        self.assertFalse((self.profile.state / "project_learning").exists())
        list(dialog.checks.values())[1].setChecked(False)
        dialog.acceptButton.click()
        self.assertTrue(self.store.get("learning.reviewed." + turn))
        library = LearningLibrary(host, host, self.key)
        library.show()
        self.assertEqual(len(library.rows), 1)
        self.assertEqual(library.rows[0]["content"], self.note)
        for action in ("helpful", "archive", "restore"):
            self.assertTrue(library.actions[action].isEnabled())
            library.actions[action].click()
            self.assertEqual(library.rows[0]["state"], "archived" if action == "archive" else "active")
        library.query.setText("Про билеты")
        library.load()
        self.assertEqual(library.rows, [])
        self.assertFalse(library.actions["archive"].isEnabled())
        library.close()

    def test_automatic_no_new_prompt_and_explicit_disable(self):
        self.store.set("learning_mode", "automatic")
        _, first = self.run_turn("Вывод на будущее: при двойном добавлении билетов проверяй повторную подписку на событие клика.")
        self.assertEqual(first["learning"]["state"], "saved")
        _, next_turn = self.run_turn("Одно нажатие удваивает количество мест в заказе")
        self.assertEqual(next_turn["knowledge_context"]["project_recall"]["selected_ids"], first["learning"]["ids"])
        self.assertFalse(next_turn["auto_skills"]["selector_attempted"])
        self.store.set("memory_suggestions", False)
        _, off = self.run_turn(self.note)
        self.assertNotIn("learning", off)
        self.store.set("recall", False)
        _, off = self.run_turn("One click adds two tickets")
        self.assertNotIn("knowledge_context", off)
