"""Preview a conversation transfer before appending text to the local history."""

import sqlite3
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSplitter,
)

from windows.design import SOFT, Background, Sheet, ask, box, button, text, warn
from windows.history import export_archive, merge, read_archive
from windows.language import t


def transfer(parent, host, writing):
    if writing and host.tasks.running:
        return warn(
            parent,
            t(
                "Wait for running tasks to finish before exporting.",
                "Перед экспортом дождитесь завершения активных задач.",
            ),
        )
    folder = QFileDialog.getExistingDirectory(
        parent,
        t("Save an export in…", "Сохранить экспорт в…")
        if writing
        else t("Choose an exported chat folder", "Выберите папку экспорта чатов"),
    )
    if not folder:
        return
    root = Path(folder)
    if writing:
        path = root / ("Proto-Mind Chats " + datetime.now().strftime("%Y-%m-%d %H-%M-%S"))
        if not ask(
            parent,
            t("Export the text of all chats and drafts?", "Экспортировать тексты всех чатов и черновиков?"),
            t(
                "The new folder is not encrypted. Message text may contain private information.",
                "В сообщениях могут быть личные данные. Папка экспорта не зашифрована.",
            )
            + "\n\n"
            + str(path),
            t("Export", "Экспортировать"),
        ):
            return
        profile = host.store.profile

        def complete(count, error):
            if error:
                return warn(parent, error)
            host.toast(t("Verified chats", "Проверено чатов") + f" · {count}\n{path}", parent)

        Background(parent, lambda: export_archive(profile, path), complete)
    else:

        def ready(records, error):
            if error:
                return warn(parent, error, t("Unable to verify this export", "Не удалось проверить экспорт"))
            if not records:
                return warn(parent, t("No chat text in this folder.", "В этой папке нет переписки."))
            new = [row for row in records if not host.store.get("history.imported." + row.digest)]
            if not new:
                return host.toast(
                    t("All these chats were already imported.", "Все эти чаты уже импортированы."), parent
                )
            Preview(parent, host, new).show()

        Background(parent, lambda: read_archive(root), ready)


class Preview(Sheet):
    def __init__(self, parent, host, records):
        super().__init__(parent, t("Import chat text", "Импорт переписки"), 820, 570)
        self.body.addWidget(
            text(
                t(
                    "Only import chats you trust. Their text can be used in future answers. Selected chats will be added with no project or computer access. Attachments and settings stay on the original device.",
                    "Добавляйте только знакомые чаты. Переписка может попасть в контекст будущих ответов. Новые чаты появятся без привязки к папке и доступа к компьютеру. Вложения и настройки останутся на исходном устройстве.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        row = box(row=True)
        left = QListWidget()
        right = QPlainTextEdit()
        right.setReadOnly(True)
        for record in records:
            item = QListWidgetItem(record.title or t("Untitled", "Без названия"))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            left.addItem(item)

        def select_all(enabled):
            left.blockSignals(True)
            for i in range(left.count()):
                left.item(i).setCheckState(Qt.Checked if enabled else Qt.Unchecked)
            left.blockSignals(False)
            update()

        for enabled, label in ((True, t("Select all", "Выбрать все")), (False, t("Clear", "Снять выбор"))):
            row.addWidget(
                button("", label, lambda enabled=enabled: select_all(enabled), label=label, style="neutral")
            )
        row.addStretch()
        self.body.addLayout(row)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([285, 445])
        self.body.addWidget(split, 1)

        def preview(i):
            if i < 0:
                return
            record = records[i]
            values = [record.draft[:1600]] if record.draft else []
            for role, content, _ in record.lines[:20]:
                label = {"user": t("You", "Вы"), "assistant": "Proto-Mind", "notice": t("Note", "Заметка")}[
                    role
                ]
                values.append(label + "\n" + content[:1600])
            right.setPlainText("\n\n".join(values))

        left.currentRowChanged.connect(preview)
        left.setCurrentRow(0)

        def selected():
            return [c for i, c in enumerate(records) if left.item(i).checkState() == Qt.Checked]

        def update():
            count = len(selected())
            self.acceptButton.setText(t("Import", "Импортировать") + f" · {count}")
            self.acceptButton.setEnabled(count > 0)

        def done():
            try:
                added = merge(host.store, selected())
            except (sqlite3.Error, ValueError, OSError) as exc:
                return warn(self, exc)
            host.refresh_nav()
            self.accept()
            host.toast(t("Added chats", "Добавлено чатов") + f" · {len(added)}", parent)

        self.buttons(t("Import", "Импортировать"), done)
        left.itemChanged.connect(update)
        update()
