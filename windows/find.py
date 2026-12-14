"""Find in a single pane. Jump straight to old messages without mounting a long thread."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QLineEdit, QTextEdit

from windows.design import SOFT, Background, box, button, text
from windows.language import t


def hits(path, key, term):
    query = term.casefold()
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        return [
            n
            for n, body in db.execute("SELECT seq,text FROM messages WHERE chat=? ORDER BY seq DESC", (key,))
            if query in body.casefold()
        ]
    finally:
        db.close()


class FindBar(QFrame):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setObjectName("chip")
        bar = box(self, row=True, margin=4, gap=2)
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Find in chat…", "Найти в чате…"))
        self.query.setMinimumWidth(55)
        self.count = text("", 12, SOFT)
        bar.addWidget(self.query, 1)
        bar.addWidget(self.count)
        bar.addWidget(button("up", t("Older", "Выше"), lambda: self.step(1), size=25, pixels=14))
        bar.addWidget(button("down", t("Newer", "Ниже"), lambda: self.step(-1), size=25, pixels=14))
        bar.addWidget(button("close", t("Close", "Закрыть"), self.exit, size=25, pixels=15))
        self.timer = QTimer(self, interval=165, singleShot=True)
        self.timer.timeout.connect(self.find)
        self.index = 0
        self.matches = []
        self.token = 0
        self.active = None
        self.query.textChanged.connect(self.edited)
        self.query.returnPressed.connect(lambda: self.step(1))
        self.shortcut = QShortcut(QKeySequence.Find, view, context=Qt.WidgetWithChildrenShortcut)
        self.shortcut.activated.connect(self.reveal)
        self.escape = QShortcut(QKeySequence(Qt.Key_Escape), self, context=Qt.WidgetWithChildrenShortcut)
        self.escape.activated.connect(self.exit)
        self.hide()

    def reveal(self):
        self.show()
        self.query.setFocus()
        self.query.selectAll()

    def edited(self):
        self.token += 1
        self.count.setToolTip("")
        self.matches = []
        self.index = 0
        self.count.setText("…")
        self.timer.start()

    def reset(self):
        self.hide()
        self.query.clear()
        self.timer.stop()
        self.token += 1
        self.matches = []
        self.active = None
        self.count.clear()

    def exit(self):
        active = self.active
        self.reset()
        if active is not None:
            self.view.auto_bottom = True
            self.view.refresh(self.view.key)
        self.view.input.setFocus()

    def find(self):
        token = self.token
        needle = self.query.text().strip()
        if not needle:
            self.count.clear()
            return self.jump(None)
        path = self.view.store.profile.root / "workspace.sqlite3"
        key = self.view.key

        def done(data, error):
            if token != self.token or self.isHidden() or key != self.view.key:
                return
            if error:
                self.count.setText("!")
                self.count.setToolTip(
                    t(
                        "Unable to read messages. Try again.",
                        "Не удалось прочитать сообщения. Повторите поиск.",
                    )
                )
                return
            self.matches = data or []
            self.index = 0
            self.step(0)

        Background(self, lambda: hits(path, key, needle), done)

    def step(self, delta):
        if not self.matches:
            if self.timer.isActive():
                return
            self.count.setText("0")
            return self.jump(None)
        self.index = (self.index + delta) % len(self.matches)
        self.count.setText(f"{self.index + 1}/{len(self.matches)}")
        self.jump(self.matches[self.index])

    def jump(self, seq):
        self.active = seq
        self.view.auto_bottom = seq is None
        self.view.last_rows = None
        self.view.refresh(self.view.key)

    def highlight(self, body):
        term = self.query.text().strip()
        cursor = body.document().find(term)
        marks = []
        while not cursor.isNull() and len(marks) < 200:
            sel = QTextEdit.ExtraSelection()
            sel.format.setBackground(QColor("#567976"))
            sel.format.setForeground(QColor("#ffffff"))
            sel.cursor = cursor
            marks.append(sel)
            cursor = body.document().find(term, cursor)
        body.setExtraSelections(marks)
        first = marks[0].cursor if marks else None

        def reveal():
            offset = body.cursorRect(first).center().y() if first else 0
            v = self.view.view
            y = body.mapTo(self.view.page, body.rect().topLeft()).y() + offset
            v.verticalScrollBar().setValue(max(0, y - v.viewport().height() // 4))

        QTimer.singleShot(12, body, reveal)
