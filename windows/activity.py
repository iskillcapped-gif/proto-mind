"""Local overview of work that continues in the background."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from shiboken6 import isValid

from windows.design import (
    GOLD,
    ICON,
    MINT,
    SOFT,
    Elide,
    Sheet,
    action,
    box,
    button,
    clear,
    panel,
    scroll,
    text,
)
from windows.language import label, t
from windows.renewal import when
from windows.storage import question_open


def overview(host):
    tasks = host.tasks
    pending = tasks.renewals.pending
    questions = {}
    for entry in host.store.db.execute("SELECT key,value FROM prefs WHERE key LIKE 'questions.%'"):
        question = next((q for q in json.loads(entry["value"]) if question_open(q)), None)
        if question:
            questions[entry["key"].split(".", 1)[1]] = question
    rows = []
    for chat in host.store.chats():
        k = chat.id
        run = tasks.running.get(k)
        if run and run.unsaved:
            state = t("Save result", "Сохранить результат")
            kind = 0
        elif k in questions:
            state = t("Question", "Вопрос")
            kind = 1
        elif run:
            state = t("Stopping", "Остановка") if run.stopping else t("Working", "В работе")
            kind = 2
        elif k in pending:
            state = t("Resume", "Продолжение") + " · " + when(pending[k].after)
            kind = 3
        elif chat.unread:
            state = t("New reply", "Новый ответ")
            kind = 4
        else:
            continue
        rows.append(
            (kind, k, chat.title, chat.workspace, label(chat.model), state, run.turn if run else None)
        )
    return sorted(rows, key=lambda r: r[0])


class TaskCenter(Sheet):
    def __init__(self, parent, host):
        super().__init__(parent, t("Tasks and replies", "Задачи и ответы"), 536, 458)
        self.host = host
        self.automation_link = button("schedule", t("Automations", "Автоматизации"),
                                      self.schedules, label=" ", style="tag", size=36, color=MINT)
        self.body.addWidget(self.automation_link)
        self.content, self.rows = panel(gap=7)
        self.viewport = scroll(self.content)
        self.body.addWidget(self.viewport, 1)
        self.empty = text(
            t("No active tasks or unread replies.", "Нет активных задач и непрочитанных ответов."), 14, SOFT
        )
        self.empty.setAlignment(Qt.AlignCenter)
        self.body.addWidget(self.empty, 1)
        self.signature = None
        self.refresh()
        self.timer = QTimer(self, interval=1200)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def schedules(self):
        self.accept()
        self.host.open_automations()

    def refresh(self):
        if self.host.closing:
            return self.close()
        schedules = getattr(self.host, "automations", None)
        self.automation_link.setVisible(bool(schedules and schedules.records))
        if schedules:
            self.automation_link.setText("  " + t("Automations", "Автоматизации") +
                                         (f"   ·   {schedules.unread}" if schedules.unread else ""))
        rows = overview(self.host)
        if rows == self.signature:
            return
        self.signature = rows
        clear(self.rows)
        self.empty.setVisible(not rows)
        self.viewport.setVisible(bool(rows))
        for kind, key, title, workspace, model, state, turn in rows:
            row, l = panel("card", row=True, gap=8, margin=11)
            names = box(gap=4)
            names.addWidget(Elide(title or t("New chat", "Новый чат"), bold=True))
            names.addWidget(
                Elide("  ·  ".join(filter(None, [Path(workspace).name, model])), size=12, color=SOFT)
            )
            l.addLayout(names, 1)
            if kind == 2:
                l.addWidget(
                    button(
                        "stop",
                        t("Stop task", "Остановить задачу"),
                        lambda k=key, r=turn: self.stop(k, r),
                        size=26,
                        color=GOLD,
                    )
                )
            elif kind == 3:
                l.addWidget(
                    button(
                        "close",
                        t("Cancel continuation", "Отменить продолжение"),
                        lambda k=key: self.cancel(k),
                        size=26,
                    )
                )
            l.addWidget(
                button(
                    "next",
                    state,
                    lambda k=key, q=kind == 1: self.open_task(k, q),
                    label=" " + state,
                    color=GOLD if kind < 2 else MINT,
                    style="tag" if kind in (0, 1, 4) else "compact",
                    size=29,
                    pixels=13,
                )
            )
            self.rows.addWidget(row)
        self.rows.addStretch()

    def open_task(self, key, question):
        self.accept()
        host = self.host
        index = next((p.index for p in host.panes if p.shown and p.chat.key == key and p.is_chat()), None)
        host.open_chat(key, index)
        if question:
            QTimer.singleShot(0, host, lambda: host.review_attention(key, host.find_parent(key)))

    def cancel(self, key):
        self.host.tasks.renewals.cancel(key)
        self.refresh()

    def stop(self, key, turn):
        run = self.host.tasks.running.get(key)
        if run and run.turn == turn:
            self.host.tasks.stop(key)
        self.refresh()


class BackgroundWork:
    def show_tasks(self):
        if getattr(self, "center", None) and isValid(self.center) and self.center.isVisible():
            self.center.raise_()
            self.center.activateWindow()
            return self.center
        if self.modal_active():
            return
        self.cube.hold()
        if self.isMinimized():
            self.showNormal()
        self.center = TaskCenter(self.active_pane(), self)
        self.center.show()
        return self.center

    def install_tray(self):
        self.tray = None
        if self.testing or sys.platform != "win32" or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(QIcon(ICON), self)
        self.tray.setToolTip("Proto-Mind")
        self.trayMenu = QMenu(self)
        action(self.trayMenu, "chats", t("Open workspace", "Открыть рабочее пространство"), self.reveal)
        action(self.trayMenu, "tasks", t("Tasks and replies", "Задачи и ответы"), self.show_tasks)
        action(self.trayMenu, "schedule", t("Automations", "Автоматизации"), self.open_automations)
        action(self.trayMenu, "cube", t("Switch cube mode", "Переключить куб"), self.toggle_cube)
        self.trayMenu.addSeparator()
        action(self.trayMenu, "close", t("Quit Proto-Mind", "Выйти из Proto-Mind"), self.quit_desktop)
        self.tray.setContextMenu(self.trayMenu)
        self.tray.activated.connect(lambda why: self.reveal() if why == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self.open_notification)
        self.tray.show()

    def reveal(self):
        if self.cube.enabled_mode:
            self.cube.hold()
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def open_automations(self):
        self.reveal()
        self.automations.show(self)

    def open_notification(self):
        if self.tray_automation:
            self.reveal()
            self.automations.show(self, self.tray_automation)
        else:
            self.show_tasks()

    def notify(self, key, status):
        # No title, draft, project path or message text on the Windows lock screen.
        if (
            not (self.tray and self.store.get("notifications", True))
            or self.chat_visible(key)
            or self.closing
        ):
            return
        message = t("A task needs attention.", "Задача требует внимания.")
        if status == "complete":
            message = t("A reply is ready.", "Ответ готов.")
        if status == "question":
            message = t("An assistant has a question.", "У помощника есть вопрос.")
        self.tray_automation = ""
        self.tray.showMessage("Proto-Mind", message, QSystemTrayIcon.Information, 6000)
