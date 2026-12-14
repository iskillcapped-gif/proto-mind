"""An interactive, explicitly opened Windows console. No model-to-keyboard bridge."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from queue import Empty, Full, Queue

import pyte
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget

from windows.design import SOFT, Elide, ask, box, button, panel, warn
from windows.language import t

ESCAPES = {
    Qt.Key_Return: "\r",
    Qt.Key_Enter: "\r",
    Qt.Key_Backspace: "\x7f",
    Qt.Key_Delete: "\x1b[3~",
    Qt.Key_Tab: "\t",
    Qt.Key_Escape: "\x1b",
    Qt.Key_Left: "\x1b[D",
    Qt.Key_Right: "\x1b[C",
    Qt.Key_Up: "\x1b[A",
    Qt.Key_Down: "\x1b[B",
    Qt.Key_Home: "\x1b[H",
    Qt.Key_End: "\x1b[F",
    Qt.Key_PageUp: "\x1b[5~",
    Qt.Key_PageDown: "\x1b[6~",
}
ANSI = {
    "black": "#737985",
    "red": "#fe888e",
    "green": "#7ce5bb",
    "yellow": "#f4cd8f",
    "blue": "#7fb9f5",
    "magenta": "#ccabf8",
    "cyan": "#86e8e5",
    "white": "#eef1f5",
    "default": "#dbe0e5",
}


def shell(folder, rows, cols):
    if os.name != "nt":
        raise RuntimeError("Interactive ConPTY requires Windows.")
    from winpty import PtyProcess

    from proto_mind.windows_process import base_environment, find_program

    exe = find_program("pwsh.exe") or str(
        Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    return PtyProcess.spawn(
        [exe, "-NoLogo", "-NoProfile"],
        cwd=str(folder),
        env=base_environment(user=True),
        dimensions=(rows, cols),
    )


class ConsoleText(QPlainTextEdit):
    def __init__(self, term):
        super().__init__()
        self.term = term
        self.setReadOnly(True)
        self.setObjectName("terminal")
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setUndoRedoEnabled(False)
        self.setCenterOnScroll(False)
        self.setTabChangesFocus(False)

    def paste_to_shell(self):
        value = QApplication.clipboard().text()
        if any(ord(c) < 32 and c != "\t" for c in value) and not ask(
            self,
            t("Paste multiple commands?", "Вставить команды?"),
            t(
                "Line breaks can execute commands immediately.",
                "Переносы строк могут сразу выполнить команды.",
            ),
        ):
            return
        if len(value) > 16384:
            self.term.host.toast(t("Paste up to 16,384 characters.", "Вставьте до 16 384 символов."), self)
            return
        self.term.write(value)

    def keyPressEvent(self, e):
        key = e.key()
        ctrl = bool(e.modifiers() & Qt.ControlModifier)
        if ctrl and key == Qt.Key_C and self.textCursor().hasSelection():
            self.copy()
            return
        if ctrl and key == Qt.Key_V:
            self.paste_to_shell()
            return
        if ctrl and Qt.Key_A <= key <= Qt.Key_Z:
            self.term.write(chr(key - Qt.Key_A + 1))
        else:
            self.term.write(ESCAPES.get(key, e.text()))
        e.accept()

    def contextMenuEvent(self, e):
        m = self.createStandardContextMenu()
        m.addAction(t("Paste into shell", "Вставить в терминал"), self.paste_to_shell)
        m.exec(e.globalPos())
        m.deleteLater()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self.term, "fit"):
            self.term.fit.start()


class Terminal(QWidget):
    def __init__(self, pane, key):
        super().__init__()
        self.host = pane.host
        self.pane = pane
        self.setWindowTitle("PowerShell")
        self.key = key
        chat = self.host.store.chat(key)
        self.host.store.verify_project(chat.project)
        self.folder = Path(chat.workspace) if chat.workspace else Path.home()
        self.process = None
        self.output = Queue(64)
        self.closed = threading.Event()
        self.screen = pyte.HistoryScreen(80, 20, history=1600, ratio=0.5)
        self.stream = pyte.Stream(self.screen)
        l = box(self, margin=5, gap=4)
        self.header, bar = panel(row=True, gap=4)
        self.title = Elide(str(self.folder), color=SOFT, size=12)
        bar.addWidget(self.title, 1)
        bar.addWidget(
            button(
                "stop",
                t("Interrupt · Ctrl+C", "Остановить команду · Ctrl+C"),
                lambda: self.write("\x03"),
                size=25,
                pixels=14,
            )
        )
        bar.addWidget(
            button("refresh", t("Restart shell", "Перезапустить терминал"), self.restart, size=25, pixels=14)
        )
        l.addWidget(self.header)
        self.console = ConsoleText(self)
        l.addWidget(self.console, 1)
        self.fit = QTimer(self, interval=90, singleShot=True)
        self.fit.timeout.connect(self.geometry_changed)
        self.poll = QTimer(self, interval=42)
        self.poll.timeout.connect(self.pump)
        self.begin()

    def begin(self):
        self.process = shell(self.folder, self.screen.lines, self.screen.columns)
        self.screen.reset()
        self.screen.write_process_input = self.write
        self.closed = threading.Event()
        self.output = Queue(64)
        threading.Thread(
            target=self.read, args=(self.process, self.output, self.closed), name="PM terminal", daemon=True
        ).start()
        self.poll.start()
        self.fit.start()
        QTimer.singleShot(100, self, self.console.setFocus)

    @staticmethod
    def read(proc, out, closed):
        try:
            while not closed.is_set():
                chunk = proc.read(8192)
                if not chunk:
                    if not proc.isalive():
                        break
                    time.sleep(0.04)
                    continue
                while not closed.is_set():
                    try:
                        out.put(chunk, timeout=0.2)
                        break
                    except Full:
                        pass
        except (EOFError, RuntimeError, OSError):
            pass
        finally:
            closed.set()

    def pump(self):
        changed = False
        for _ in range(8):
            try:
                chunk = self.output.get_nowait()
            except Empty:
                break
            self.stream.feed(chunk)
            changed = True
        if changed:
            self.render()
        if self.closed.is_set() and self.output.empty():
            self.poll.stop()
            self.title.setText(t("Session ended · Restart to continue", "Сеанс завершён · Запустите снова"))

    def geometry_changed(self):
        fm = self.console.fontMetrics()
        cols = max(15, min(320, (self.console.viewport().width() - 14) // max(1, fm.horizontalAdvance("M"))))
        rows = max(3, min(110, (self.console.viewport().height() - 12) // max(1, fm.lineSpacing())))
        if self.process and not self.closed.is_set():
            try:
                self.process.setwinsize(rows, cols)
            except (OSError, RuntimeError):
                return
        self.screen.resize(lines=rows, columns=cols)
        self.render()

    def render(self):
        if self.console.textCursor().hasSelection():
            return
        prev = self.console.verticalScrollBar()
        pin = prev.value() >= prev.maximum() - 10
        offset = prev.value()
        cursor = QTextCursor(self.console.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.removeSelectedText()
        last = list(self.screen.history.top)[-500:]
        if last:
            cursor.insertText(
                "\n".join(
                    "".join(
                        line[k].data if k in line else " "
                        for k in range(min(self.screen.columns, max(line, default=-1) + 1))
                    ).rstrip()
                    for line in last
                )
                + "\n"
            )
        for y, row in enumerate(self.screen.display):
            line = self.screen.buffer[y]
            runs = []
            xlim = max(len(row.rstrip()), self.screen.cursor.x + 1 if y == self.screen.cursor.y else 0)
            for x in range(min(xlim, self.screen.columns)):
                cell = line[x]
                key = (
                    cell.fg,
                    cell.bold,
                    cell.reverse
                    or (x == self.screen.cursor.x and y == self.screen.cursor.y and self.console.hasFocus()),
                )
                if not runs or runs[-1][0] != key:
                    runs.append([key, ""])
                runs[-1][1] += cell.data
            for (fg, bold, reverse), value in runs:
                fmt = QTextCharFormat()
                color = ANSI.get(
                    fg.removeprefix("bright"),
                    "#" + fg if re.fullmatch("[0-9a-f]{6}", fg) else ANSI["default"],
                )
                fmt.setForeground(QColor("#131518" if reverse else color))
                if reverse:
                    fmt.setBackground(QColor(color))
                if bold:
                    fmt.setFontWeight(QFont.Bold)
                cursor.insertText(value, fmt)
            if y < self.screen.lines - 1:
                cursor.insertBlock()
        cursor.endEditBlock()
        prev.setValue(prev.maximum() if pin else offset)

    def write(self, value):
        if value and self.process and not self.closed.is_set():
            try:
                self.process.write(value)
            except (OSError, RuntimeError, EOFError):
                self.closed.set()

    def set_header(self, visible):
        self.header.setVisible(visible)

    def restart(self):
        if not self.can_close():
            return
        self.shutdown()
        try:
            self.begin()
        except (RuntimeError, OSError) as exc:
            warn(self, exc)

    def can_close(self):
        return self.closed.is_set() or ask(
            self,
            t("End this terminal?", "Завершить этот терминал?"),
            t("Running commands could be interrupted.", "Запущенные команды могут прерваться."),
        )

    def shutdown(self):
        self.fit.stop()
        self.poll.stop()
        self.closed.set()
        if self.process:
            try:
                self.process.close(force=True)
            except (OSError, EOFError, RuntimeError):
                pass
            self.process = None
