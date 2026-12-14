"""Exercise the desktop with Qt display scaling, in an isolated UI profile."""

import sys
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from windows import language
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
    sys.excepthook = lambda *exc: errors.append("".join(traceback.format_exception(*exc)))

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
        normal.cube.call_controls[0].click()
        fits(panel, "")
        panel.close()
        normal.close()
        pump()
        assert store.get("sidebar") and len(store.get("base_sizes")) == 2
        store.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]))
