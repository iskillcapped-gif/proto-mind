"""Exercise the same widgets as the desktop using only a throwaway profile."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor

from windows import appearance, language
from windows.color_settings import WorkspaceColors
from windows.design import setup
from windows.shell import Desktop
from windows.storage import Profile, Store
from windows.tests.qt_lifetime import dispose


class ColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def setUp(self):
        tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        profile = Profile(root / "profile")
        profile.prepare()
        self.store = Store(profile)
        self.addCleanup(self.store.close)
        self.addCleanup(appearance.apply, self.app, None)
        self.store.set("default_model", {"provider": "mock"})

    def test_tint_is_readable_isolated_and_reversible(self):
        self.assertIsNone(self.store.get(appearance.PREF))
        for value in (True, 500, -42, 2.1, "262", {}, None):
            self.assertIsNone(appearance.valid(value))
        for degree in range(360):
            self.assertGreater(appearance.luminance(QColor(appearance.ink(degree))), 0.50)
        appearance.select(self.store, 262)
        appearance.apply(self.app, None)
        appearance.restore(self.store)
        self.assertEqual(appearance.CURRENT, 262)
        self.assertEqual(appearance.ui("#ffc082"), "#ffc082")
        self.assertEqual(appearance.ui("#ff8c92"), "#ff8c92")
        guest = Profile(self.store.profile.root.parent / "guest", guest=True)
        guest.prepare()
        other = Store(guest)
        self.addCleanup(other.close)
        appearance.restore(other)
        self.assertIsNone(appearance.CURRENT)
        appearance.select(other, 141)
        self.assertIsNone(other.get(appearance.PREF))
        self.assertEqual(self.store.get(appearance.PREF), 262)

    def test_pixels_keep_alpha_and_use_new_color(self):
        for mark in ("cube", "pulse"):
            base = appearance.artwork(mark, None)
            tinted = appearance.artwork(mark, 262)
            self.assertFalse(base.isNull())
            self.assertNotEqual(base, tinted)
            self.assertEqual(bytes(base.constBits()[3::4]), bytes(tinted.constBits()[3::4]))
            self.assertEqual(base, appearance.artwork(mark, None))

    def test_change_while_in_pulse_keeps_open_chats(self):
        host = Desktop(self.store, testing=True)
        self.addCleanup(dispose, host)
        self.addCleanup(host.close)
        host.start()
        host.open_home()
        host.resize(1200, 810)
        active = host.active_chat()
        views = [p.chat for p in host.panes]
        view = host.active_view()
        view.input.setPlainText("Keep my draft")
        sheet = host.settings(host, "windows")
        self.app.processEvents()
        colors = sheet.findChild(WorkspaceColors)
        self.assertTrue(colors.isVisible())
        original_icon = host.sidebar.home_button.icon().cacheKey()
        colors.buttons[2].click()
        self.app.processEvents()
        self.assertEqual(self.store.get(appearance.PREF), 262)
        self.assertIn(appearance.accent(), self.app.styleSheet())
        self.assertNotEqual(original_icon, host.sidebar.home_button.icon().cacheKey())
        self.assertEqual(views, [p.chat for p in host.panes])
        self.assertEqual(host.active_chat(), active)
        self.assertEqual(view.input.toPlainText(), "Keep my draft")
        self.assertEqual(colors.slider.value(), 262)
        slider = colors.slider
        QTest.mouseClick(slider, Qt.LeftButton, Qt.NoModifier, QPoint(9, 12))
        self.assertEqual(self.store.get(appearance.PREF), 0)
        QTest.keyClick(slider, Qt.Key_Right)
        self.assertEqual(self.store.get(appearance.PREF), 1)
        colors.reset.click()
        self.assertIsNone(self.store.get(appearance.PREF))
        self.assertTrue(colors.buttons[0].isChecked())
        self.assertFalse(colors.reset.isEnabled())
        if directory := os.getenv("PM_COLORS_GALLERY"):
            folder = Path(directory)
            folder.mkdir(parents=True, exist_ok=True)
            self.addCleanup(language.use, language.current)
            for hue in (262, 40, 9, None):
                colors.select(hue)
                self.app.processEvents()
                sheet.grab().save(str(folder / f"windows-appearance-{hue}.png"))
            colors.select(262)
            sheet.accept()
            self.app.processEvents()
            host.grab().save(str(folder / "windows-pulse.png"))
            host.cube.grab().save(str(folder / "windows-cube.png"))
