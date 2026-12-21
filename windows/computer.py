"""Exclusive, visible, per-turn Windows screen sharing and interaction."""

from __future__ import annotations

import base64
import ctypes
import json
import time
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from windows.action_preview import Observation
from windows.bridge import ROOT, environment, runtime
from windows.design import GOLD, RED, box, button, text
from windows.input_driver import Driver, Frame, prepare
from windows.language import t
from windows.win32 import api, checked, windows


class StopBar(QWidget):
    """Stay operable while PM itself is in cube mode or minimized."""

    KEY = 0x441

    def __init__(self, stop):
        super().__init__(
            None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setObjectName("stopBar")
        self.setStyleSheet("#stopBar {background:#231d1b;border:1px solid #966946}")
        self.stop = stop
        layout = box(self, row=True, margin=(10, 5, 6, 5), gap=10)
        self.caption = text("", 13, GOLD, True)
        layout.addWidget(self.caption)
        label = t("Stop", "Остановить")
        layout.addWidget(button("stop", label, stop, label=" " + label, color=RED, style="neutral"))
        self.registered = False

    def share(self, who):
        if not self.registered:
            self.registered = api()[0].RegisterHotKey(int(self.winId()), self.KEY, 0x4003, 0x79)
        shortcut = "    Ctrl+Alt+F10" if self.registered else ""
        self.caption.setText("PM   ·   " + who[:32] + shortcut)
        self.adjustSize()
        rect = self.screen().availableGeometry()
        self.move(rect.center().x() - self.width() // 2, rect.bottom() - self.height() - 14)
        self.show()

    def done(self):
        if self.registered:
            api()[0].UnregisterHotKey(int(self.winId()), self.KEY)
            self.registered = False
        self.hide()

    def nativeEvent(self, kind, message):
        if kind == "windows_generic_MSG" and message:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x312 and msg.wParam == self.KEY:
                self.stop()
                return True, 0
        return super().nativeEvent(kind, message)


def target(query):
    if query is None:
        return None
    key = query.strip().casefold()
    if not key:
        raise ValueError("Use the exact app name or title.")
    matches = [
        item
        for item in windows()
        if key in (item.app.casefold(), Path(item.image).name.casefold(), item.title.casefold())
    ]
    if not matches:
        raise ValueError("No matching visible app. Check the name and restore its window.")
    if len(matches) == 1:
        return matches[0]
    foreground = api()[0].GetForegroundWindow()
    for item in matches:
        if item.hwnd == foreground:
            return item
    raise ValueError("Multiple windows match. Give the full title or bring the intended one to the front.")


class ScreenController(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.owner = None
        self.window = None
        self.enabled = False
        self.mutex = None
        self.bar = StopBar(self.stop)
        self.driver = Driver()
        self.call = self.action = self.proc = None
        self.results = []
        self.guard = QTimer(self, interval=125)
        self.guard.timeout.connect(self.check)
        self.next = QTimer(self, singleShot=True)
        self.next.timeout.connect(self.advance)
        self.until = self.timeout = 0

    def route(self, c, name, args):
        if self.owner and self.owner is not c.run:
            raise ValueError("Another task currently uses the screen.")
        if self.call:
            raise ValueError("Wait for the active screen action.")
        if name == "pm_screen_capture":
            window = target(args["app"])
            if self.enabled and (window.identity if window else None) == self.window:
                self.begin(c)
                return self.grab(activate=True)
            if self.owner:
                self.release(c.run.turn)
            if window:
                heading = t("Share a window?", "Открыть доступ к окну?")
                message = (
                    window.title[:400]
                    + "\n"
                    + window.image
                    + "\n\n"
                    + t(
                        "This task can send screenshots of this window to the model and use the mouse and keyboard in it until you stop sharing, it goes idle or the task ends.",
                        "Задача сможет отправлять модели снимки этого окна и пользоваться в нём мышью и клавиатурой. Доступ закончится при остановке, простое или завершении задачи.",
                    )
                )
            else:
                heading = t("Share the primary screen?", "Показать главный экран?")
                message = t(
                    "This task can send images of everything visible on your main screen to the model. View only. Close private information first.",
                    "Задача сможет отправлять модели всё видимое на главном экране. Только просмотр. Сначала скройте личную информацию.",
                )
            if c.run is not self.owner and (self.owner or self.call):
                raise ValueError("Screen busy.")
            return c.confirm(heading, message, lambda: self.allow(c, window))

        if not (self.enabled and self.owner is c.run and self.driver.frame):
            raise ValueError("Capture the target for this task first.")
        if name == "pm_screen_zoom":
            crop = self.driver.frame.crop(args["region"])
            self.begin(c)
            return self.grab(crop=crop)
        items = prepare(
            args["steps"] if name == "pm_computer_batch" else [args],
            self.driver.frame,
            bool(self.driver.button),
        )
        self.begin(c)
        self.action = self.execute(items, args.get("capture", False))
        self.advance()

    def allow(self, c, window):
        if self.owner or self.call:
            raise ValueError("Screen already in use. Try again when it is free.")
        if not c.valid() or not c.run.screen or not self.host.store.get("screen_tools", False):
            raise ValueError("Screen permission expired.")
        if window:
            checked(window.identity)
        kernel = api()[1]
        ctypes.set_last_error(0)
        mutex = kernel.CreateMutexW(None, False, r"Local\VIRENCORE.ProtoMind.Screen")
        error = ctypes.get_last_error()
        if not mutex or error == 183:
            if mutex:
                kernel.CloseHandle(mutex)
            raise ValueError("The screen is already in use or unavailable.")
        self.mutex = mutex
        self.owner = c.run
        self.window = window.identity if window else None
        self.enabled = True
        self.guard.start()
        self.begin(c)
        self.surface = window.app if window else t("Screen · view only", "Экран · просмотр")
        self.bar.share(self.surface)
        self.grab(activate=True)

    def begin(self, c):
        self.call = c
        self.results = []
        self.until = time.monotonic() + 45

    def valid(self):
        run = self.owner
        return bool(
            run
            and not run.stopping
            and run.screen
            and not self.host.closing
            and self.host.tasks.running.get(run.chat.id) is run
            and (not self.call or self.call.valid())
        )

    def check(self):
        if not self.valid():
            return self.shutdown()
        if self.proc and time.monotonic() > self.timeout:
            return self.fail("Window capture timed out.")
        if not self.call and time.monotonic() > self.until:
            return self.shutdown()
        if self.driver.button or self.driver.keys:
            try:
                self.driver.verify()
            except (OSError, ValueError) as error:
                self.fail(str(error))

    def stop(self):
        if self.owner:
            self.owner.screen = False
        self.shutdown("Screen sharing stopped by the user. Do not resume.")

    def release(self, turn):
        if self.owner and self.owner.turn == turn:
            self.shutdown()

    def shutdown(self, message="Screen sharing has ended."):
        self.guard.stop()
        self.next.stop()
        walk = getattr(getattr(self.host, "duck", None), "walk", None)
        if self.owner and walk:
            walk.trail.release(self.owner.turn)
        if self.owner and self.owner.preview and self.owner.preview.source == "screen":
            self.host.tasks.show_preview(self.owner, None)
        self.driver.reset()
        self.driver.frame = None
        if self.proc:
            proc, self.proc = self.proc, None
            proc.kill()
        self.bar.done()
        if self.mutex:
            api()[1].CloseHandle(self.mutex)
        self.mutex = self.owner = self.window = self.action = None
        self.enabled = False
        call, self.call = self.call, None
        if call:
            call.finish(error=message)

    def fail(self, message):
        if self.action or self.results:
            count = sum(r.get("ok", False) for r in self.results)
            message = (
                f"{count} step(s) completed. Further effects are possible. Check before retrying. {message}"
            )
        self.shutdown(message)

    def finish(self, data):
        call, self.call = self.call, None
        self.action = None
        self.until = time.monotonic() + (5 if self.driver.button else 45)
        call.finish(data)

    def attend(self, point):
        walk = getattr(getattr(self.host, "duck", None), "walk", None)
        if walk and self.valid():
            walk.screen_action(point, self.owner.turn, self.driver.frame, self.bar)

    def execute(self, items, capture):
        for item in items:
            result = {"action": item[0]}
            self.results.append(result)
            point = yield from self.driver.perform(item, result, attention=self.attend)
            if self.valid() and self.owner.preview and self.owner.preview.source == "screen":
                self.host.tasks.show_preview(self.owner, self.owner.preview.stepped(item[0], point))
        if capture:
            yield 200
        return capture

    def advance(self):
        if not self.valid() or not self.action:
            return self.shutdown()
        try:
            self.next.start(next(self.action))
        except StopIteration as done:
            self.action = None
            if done.value:
                self.grab()
            else:
                self.finish(dict(steps=self.results))
        except (ValueError, RuntimeError, OSError) as error:
            self.fail(str(error))

    def grab(self, *, crop=None, activate=False):
        if not self.valid():
            return self.shutdown()
        if self.window:
            try:
                info = checked(self.window)
            except (ValueError, OSError) as error:
                return self.fail(str(error))
            if activate:
                api()[0].SetForegroundWindow(info.hwnd)
        job = dict(identity=self.window, rect=self.driver.frame.rect if crop else None, crop=crop)
        p = self.proc = QProcess(self)
        self.timeout = time.monotonic() + 7
        p.setProcessEnvironment(environment())
        p.setWorkingDirectory(str(ROOT))
        p.setStandardErrorFile(QProcess.nullDevice())
        p.finished.connect(lambda *_: self.captured(p, crop))
        p.errorOccurred.connect(lambda e: self.captured(p, crop) if e == QProcess.FailedToStart else None)
        p.start(runtime(), ["-X", "utf8", "-s", "-B", "-m", "windows.screenshot"])
        p.write(json.dumps(job).encode() + b"\n")
        p.closeWriteChannel()

    def captured(self, p, crop):
        p.deleteLater()
        if self.proc is not p:
            return
        self.proc = None
        if not self.valid():
            return self.shutdown()
        try:
            data = json.loads(bytes(p.readAllStandardOutput()))
            if "error" in data:
                return self.fail(data["error"])
            rect = tuple(data.pop("rect"))
            if self.window and checked(self.window).rect != rect:
                return self.fail("Window moved during capture.")
            if not crop:
                self.driver.frame = Frame(self.window, rect, data["width"], data["height"])
            data["zoom"] = bool(crop)
            data["view_only"] = not self.window
            data["focused"] = bool(self.window and api()[0].GetForegroundWindow() == self.window[0])
            if self.results:
                data["steps"] = self.results
            self.preview_frame(data, rect, crop)
            self.finish(data)
        except (ValueError, TypeError, KeyError, OSError):
            self.fail("Unable to capture this window. Inspect it manually.")

    def preview_frame(self, data, rect, crop):
        # Reuse the already-authorized JPEG. Never read a second window.
        try:
            image = QImage.fromData(base64.b64decode(data["image_url"].partition(",")[2], validate=True), "JPEG")
            if image.isNull() or not self.valid():
                return
            left, top, right, bottom = rect
            x, y, w, h = crop or (0, 0, right - left, bottom - top)
            item = Observation("screen", self.surface, "zoom" if crop else "inspect", image,
                               region=(left + x, top + y, w, h))
            self.host.tasks.show_preview(self.owner, item)
        except (RuntimeError, KeyError, TypeError, ValueError):
            return
