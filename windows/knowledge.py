"""Review-first project memory and inspection of the shared learning stores."""

from __future__ import annotations

import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
)
from shiboken6 import isValid

from proto_mind.command_registry import COMMAND_REGISTRY
from windows.design import (
    MINT,
    SOFT,
    Sheet,
    ask,
    box,
    button,
    icon,
    text,
    warn,
)
from windows.language import t


def kinds():
    return {
        "preference": t("Preference", "Предпочтение"),
        "decision": t("Decision", "Решение"),
        "project_fact": t("Project fact", "Факт о проекте"),
        "lesson": t("Lesson", "Урок"),
        "constraint": t("Constraint", "Ограничение"),
    }


class ProjectMemory(Sheet):
    def __init__(self, parent, host, key, initial=""):
        super().__init__(parent, t("Project memory", "Память проекта"), 650, 655)
        self.host = host
        self.key = key
        self.ticket = 0
        self.offset = 0
        self.root = host.store.chat(key).workspace
        self.body.addWidget(text(self.root, 13, SOFT, wrap=True))
        self.body.addWidget(
            text(
                t(
                    "Review and update notes for this folder. Earlier versions stay in history.",
                    "Заметки этой папки. Прошлые версии сохраняются в истории.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        header = box(row=True, gap=8)
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Search notes", "Поиск заметок"))
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(500)
        self.debounce = QTimer(self, singleShot=True, interval=300)
        self.debounce.timeout.connect(lambda: self.load())
        self.query.textChanged.connect(lambda _: self.debounce.start())
        header.addWidget(self.query, 1)
        self.history = QCheckBox(t("History", "История"))
        self.history.toggled.connect(lambda *_: self.load())
        header.addWidget(self.history)
        self.prev = button("prev", t("Previous", "Назад"), lambda: self.load(max(0, self.offset - 40)))
        self.next = button("next", t("Next", "Вперёд"), lambda: self.load(self.offset + 40))
        header.addWidget(self.prev)
        header.addWidget(self.next)
        self.body.addLayout(header)
        self.rows = QListWidget()
        self.rows.currentRowChanged.connect(self.selected)
        self.body.addWidget(self.rows, 1)
        self.info = text("", 13, SOFT, wrap=True)
        self.body.addWidget(self.info)
        controls = box(row=True, gap=6)
        for attr, name, title, fn in [
            ("new", "plus", t("New note", "Добавить"), lambda: self.edit(None)),
            ("modify", "new", t("Edit", "Изменить"), lambda: self.edit(self.current())),
            ("archive", "archive", t("Archive", "В архив"), self.toggle),
            ("attach", "paperclip", t("Attach", "Вложить"), self.attach_note),
        ]:
            b = button(name, title, fn, label="  " + title, style="neutral")
            controls.addWidget(b)
            setattr(self, attr, b)
        controls.addStretch()
        self.body.addLayout(controls)
        self.read = QPlainTextEdit()
        self.read.setReadOnly(True)
        self.body.addWidget(self.read, 1)
        self.load()
        if initial:
            QTimer.singleShot(0, self, lambda: self.edit(None, initial))

    def call(self, name, fields, cb):
        def done(data, error):
            if not isValid(self):
                return
            if error:
                self.setEnabled(True)
                self.info.setText(error.get("message", ""))
                return
            cb(data)

        self.host.tasks.service(
            "project_memory_" + name, dict(conversation_id=self.key, workspace_root=self.root, **fields), done
        )

    def load(self, offset=0):
        self.ticket += 1
        ticket = self.ticket
        q = self.query.text().strip()
        self.offset = 0 if q else offset
        self.rows.clear()
        self.selected()
        self.info.setText(t("Reading notes…", "Загружаю заметки…"))

        def rendered(data):
            if ticket != self.ticket:
                return
            self.prev.setEnabled(self.offset > 0)
            self.next.setEnabled(not q and self.offset + data["page_size"] < data["matching_count"])
            for row in data["items"]:
                mark = kinds().get(row["kind"], row["kind"])
                label = mark + "   ·   " + " ".join(row["content"].split())[:100]
                it = QListWidgetItem(
                    icon(
                        "memory" if row["status"] == "active" else "archive",
                        MINT if row["status"] == "active" else SOFT,
                    ),
                    label,
                )
                it.setData(Qt.UserRole, row)
                self.rows.addItem(it)
            self.info.setText(
                " · ".join(data["issues"])
                if data.get("issues")
                else t(f"{data['active_count']} active notes", f"Активных заметок — {data['active_count']}")
            )
            if self.rows.count():
                self.rows.setCurrentRow(0)

        params = {"query": q} if q else {"offset": self.offset}
        self.call(
            "recall" if q else "list", {**params, "include_history": self.history.isChecked()}, rendered
        )

    def current(self):
        item = self.rows.currentItem()
        return item.data(Qt.UserRole) if item else None

    def selected(self, *_):
        row = self.current()
        active = row and row["status"] == "active"
        self.modify.setEnabled(bool(active))
        self.attach.setEnabled(bool(active) and self.key not in self.host.tasks.running)
        self.archive.setEnabled(bool(row and row["status"] in ("active", "archived")))
        self.archive.setText(
            t("Restore", "Вернуть") if row and row["status"] == "archived" else t("Archive", "В архив")
        )
        self.read.setPlainText(row["content"] + "\n\n" + row["basis"] + "\n" + row["saved_at"] if row else "")

    def save(self, fields, change):
        self.setEnabled(False)
        prefix = "state_" if change else ""

        def preview(data):
            if not self.isVisible():
                self.setEnabled(True)
                return
            args = {k: data[k] for k in ("preview_fingerprint", "confirmation_token")}
            args["acknowledge_memory_change" if change else "acknowledge_operator_note"] = True

            def saved(_):
                self.setEnabled(True)
                self.load()

            self.call(prefix + "save", {**fields, **args}, saved)

        self.call(prefix + "preview", fields, preview)

    def edit(self, row, initial=""):
        d = Sheet(self, t("Project note", "Заметка проекта"), 510, 430)
        kind = QComboBox()
        for k, title in kinds().items():
            kind.addItem(title, k)
        kind.setCurrentIndex(0 if not row else kind.findData(row["kind"]))
        d.body.addWidget(kind)
        content = QPlainTextEdit()
        content.setPlainText(row["content"] if row else initial)
        d.body.addWidget(content, 1)
        basis = d.field(
            t("Source or reason", "Основание"), row["basis"] if row else t("Entered by me", "Введено мной")
        )
        d.body.addWidget(
            text(
                t(
                    "Your note will be saved to this project. It may be used as context if recall is enabled.",
                    "Заметка сохранится в этом проекте. При включённом поиске она может попасть в контекст.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )

        def accept():
            value = content.toPlainText().strip()
            if not 1 <= len(value) <= 4000 or not 1 <= len(basis.text().strip()) <= 1000:
                warn(
                    d,
                    t(
                        "Use 1–4,000 characters and include a short source.",
                        "Введите от 1 до 4000 символов и укажите основание.",
                    ),
                )
                return
            fields = dict(
                kind=kind.currentData(),
                content=value,
                basis=basis.text().strip(),
                supersedes_id=row["id"] if row else "",
            )
            d.accept()
            self.save({"note": fields}, False)

        d.buttons(t("Save note", "Сохранить"), accept)
        d.show()

    def toggle(self):
        item = self.current()
        if not item:
            return
        action = "archive" if item["status"] == "active" else "restore"
        if ask(
            self,
            t("Update this note?", "Изменить статус заметки?"),
            item["content"][:400],
            self.archive.text(),
        ):
            self.save(dict(record_id=item["id"], record_hash=item["record_hash"], action=action), True)

    def attach_note(self):
        item = self.current()
        if not item:
            return
        chat = self.host.store.chat(self.key)
        if chat.workspace != self.root or self.key in self.host.tasks.running:
            return
        notes = [row for row in chat.attachments if row["kind"] == "project_memory"]
        if len(notes) >= 5:
            warn(self, t("Select up to five project notes.", "Выберите до пяти заметок."))
            return
        if not any(row["spec"]["id"] == item["id"] for row in notes):
            info = {
                "name": item["content"][:42],
                "kind": "project_memory",
                "spec": {"id": item["id"], "record_hash": item["record_hash"]},
            }
            self.host.store.update(self.key, attachments=[*chat.attachments, info])
            self.host.chat_changed(self.key)
        self.accept()


class Library(Sheet):
    def __init__(self, parent, host, key, section="skills"):
        super().__init__(parent, t("Library", "Библиотека"), 655, 640)
        self.host, self.key = host, key
        self.ticket = 0
        self.combo = QComboBox()
        for k, title in [
            ("skills", t("Your skills", "Ваши навыки")),
            ("starter", t("Built-in skills", "Встроенные навыки")),
            ("goals", t("Goals", "Цели")),
            ("memory", t("Shared memory", "Общая память")),
            ("commands", t("Local commands", "Локальные команды")),
        ]:
            self.combo.addItem(title, k)
        self.combo.setCurrentIndex(max(0, self.combo.findData(section)))
        self.body.addWidget(self.combo)
        bar = box(row=True, gap=5)
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText(t("Search library…", "Поиск в библиотеке…"))
        self.query.setMaxLength(200)
        bar.addWidget(self.query, 1)
        self.history = QCheckBox(t("History", "История"))
        bar.addWidget(self.history)
        self.prev = button("prev", t("Previous", "Назад"), lambda: self.load(max(0, self.offset - 100)))
        self.next = button("next", t("Next", "Вперёд"), lambda: self.load(self.offset + 100))
        bar.addWidget(self.prev)
        bar.addWidget(self.next)
        self.body.addLayout(bar)
        self.list = QListWidget()
        self.body.addWidget(self.list, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.body.addWidget(self.detail, 1)
        self.draft = button(
            "new",
            t("Insert into draft", "В черновик"),
            self.insert,
            label=t("  Insert into draft", "  Вставить в черновик"),
            style="neutral",
        )
        self.body.addWidget(self.draft)
        self.debounce = QTimer(self, interval=230, singleShot=True)
        self.debounce.timeout.connect(lambda: self.load())
        self.combo.currentIndexChanged.connect(lambda _: self.load())
        self.history.toggled.connect(lambda _: self.load())
        self.query.textChanged.connect(lambda _: self.debounce.start())
        self.list.currentRowChanged.connect(self.choose)
        self.load()

    def load(self, offset=0):
        self.ticket += 1
        self.offset = offset
        seq = self.ticket
        self.list.clear()
        self.detail.setPlainText(t("Reading library…", "Читаю библиотеку…"))
        query = self.query.text().strip()
        section = self.combo.currentData()
        self.history.setVisible(section not in ("commands", "starter"))
        self.draft.setEnabled(False)

        def ready(data, error):
            if not isValid(self) or seq != self.ticket:
                return
            if error:
                self.detail.setPlainText(error["message"])
                return
            if section == "starter":
                items = [
                    {
                        "title": r["contract"]["name"],
                        "preview": json.dumps(r["contract"], ensure_ascii=False, indent=2),
                    }
                    for r in data["pack"]["skills"]
                    if query.casefold() in str(r["contract"]).casefold()
                ]
                count = len(items)
            else:
                items = data["items"]
                count = data["matching_records"]
            self.prev.setEnabled(offset > 0)
            self.next.setEnabled(offset + len(items) < count)
            for row in items:
                it = QListWidgetItem(row["title"])
                it.setData(Qt.UserRole, row)
                self.list.addItem(it)
            if items:
                self.list.setCurrentRow(0)
            else:
                self.detail.setPlainText(t("No records here yet.", "Здесь пока нет записей."))

        if section == "commands":
            rows = [
                dict(
                    title=r.prefix,
                    preview=r.prefix
                    + "\n\n"
                    + r.description
                    + "\n\n"
                    + (
                        t("Read only", "Только чтение")
                        if r.read_only
                        else t("Changes", "Изменяет") + " · " + str(r.mutates)
                    ),
                )
                for r in COMMAND_REGISTRY
                if query.casefold() in (r.prefix + " " + r.description).casefold()
            ]
            ready(dict(items=rows[offset : offset + 100], matching_records=len(rows)), None)
        elif section == "starter":
            self.host.tasks.service("starter_skills", {}, ready)
        else:
            self.host.tasks.service(
                "library_list",
                dict(
                    collection=section,
                    query=query,
                    offset=offset,
                    filter="all" if self.history.isChecked() else "current",
                ),
                ready,
            )

    def choose(self, i):
        self.draft.setEnabled(False)
        if i < 0:
            return
        record = self.list.item(i).data(Qt.UserRole)
        text_ = record["preview"]
        self.detail.setPlainText(text_)
        section = self.combo.currentData()
        if "id" not in record:
            self.draft.setEnabled(True)
            return

        def received(data, error):
            if (
                not isValid(self)
                or self.combo.currentData() != section
                or not self.list.currentItem()
                or self.list.currentItem().data(Qt.UserRole) != record
            ):
                return
            if error:
                self.detail.setPlainText(error["message"])
                return
            details = [str(it["key"]) + "   " + str(it["value"]) for it in data.get("fields", [])]
            self.detail.setPlainText("\n\n".join(details) or text_)
            self.draft.setEnabled(True)

        self.host.tasks.service(
            "library_inspect",
            dict(collection=section, record_key=record["id"], expected_sha256=record["store_sha256"]),
            received,
        )

    def insert(self):
        if not self.list.currentItem():
            return
        value = self.detail.toPlainText()
        if self.combo.currentData() == "commands":
            value = self.list.currentItem().data(Qt.UserRole)["title"] + " "
            if self.host.store.chat(self.key).draft.strip():
                warn(self, t("Open a blank draft for commands.", "Для команды нужен пустой черновик."))
                return
        self.host.insert(self.key, value)
        self.accept()
