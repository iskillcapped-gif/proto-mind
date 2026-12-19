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

    def test_timeline_reason_exact_navigation_and_archive_filter(self):
        from windows.learning import LearningExplanation
        from windows.memory_sources import memory_archive, destination
        from windows.storage import Model
        self.store.set("learning_mode", "automatic")
        host = self.host()
        old = self.key
        project = self.store.chat(old).project
        eur = "Мы решили использовать евро для сметы проекта Northstar."
        usd = "Мы решили использовать доллары для сметы проекта Northstar вместо евро."
        reason = "Клиент Northstar попросил смету в долларах, потому что бухгалтерия в США."
        self.run_turn(eur)
        self.key = self.store.create(project, Model("codex", "fixture-model"))
        _, change = self.run_turn(usd)
        self.run_turn(reason)
        self.key = self.store.create(project, Model("codex", "fixture-model"))
        owner = self.store.chat(self.key)
        _, check = self.run_turn("В какой валюте составлять смету проекта Northstar?")
        self.assertEqual(check["knowledge_context"]["project_recall"]["selected_ids"], change["learning"]["ids"])
        q, _ = self.run_turn("Почему смета Northstar в долларах?")
        sheet = LearningExplanation(host, host, self.key, turn=q)
        sheet.show()
        self.assertEqual({s["excerpt"] for s in sheet.sources}, {eur, usd, reason})
        previous = next(s for s in sheet.sources if s["excerpt"] == eur)
        self.assertEqual(destination(self.store, owner, previous), (old, self.store.messages(old)[0]["seq"]))
        from types import SimpleNamespace
        from windows.find import FindBar
        view = QWidget(host)
        view.key = self.key
        view.findbar = FindBar(view)
        view.findbar.setParent(view)
        refreshed = []
        view.refresh = refreshed.append
        host.panes = [SimpleNamespace(chat=view, shown=True, index=0)]
        host.open_chat = lambda key, pane: setattr(host.panes[pane].chat, "key", key)
        sheet.list.setCurrentRow(sheet.sources.index(previous))
        sheet.open_message_button.click()
        self.assertEqual(refreshed, [old])
        self.assertEqual(view.findbar.active, self.store.messages(old)[0]["seq"])
        self.assertEqual(view.findbar.query.text(), eur)
        sheet.close()
        library = LearningLibrary(host, host, self.key)
        library.show()
        library.view.setCurrentIndex(library.view.findData("history"))
        self.assertEqual(len(library.rows), 1)
        self.assertEqual(library.rows[0]["content"], eur)
        self.assertFalse(library.actions["restore"].isEnabled())
        library.query.setText("Northstar")
        library.load()
        self.assertEqual({r["content"] for r in library.rows}, {eur, usd, reason})
        library.close()
        self.store.update(old, archived=True)
        self.assertIsNone(destination(self.store, owner, previous))
        self.assertFalse(any(s[0] == old for s in memory_archive(self.store, owner)["runs"]))
        sheet = LearningExplanation(host, host, self.key, turn=q)
        self.assertEqual({s["excerpt"] for s in sheet.sources}, {usd, reason})
        sheet.close()
        self.store.update(old, archived=False)
        self.assertTrue(any(s[0] == old for s in memory_archive(self.store, owner)["runs"]))
        with self.store.db:
            self.store.db.execute("UPDATE messages SET text=? WHERE chat=? AND role='assistant'", ("Edited", old))
        self.assertFalse(any(s[0] == old for s in memory_archive(self.store, owner)["runs"]))
        self.assertIsNone(destination(self.store, owner, previous))

    def test_review_shows_previous_choice_without_passive_save(self):
        self.store.set("learning_mode", "review")
        host = self.host()
        old = "We decided to use SQLite for Atlas."
        new = "We decided to use DuckDB instead of SQLite for Atlas."
        for i, message in enumerate((old, new)):
            turn, _ = self.run_turn(message)
            offer = LearningOffer(host, host, self.key, turn)
            offer.show()
            if i:
                from PySide6.QtWidgets import QPlainTextEdit
                self.assertIn(old, offer.findChild(QPlainTextEdit).toPlainText())
                library = LearningLibrary(host, host, self.key)
                self.assertEqual([r["content"] for r in library.rows], [old])
                library.close()
            offer.acceptButton.click()
        library = LearningLibrary(host, host, self.key)
        self.assertEqual([r["content"] for r in library.rows], [new])
        self.assertEqual(len(library.rows[0]["sources"]), 2)
        library.close()
