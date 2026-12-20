"""Look at the real desktop settings and small cube after WebEngine has painted.

For CI use a GitHub-hosted Windows desktop. Local checks use offscreen Qt.
All UI and mock activity belong to a disposable profile. No calls or microphone.
"""

import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt
from PySide6.QtGui import QFontInfo, QTextLayout
from PySide6.QtWidgets import QApplication

from windows import language
from windows.design import setup
from windows.duck import DuckOptions
from windows.shell import Desktop
from windows.storage import Profile, Store


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    setup(app)
    language.use("ru")
    windows = app.platformName() == "windows"
    if windows:
        assert (
            os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
        )

    def advance():
        app.processEvents(QEventLoop.AllEvents, 30)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        time.sleep(0.028)

    def wait(until):
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            advance()
            if until():
                return
        raise AssertionError("Timed out on first painted frame")

    def golden(region):
        pic = region.grab().toImage()
        w, h = pic.width(), pic.height()
        score = 0
        for y in range(0, h, 4):
            for x in range(0, w, 4):
                p = pic.pixelColor(x, y)
                if (
                    p.alpha() > 210
                    and p.red() > 180
                    and p.green() > 105
                    and p.blue() < 165
                ):
                    score += 1
        return score > 10

    def russian(font, sample):
        # Test the actual shaped run including Qt's per-script fallback.
        # A single primary-font query cannot tell us which font was painted.
        layout = QTextLayout(sample, font)
        layout.beginLayout()
        span = layout.createLine()
        span.setLineWidth(620)
        layout.endLayout()
        runs = layout.glyphRuns()
        indices = [g for run in runs for g in run.glyphIndexes()]
        print(
            "Cyrillic",
            QFontInfo(font).family(),
            [run.rawFont().familyName() for run in runs],
            len(indices),
            len(set(indices)),
            flush=True,
        )
        assert indices and all(indices) and len(set(indices)) >= 3, (
            "Cyrillic glyphs not rendered"
        )

    def picture(view, name):
        wait(lambda: view.loaded or view.dead)
        assert not view.dead and view.surface.profile.isOffTheRecord()
        result = []
        view.surface.page.runJavaScript(
            "(()=>{let a=document.querySelector('canvas');if(!a||!a.width)return false;"
            "let mid=a.getContext('2d').getImageData(a.width>>1,a.height>>1,1,1).data;"
            "return mid[0]>150 && mid[3]>230})()",
            0,
            result.append,
        )
        wait(lambda: result)
        assert result[0]
        wait(lambda: golden(view))
        assert view.grab().save(str(out / (name + ".png")))
        print(
            name,
            "drawn by actual WebEngine, center opaque and yellow visible",
            flush=True,
        )

    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        profile = Profile(Path(tmp).resolve() / "Desktop")
        profile.prepare()
        store = Store(profile)
        store.set("default_model", dict(provider="mock"))
        host = Desktop(store, testing=True)
        host.start()
        try:
            sheet = host.settings(host, "windows")
            panel = sheet.findChild(DuckOptions)
            assert panel is not None
            panel.styles.setCurrentIndex(2)
            picture(panel.preview, "duck-large")
            assert sheet.grab().save(str(out / "duck-appearance.png"))
            if windows:
                russian(panel.styles.font(), panel.styles.currentText())
                russian(panel.rest.font(), panel.rest.text())
            sheet.accept()
            advance()
            host.toggle_cube()
            picture(host.cube.picture, "duck-compact")
            assert host.cube.grab().save(str(out / "duck-desktop.png"))
            host.duck.project(3)
            wait(lambda: host.duck.message and host.duck.message.isVisible())
            assert host.duck.message.testAttribute(Qt.WA_TransparentForMouseEvents)
            bubble = host.duck.message.grab().toImage()
            assert bubble.save(str(out / "duck-bubble.png"))
            shade = bubble.pixelColor(8, bubble.height() // 2)
            assert shade.alpha() > 240 and shade.red() > 200
            assert bubble.pixelColor(0, 0).alpha() < 30
            host.duck.pat()
            assert host.duck.message is None
            host.toggle_cube()
        finally:
            host.close()
            host.deleteLater()
            advance()
            store.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
