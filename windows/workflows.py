"""Conversation results, history export, local links, task handoff and memory."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QListWidget,
    QPlainTextEdit,
    QSplitter,
)

from windows.design import (
    GOLD,
    MINT,
    RED,
    SOFT,
    TEXT,
    Sheet,
    box,
    button,
    panel,
    text,
    warn,
)
from windows.files import relative_path
from windows.knowledge import Library, ProjectMemory
from windows.language import provider_name, t
from windows.storage import atomic_write


def checked_file(chat, path):
    if not chat.workspace or not path or path.startswith(("//", "\\\\")):
        raise ValueError(t("This link is outside the project.", "Ссылка ведёт за пределы проекта."))
    path = re.sub(r":\d+(?::\d+)?$", "", path)
    local = Path(path)
    if ".." in local.parts or (not local.is_absolute() and (local.drive or local.root)):
        raise ValueError(t("Choose a file inside this project.", "Выберите файл внутри проекта."))
    rel = relative_path(chat, local)
    if ":" in rel or "\\" in rel or rel in (".", ""):
        raise ValueError(t("Invalid file link.", "Некорректная ссылка на файл."))
    return rel


def changed_files(receipt):
    """Per-operation counts; drop the total when any change lacks a complete diff."""
    files = {}
    items = receipt.get("early_file_changes", []) + receipt.get("items", [])
    for item in items:
        if not isinstance(item, dict) or item.get("status") != "completed":
            continue
        for change in item.get("file_changes", []):
            path = change.get("path")
            if not isinstance(path, str) or not path:
                continue
            counts = files.setdefault(path, [0, 0])
            if counts is not None and all(
                type(change.get(k)) is int and change[k] >= 0 for k in ("additions", "deletions")
            ):
                counts[0] += change["additions"]
                counts[1] += change["deletions"]
            else:
                files[path] = None
    return files


def conversation_markdown(chat, rows):
    parts = ["# " + (chat.title or "Proto-Mind")]
    for msg in rows:
        title = {
            "user": t("You", "Вы"),
            "assistant": "Proto-Mind",
            "notice": t("Notice", "Сообщение приложения"),
        }.get(msg["role"], "")
        if msg["pending"]:
            title += " · " + t("Delivery unconfirmed", "Доставка не подтверждена")
        parts.extend(["## " + title, msg["text"]])
    return "\n\n".join(parts) + "\n"


def history_entries(detail):
    def label(row):
        value = next(
            (
                row.get(k)
                for k in ("title", "summary", "name", "kind", "type")
                if isinstance(row.get(k), str) and row[k]
            ),
            "",
        )
        return "   ·   ".join(s for s in (value, str(row.get("status", ""))) if s)

    run = detail.get("agent_run") or {}
    work = detail.get("work_log") or {}
    result = []
    if run.get("status"):
        result.append(
            (
                t("Task", "Задача"),
                "\n".join(
                    str(x)
                    for x in (run["status"], run.get("notice"), run.get("warning"), run.get("reason"))
                    if x
                ),
            )
        )
    for row in work.get("entries", []) + run.get("early_file_changes", []) + run.get("items", []):
        if not isinstance(row, dict):
            continue
        title = label(row)
        parts = []
        for key in (
            "description",
            "text",
            "command",
            "path",
            "cwd",
            "detail",
            "output_preview",
            "diff_preview",
            "notice",
            "error",
        ):
            value = row.get(key)
            if isinstance(value, str) and value not in parts and value:
                parts.append(value)
        parts.extend(c["path"] for c in row.get("file_changes", []) if c.get("path"))
        result.append((title or "Proto-Mind", "\n\n".join(parts) or title))
    if detail.get("local_test"):
        result.append((t("Local test", "Локальный тест"), detail["local_test"]))
    for item in detail.get("notices", []):
        if isinstance(item, str):
            result.append((t("Notice", "Уведомление"), item))
    return result


class Activity(Sheet):
    def __init__(self, parent, detail, status):
        super().__init__(parent, t("Task activity", "Ход задачи"), 640, 540)
        states = {
            "complete": t("Response received", "Ответ получен"),
            "running": t("Working", "В работе"),
            "failed": t("Request failed", "Ошибка запроса"),
            "unknown": t("Check this task", "Проверьте эту задачу"),
            "stopped": t("Stopped", "Остановлено"),
        }
        self.body.addWidget(text(states.get(status, status), 14, MINT if status == "complete" else GOLD))
        split = QSplitter(Qt.Vertical)
        rows = QListWidget()
        detail_view = QPlainTextEdit()
        detail_view.setReadOnly(True)
        detail_view.setObjectName("mono")
        split.addWidget(rows)
        split.addWidget(detail_view)
        self.body.addWidget(split, 1)
        entries = history_entries(detail)
        for title, _ in entries:
            rows.addItem(" ".join(title.split())[:195])
        rows.currentRowChanged.connect(
            lambda i: detail_view.setPlainText(entries[i][1]) if 0 <= i < len(entries) else None
        )
        if entries:
            rows.setCurrentRow(len(entries) - 1)
        else:
            detail_view.setPlainText(
                t("No additional actions were recorded.", "Дополнительные действия не записаны.")
            )
        self.body.addWidget(
            text(
                t(
                    "Local previews may include private output. Stopping a task does not undo changes.",
                    "В локальном журнале могут быть личные данные. Остановка задачи не отменяет правки.",
                ),
                12,
                SOFT,
                wrap=True,
            )
        )


class Workflows:
    def library(self, key, parent):
        Library(parent, self, key).show()

    def memory(self, key, parent, initial=""):
        if self.store.chat(key).workspace:
            ProjectMemory(parent, self, key, initial).show()
        elif initial:
            # Keep the final write behind the local memory command's own preview.
            editor = Sheet(parent, t("Remember this answer", "Запомнить ответ"), 515, 330)
            editor.body.addWidget(
                text(
                    t(
                        "No project selected. Edit the note before adding it to your draft.",
                        "Проект не выбран. Отредактируйте заметку перед добавлением в черновик.",
                    ),
                    13,
                    SOFT,
                    wrap=True,
                )
            )
            content = QPlainTextEdit(initial)
            editor.body.addWidget(content, 1)

            def add():
                if self.store.chat(key).draft:
                    warn(editor, t("Save the current draft first.", "Сначала сохраните текущий черновик."))
                    return
                if content.toPlainText().strip():
                    self.insert(key, "/memory remember " + " ".join(content.toPlainText().split()))
                    editor.accept()

            editor.buttons(t("Prepare note", "Подготовить заметку"), add)
            editor.show()
        else:
            Library(parent, self, key, "memory").show()

    def show_linked_file(self, key, raw, parent):
        try:
            chat = self.store.chat(key)
            path = checked_file(chat, raw)
            self.store.verify_project(chat.project)
            self.open_tool("files", key=key, path=path)
        except (ValueError, OSError) as exc:
            self.toast(str(exc), parent)

    def follow_link(self, key, url, parent):
        if not url.isValid() or url.userInfo():
            return
        if url.scheme().lower() in ("http", "https") and url.host():
            self.open_tool("browser", key=key, url=url.toString(QUrl.FullyEncoded))
        elif not url.host() and (url.isRelative() or url.isLocalFile() or len(url.scheme()) == 1):
            if url.isLocalFile():
                path = url.toLocalFile()
            elif url.scheme():
                path = unquote(url.toString(QUrl.FullyEncoded)).split("#")[0]
            else:
                path = url.path(QUrl.FullyDecoded)
            if url.isRelative() and getattr(parent, "kind", "") == "files":
                path = (Path(parent.dir) / path).as_posix()
            self.show_linked_file(key, path, parent)
        else:
            self.toast(
                t("This type of link cannot be opened here.", "Этот тип ссылки здесь не открывается."), parent
            )

    def handoff(self, key, parent, value):
        origin = self.store.chat(key)
        dialog = Sheet(parent, t("Hand off a result", "Передать результат"), 535, 390)
        dialog.body.addWidget(
            text(
                t(
                    "Review the next message before sending. Access, attachments and history stay in the original chat.",
                    "Перед отправкой проверьте текст в черновике. Доступ, вложения и история останутся в исходном чате.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        targets = QComboBox()
        targets.addItem(
            t("New chat in this project", "Новый чат в этом проекте")
            if origin.project
            else t("New chat", "Новый чат"),
            "",
        )
        for chat in self.store.chats():
            if chat.id == key:
                continue
            targets.addItem(
                provider_name(chat.model.provider) + "   ·   " + (chat.title or chat.draft)[:66], chat.id
            )
        dialog.body.addWidget(targets)
        draft = QPlainTextEdit()
        draft.setPlainText(value)
        dialog.body.addWidget(draft, 1)

        def apply():
            msg = draft.toPlainText().strip()
            if not msg:
                return
            dest = targets.currentData() or self.store.create(origin.project)
            self.insert(dest, msg)
            dialog.accept()
            self.open_chat(dest)

        dialog.buttons(t("Add to draft", "В черновик"), apply)
        dialog.show()

    def save_text(self, parent, value, name="response.md"):
        filename, _ = QFileDialog.getSaveFileName(
            parent, t("Save as Markdown", "Сохранить в Markdown"), name, "Markdown (*.md);;Text (*.txt)"
        )
        if not filename:
            return
        try:
            path = Path(filename)
            data = value.encode("utf-8")
            atomic_write(path, data)
            if path.read_bytes() != data:
                raise OSError(
                    t(
                        "The saved file changed. Check it before retrying.",
                        "Сохранённый файл изменился. Проверьте его перед повтором.",
                    )
                )
            self.toast(t("Saved and verified · ", "Сохранено и проверено · ") + path.name, parent)
        except (OSError, ValueError) as exc:
            warn(parent, exc)

    def export_chat(self, key, parent):
        chat = self.store.chat(key)
        self.save_text(parent, conversation_markdown(chat, self.store.messages(key)), "Proto-Mind.md")

    def receipt(self, key, parent, detail, status):
        Activity(parent, detail, status).show()

    def change_card(self, key, layout, receipt, parent):
        changes = changed_files(receipt)
        if not changes:
            return
        card, l = panel("card", margin=(12, 10, 12, 10), gap=3)
        heading = box(row=True, gap=6)
        heading.addWidget(
            text(t("Edited files", "Изменённые файлы") + "   ·   " + str(len(changes)), 14, TEXT, True), 1
        )
        if (
            receipt.get("file_changes_complete", True)
            and all(changes.values())
            and not any(
                r.get("file_changes_truncated")
                for r in receipt.get("items", []) + receipt.get("early_file_changes", [])
            )
        ):
            counts = list(changes.values())
            heading.addWidget(text("+" + str(sum(r[0] for r in counts)), 13, MINT))
            heading.addWidget(text("−" + str(sum(r[1] for r in counts)), 13, RED))
        l.addLayout(heading)
        more = []
        from windows.comparison import compare, fragments

        for i, (path, counts) in enumerate(changes.items()):
            item, row = panel(row=True, gap=6)
            b = button(
                "file",
                path,
                lambda path=path: self.show_linked_file(key, path, parent),
                label="  " + Path(path).name[:44],
                style="compact",
                size=26,
                pixels=14,
            )
            b.setMinimumWidth(10)
            row.addWidget(b)
            row.addStretch()
            parts = fragments(receipt, path)
            if parts:
                row.addWidget(
                    button(
                        "compare",
                        t("Compare recorded changes", "Сравнить изменения"),
                        lambda path=path, parts=parts: compare(parent, path, parts),
                        size=26,
                        pixels=15,
                    )
                )
            if counts:
                row.addWidget(text("+" + str(counts[0]), 13, MINT))
                row.addWidget(text("−" + str(counts[1]), 13, RED))
            l.addWidget(item)
            if i >= 3:
                item.hide()
                more.append(item)
        if more:
            caption = t("Show all files", "Все файлы")

            def toggle():
                open_ = more[0].isHidden()
                for w in more:
                    w.setVisible(open_)
                reveal.setText(t("Collapse", "Свернуть") if open_ else caption)

            reveal = button("", "", toggle, label=caption, style="compact", size=26)
            l.addWidget(reveal)
        card.setToolTip(
            t(
                "Line counts include successive edits to the same file.",
                "Счётчики учитывают повторные правки одного файла.",
            )
        )
        layout.addWidget(card)
