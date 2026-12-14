"""Browse attachment references and reuse a verified original or a retained copy."""

import json
import sqlite3
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
)
from shiboken6 import isValid

from proto_mind.native_workspace import MAX_CONTEXT_FILE_CHARS
from windows import shelf
from windows.design import (
    MINT,
    SOFT,
    Background,
    Elide,
    Sheet,
    ask,
    box,
    button,
    icon,
    warn,
)
from windows.files import attach_result, preview
from windows.language import t
from windows.storage import atomic_write


class Shelf(Sheet):
    def __init__(self, host, key, parent, seq=None):
        super().__init__(parent, t("Attachments", "Вложения"), 650, 490)
        self.host, self.key, self.store, self.seq = host, key, host.store, seq
        self.chat = self.store.chat(key)
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Search by file, folder or chat…", "Найти по файлу, папке или чату…"))
        search = box(row=True, gap=10)
        search.addWidget(self.query, 1)
        self.local = QCheckBox(t("This project", "Этот проект"))
        self.local.setChecked(bool(self.chat.project) and seq is None)
        self.local.setVisible(bool(self.chat.project) and seq is None)
        search.addWidget(self.local)
        self.body.addLayout(search)
        self.list = QListWidget()
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSpacing(2)
        self.body.addWidget(self.list, 1)
        self.name = Elide(bold=True)
        self.body.addWidget(self.name)
        self.info = Elide(size=13, color=SOFT)
        self.body.addWidget(self.info)
        self.target = Elide(
            t("Add to  ·  ", "Добавить в  ·  ") + (self.chat.title or t("New chat", "Новый чат")),
            size=13,
            color=MINT,
        )
        self.body.addWidget(self.target)
        controls = box(row=True, gap=7)
        self.forget = button(
            "trash", t("Forget reference and local copy", "Убрать из библиотеки вместе с копией"), self.remove
        )
        self.keep = button("save", t("Keep a local copy", "Сохранить копию в ПМ"), self.pin)
        self.export = button("download", t("Save as…", "Сохранить как…"), self.save)
        for b in (self.forget, self.keep, self.export):
            controls.addWidget(b)
        controls.addStretch()
        self.add = button("paperclip", " ", self.attach, label=" ", color=MINT, style="neutral")
        controls.addWidget(self.add)
        self.body.addLayout(controls)
        self.query.textChanged.connect(self.refresh)
        self.local.toggled.connect(self.refresh)
        self.list.currentRowChanged.connect(self.details)
        self.list.itemDoubleClicked.connect(self.attach)
        self.refresh()

    def refresh(self, *args):
        pos = max(0, self.list.currentRow())
        self.list.clear()
        project = self.chat.project if self.local.isChecked() else None
        q = self.query.text().casefold().strip()
        self.rows = [
            r
            for r in shelf.entries(self.store, seq=self.seq, project=project)
            if q in " ".join([r["name"], r["title"], r["folder"] or ""]).casefold()
        ]
        for row in self.rows:
            mark = t("  ·  copy", "  ·  копия") if row["retained"] else ""
            entry = QListWidgetItem(
                icon("image" if row["kind"] == "images" else "file", MINT if mark else SOFT),
                row["name"] + mark + "\n" + row["time"][:10] + "    " + (row["folder"] or row["title"]),
            )
            entry.setSizeHint(QSize(0, 47))
            entry.setToolTip(row["path"])
            self.list.addItem(entry)
        self.list.setCurrentRow(min(pos, len(self.rows) - 1))
        self.details()

    def selected(self):
        pos = self.list.currentRow()
        return self.rows[pos] if pos >= 0 else None

    def details(self, *args):
        row = self.selected()
        for b in (self.add, self.keep, self.export, self.forget):
            b.setEnabled(row is not None)
        if not row:
            self.name.setText(t("No attachments here", "Вложений пока нет"))
            self.info.setText(
                t("Files attached to messages will appear here.", "Здесь появятся файлы из ваших сообщений.")
            )
            self.add.setText(t("  Attach", "  Прикрепить"))
            return
        kept = bool(row["retained"])
        insert = row["kind"] == "files" and (kept or row["project"] != self.chat.project)
        label = t("Insert text…", "Вставить текст…") if insert else t("Attach", "Прикрепить")
        self.add.setText("  " + label)
        self.add.setAccessibleName(label)
        self.add.setToolTip(label)
        self.keep.setIcon(icon("check" if kept else "save", MINT if kept else SOFT))
        save = (
            t("Remove local copy", "Удалить локальную копию")
            if kept
            else t("Keep a local copy", "Сохранить копию в ПМ")
        )
        self.keep.setToolTip(save)
        self.keep.setAccessibleName(save)
        self.name.setText(row["path"])
        pages = json.loads(row["pages"])
        note = t("Unconfirmed delivery", "Отправка не подтверждена") if row["pending"] else row["title"]
        if pages:
            note += t("  ·  Pages ", "  ·  Стр. ") + ", ".join(map(str, pages))
        self.info.setText(note + "  ·  SHA-256  " + row["digest"][:12])

    def remove(self):
        row = self.selected()
        if row and ask(
            self,
            t("Remove from library?", "Убрать из библиотеки?"),
            t(
                "This removes this reference and its copy. Your original file and messages stay in place.",
                "Запись и её копия будут удалены. Оригинал и текст переписки останутся.",
            ),
        ):
            shelf.remove(self.store, row, forget=True)
            self.host.chat_changed(row["chat"])
            self.refresh()

    def read(self, row, callback):
        def received(data, error):
            if self.host.closing:
                return
            if error:
                warn(
                    self,
                    t(
                        "The original is missing or changed. Select it again to review the new version.",
                        "Файл отсутствует или изменился. Выберите его заново для проверки.",
                    ),
                )
                return
            try:
                callback(data)
            except (OSError, ValueError, sqlite3.Error) as exc:
                warn(self, str(exc))

        if row["retained"]:
            try:
                data = shelf.copy_bytes(self.store, row)
            except ValueError as exc:
                warn(self, str(exc))
            else:
                received(data, None)
            return
        profile = self.store.profile
        Background(self, lambda: shelf.read_source(profile, row), received)

    def pin(self):
        row = self.selected()
        if not row:
            return
        if row["retained"]:
            if ask(
                self,
                t("Remove local copy?", "Удалить локальную копию?"),
                t(
                    "The file may no longer be available at its original path.",
                    "По старому пути файл уже может быть недоступен.",
                ),
            ):
                shelf.remove(self.store, row)
                self.refresh()
        elif ask(
            self,
            t("Keep this file locally?", "Сохранить файл локально?"),
            t(
                "The entire file is stored unencrypted in your PM profile, outside of chat exports.",
                "Полный файл хранится в профиле ПМ без шифрования. В экспорт чатов он не входит.",
            ),
        ):

            def keep(data):
                shelf.retain(self.store, row, data)
                self.refresh()

            self.read(row, keep)

    def save(self):
        row = self.selected()
        if not row:
            return

        def export(data):
            value, _ = QFileDialog.getSaveFileName(self, t("Save a copy", "Сохранить копию"), row["name"])
            if not value:
                return
            path = Path(value)
            if (
                path.resolve().is_relative_to(self.store.profile.root)
                or path.suffix.lower() != Path(row["name"]).suffix.lower()
            ):
                raise ValueError(
                    t(
                        "Choose a folder outside PM and keep the same file extension.",
                        "Выберите папку вне ПМ и сохраните расширение.",
                    )
                )
            atomic_write(path, data)

        self.read(row, export)

    def attach(self, *args):
        row = self.selected()
        if not row:
            return
        if row["kind"] == "files" and (row["retained"] or row["project"] != self.chat.project):

            def insert(data):
                value = data.decode("utf-8")
                if ask(
                    self,
                    t("Insert text into this draft?", "Вставить текст в этот черновик?"),
                    t("Only the first ", "В черновик попадут первые ")
                    + str(MAX_CONTEXT_FILE_CHARS)
                    + t(
                        " characters. Review before sending.\n\n", " символов. Проверьте перед отправкой.\n\n"
                    )
                    + value[:350],
                ):
                    self.host.insert(self.key, row["name"] + "\n" + value[:MAX_CONTEXT_FILE_CHARS])
                    self.accept()

            self.read(row, insert)
            return
        try:
            path = shelf.source(row)
            if row["retained"]:
                # Drafts outlive this dialog. Managed temporary files are cleaned on exit
                # unless still referenced by a draft.
                folder = self.store.profile.root / "clipboard"
                folder.mkdir(exist_ok=True)
                if (
                    folder.resolve() != folder
                    or folder.is_symlink()
                    or getattr(folder, "is_junction", lambda: False)()
                ):
                    raise ValueError("Invalid clipboard folder.")
                path = folder / (str(uuid4()) + path.suffix.lower())
                atomic_write(path, shelf.copy_bytes(self.store, row))

            def ready(data, error):
                if not isValid(self) or not self.isVisible():
                    return
                if error:
                    warn(
                        self,
                        t(
                            "Could not revalidate this attachment. Review the original before attaching it.",
                            "Не удалось проверить вложение. Откройте оригинал перед добавлением.",
                        ),
                    )
                    return
                try:
                    attach_result(self.host, self.key, path, data, self)
                except ValueError as exc:
                    warn(self, str(exc))
                else:
                    self.accept()

            preview(self.host, self.key, path, ready, json.loads(row["pages"]) or None, row["digest"])
        except (OSError, ValueError) as exc:
            warn(self, str(exc))
