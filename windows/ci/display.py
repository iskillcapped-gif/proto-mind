"""Exercise the desktop with Qt display scaling, in an isolated UI profile."""

import os
import sys
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QColor, QCursor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from windows import appearance, language
from windows.color_settings import WorkspaceColors
from windows.design import setup
from windows.media import MediaPreview
from windows.shell import Desktop
from windows.storage import Profile, Store
from windows.voice import VoicePanel


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    language.use("ru")
    setup(app)
    area = app.primaryScreen().availableGeometry()
    errors = []
    def report(*exc):
        errors.append("".join(traceback.format_exception(*exc)))
        sys.__excepthook__(*exc)

    sys.excepthook = report

    def pump():
        for _ in range(9):
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            time.sleep(0.012)
            if errors:
                raise RuntimeError(errors[0])

    def fits(widget, label):
        pump()
        rect = widget.geometry()
        print(
            "Scale",
            widget.devicePixelRatioF(),
            label,
            "size",
            rect.getRect(),
            "area",
            area.getRect(),
            flush=True,
        )
        assert widget.isVisible()
        assert rect.width() <= area.width() and rect.height() <= area.height()
        if label:
            path = output / (label + "-" + str(round(widget.devicePixelRatioF() * 100)) + ".png")
            assert widget.grab().save(str(path))

    # Move the pointer only in a disposable runner or the virtual Qt screen.
    check_pointer = app.platformName() == "offscreen" or (
        os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    )

    def hover(cube, target, label):
        tip = cube.tips
        center = cube.area.center() if target is cube else target.rect().center()
        QCursor.setPos(target.mapToGlobal(center))
        for _ in range(16):
            pump()
            if tip.target is target and tip.isVisible():
                break
        assert tip.target is target and tip.isVisible(), label
        assert not tip.isActiveWindow() and not cube.pinned
        assert area.contains(tip.geometry()) and not cube.geometry().intersects(tip.geometry())
        for line in (tip.title, tip.detail, tip.key):
            if line.isVisible():
                assert line.width() >= line.sizeHint().width() and line.height() >= line.sizeHint().height()
        # Render only the test widgets, without capturing the desktop underneath.
        bounds = tip.geometry().united(cube.geometry()).adjusted(-12, -12, 12, 12)
        scale = cube.devicePixelRatioF()
        frame = QPixmap(bounds.size() * scale)
        frame.setDevicePixelRatio(scale)
        frame.fill(QColor("#101215"))
        painter = QPainter(frame)
        for item in (cube, tip):
            painter.drawPixmap(item.pos() - bounds.topLeft(), item.grab())
        painter.end()
        assert frame.save(str(output / f"{label}-{round(scale * 100)}.png"))

    with TemporaryDirectory(prefix="PM Display ") as temp:
        profile = Profile(Path(temp).resolve() / "Test")
        profile.prepare()
        store = Store(profile)
        normal = Desktop(store, testing=True)
        normal.start()
        fits(normal, "")
        normal.resize(min(740, area.width() - 20), min(520, area.height() - 45))
        normal.move(area.topLeft())
        normal.show_side(1, True)
        normal.show_side(2, True)
        pump()
        assert normal.overlay_sidebar and normal.sidebar.isHidden()
        assert all(
            p.isVisible() and normal.rect().contains(p.mapTo(normal, p.rect().bottomRight()))
            for p in normal.panes
        )
        normal.panes[0].sidebar_toggle.click()
        pump()
        assert normal.sidebar.isVisible()
        normal.toggle_sidebar()
        fits(normal, "compact")
        normal.show_side(2, False)
        normal.show_side(1, False)
        pump()
        assert normal.sidebar.isVisible() and not normal.overlay_sidebar and normal.base.count() == 2
        prefs = normal.settings(normal, "voice")
        fits(prefs, "voice-settings")
        prefs.accept()
        pump()
        colors = normal.settings(normal, "windows")
        panel_colors = colors.findChild(WorkspaceColors)
        assert panel_colors is not None
        if app.platformName() == "windows" or sys.platform == "darwin":
            # Pass Unicode code points: the PySide QChar overload of inFont()
            # can report Cyrillic missing even when Qt renders real glyphs.
            font = panel_colors.caption.fontMetrics()
            assert all(font.inFontUcs4(ord(c)) for c in "ABCЯабБ"), "Missing GUI font coverage"
        for hue in (262, 40, 9, None):
            panel_colors.select(hue)
            fits(colors, "windows-appearance-" + str(hue))
            assert panel_colors.rect().contains(panel_colors.buttons[-1].geometry())
        colors.accept()
        pump()
        clip = MediaPreview(normal, normal.active_chat(), normal)
        clip.show()
        fits(clip, "clip-small")
        clip.reject()
        pump()
        panel = VoicePanel(normal, normal.active_chat(), demo=True)
        panel.show()
        panel.show_phase("listening")
        panel.draft("Открой последний проект")
        fits(panel, "speaking-small")
        assert panel.rect().contains(panel.end.mapTo(panel, panel.end.rect().bottomRight()))
        panel.collapse()
        fits(normal.cube, "voice-cube")
        assert not panel.isVisible() and all(c.isVisible() for c in normal.cube.call_controls)
        if check_pointer:
            for ctl, name in zip(normal.cube.call_controls, ("expand", "mic", "end")):
                hover(normal.cube, ctl, "voice-hint-" + name)
        normal.cube.call_controls[0].click()
        fits(panel, "")
        panel.close()
        if check_pointer:
            normal.toggle_cube()
            hover(normal.cube, normal.cube, "cube-hint")
            for ctl, name in zip(normal.cube.controls, ("top", "bottom", "voice", "window", "tasks")):
                hover(normal.cube, ctl, "cube-hint-" + name)
            QCursor.setPos(area.topLeft())
            for _ in range(4):
                pump()
            assert not normal.cube.tips.isVisible() and not normal.isVisible()
            normal.toggle_cube()
        normal.open_home()
        appearance.select(store, 262)
        fits(normal, "windows-pulse")
        if normal.cube.isVisible():
            fits(normal.cube, "windows-cube")
        appearance.select(store, None)
        normal.close()
        pump()
        assert store.get("sidebar") and len(store.get("base_sizes")) == 2
        store.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]))
