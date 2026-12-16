"""Hover and focus checks. Pointer positions are synthetic, even on a real desktop."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QApplication

from windows import language
from windows.hints import hints, place_hint
from windows.shell import Desktop
from windows.storage import Profile, Store
from windows.tests.qt_lifetime import dispose
from windows.voice import VoicePanel


class HintPlacement(unittest.TestCase):
    def test_edges_and_secondary_screen(self):
        for screen in (QRect(5, 5, 790, 590), QRect(-1435, -280, 1430, 820), QRect(20, 20, 780, 218)):
            size = QSize(300, 54)
            for pt in (
                screen.topLeft(),
                screen.topRight(),
                screen.bottomLeft(),
                screen.bottomRight(),
                screen.center(),
            ):
                box = QRect(0, 0, 111, 112)
                box.moveLeft(min(pt.x(), screen.right() - box.width() + 1))
                box.moveTop(min(pt.y(), screen.bottom() - box.height() + 1))
                for below in (False, True):
                    hint = QRect(place_hint(box, size, screen, below=below), size)
                    self.assertTrue(screen.contains(hint))
                    self.assertFalse(hint.intersects(box))


class HoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(language.use, language.current)
        language.use("ru")
        temp = TemporaryDirectory(prefix="pm-hints-")
        self.addCleanup(temp.cleanup)
        profile = Profile(Path(temp.name).resolve() / "temp")
        profile.prepare()
        self.store = Store(profile)
        self.addCleanup(self.store.close)
        self.host = Desktop(self.store, testing=True)
        self.addCleanup(self.close)
        self.host.start()
        self.cube = self.host.cube
        self.pane = self.host.panes[0]
        self.tip = hints()
        self.pos = QPoint(-4000, -4000)
        mouse = SimpleNamespace(pos=lambda: self.pos)
        for source in ("windows.cube.QCursor", "windows.hints.QCursor"):
            self.enterContext(patch(source, mouse))
        self.app.processEvents()

    def close(self):
        self.tip.dismiss()
        self.host.close()
        dispose(self.host)

    def hover(self, target):
        pos = self.cube.area.center() if target is self.cube else target.rect().center()
        self.pos = target.mapToGlobal(pos)
        if target.window() is self.cube:
            self.cube.watch()
        else:
            self.tip.eventFilter(target, QEvent(QEvent.Enter))
        self.assertIs(self.tip.target, target)
        self.tip.present()
        self.app.processEvents()
        self.assertTrue(self.tip.isVisible())
        self.assertTrue(self.tip.screen().availableGeometry().contains(self.tip.geometry()))
        if target.window() is self.cube:
            self.assertFalse(self.tip.geometry().intersects(self.cube.geometry()))
        for item in (self.tip.title, self.tip.key, self.tip.detail):
            if item.isVisible():
                self.assertGreaterEqual(item.width(), item.sizeHint().width())
                self.assertGreaterEqual(item.height(), item.sizeHint().height())

    def test_toolbar_compact_switches_and_shortcuts(self):
        self.pane.resize(620, 450)
        self.assertEqual(self.pane.cube_button.text().strip(), "Куб")
        self.hover(self.pane.cube_button)
        self.assertEqual(self.tip.title.text(), "Свернуть в куб")
        self.assertEqual(self.tip.key.text(), "Ctrl+Shift+Пробел")
        self.hover(self.pane.chat.mic)
        self.assertTrue(self.tip.key.isHidden())
        self.hover(self.pane.chat.models)
        self.assertFalse(self.tip.detail.isHidden())
        self.pane.resize(350, 415)
        self.assertFalse(self.pane.cube_button.text())
        self.assertIn("Свернуть в куб", self.pane.cube_button.accessibleName())
        self.pane.switches[0].click()
        self.assertTrue(self.pane.switches[0].isChecked())
        self.assertIn("Скрыть верхнее", self.pane.switches[0].toolTip())
        self.pane.cube_button.click()
        self.assertIn("Вернуться", self.pane.cube_button.toolTip())

    def test_preview_does_not_steal_input_or_stick(self):
        self.host.toggle_cube()
        self.hover(self.cube)
        self.assertTrue(self.host.isVisible())
        self.assertTrue(self.tip.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(self.tip.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(self.tip.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertFalse(self.cube.pinned)
        for ctl in self.cube.controls:
            self.hover(ctl)
            self.assertEqual(self.tip.title.text(), ctl.accessibleName())
        self.cube.drag = (self.pos, self.cube.pos())
        self.cube.watch()
        self.assertTrue(self.tip.isHidden())
        self.cube.drag = None
        self.pos = QPoint(-4000, -4000)
        self.cube.until = 0
        self.cube.watch()
        self.assertTrue(self.host.isHidden())
        self.assertFalse(self.tip.timer.isActive())

    def test_folded_mic_and_call_actions_update_in_place(self):
        voice = self.host.voice = VoicePanel(self.host, self.host.active_chat(), demo=True)
        voice.show()
        voice.collapse()
        expand, mic, end = self.cube.call_controls
        self.assertFalse(mic.isEnabled())
        self.hover(mic)
        self.assertIn("недоступен", self.tip.title.text())
        voice.show_phase("listening")
        self.assertEqual(self.tip.title.text(), "Выключить микрофон")
        voice.muted = True
        voice.show_phase("paused")
        self.assertEqual(self.tip.title.text(), "Включить микрофон")
        self.hover(end)
        self.assertIn("Завершить", self.tip.title.text())
        self.assertIn("Задачи", self.tip.detail.text())
        self.hover(expand)
        voice.draft("Transient private words")
        self.assertIn("проверить фразу", self.tip.title.text())
        self.hover(self.cube)
        self.assertNotIn("private", self.cube.toolTip())
        self.assertIn("развернуть", self.tip.detail.text())
        self.host.toggle_cube()
        self.hover(self.cube)
        self.assertIn("закрепить", self.tip.detail.text())
        self.hover(mic)
        voice.close()
        self.assertTrue(self.tip.isHidden())
        self.assertTrue(self.cube.isVisible())

    def test_leave_cancels_delayed_hint(self):
        b = self.pane.cube_button
        self.tip.eventFilter(b, QEvent(QEvent.Enter))
        self.assertTrue(self.tip.timer.isActive())
        self.tip.eventFilter(b, QEvent(QEvent.Leave))
        self.assertIsNone(self.tip.target)
        self.assertFalse(self.tip.timer.isActive())
        self.assertTrue(self.tip.isHidden())
