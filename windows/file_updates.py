"""Keep the selected preview current. Only PM's workspace reader opens file contents."""

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Qt
from PySide6.QtWidgets import QListWidgetItem
from shiboken6 import isValid

from proto_mind.native_file_tools import fuzzy_rank
from windows.design import BLUE, MINT, SOFT, button, icon, report
from windows.language import t


class FileUpdates(QObject):
    def __init__(self, page, bar):
        super().__init__(page)
        self.page = page
        self.watcher = QFileSystemWatcher(self)
        self.refresh = QTimer(self, singleShot=True, interval=275)
        self.refresh.timeout.connect(self.recheck)
        self.search = QTimer(self, singleShot=True, interval=220)
        self.search.timeout.connect(self.find)
        self.watcher.directoryChanged.connect(self.signal)
        self.watcher.fileChanged.connect(self.signal)
        self.compare = button(
            "compare", t("Compare changes", "Сравнить изменения"), self.compare_now, size=26, color=MINT
        )
        bar.addWidget(self.compare)
        self.entries = []
        self.partial = False
        self.serial = self.revision = 0
        self.reset()

    def reset(self):
        self.search.stop()
        self.serial += 1
        self.entries = []
        self.partial = False
        self.forget()

    def forget(self):
        self.revision += 1
        self.refresh.stop()
        self.compare.hide()
        self.change = None
        paths = self.watcher.directories() + self.watcher.files()
        if paths:
            self.watcher.removePaths(paths)

    def display(self, entries, partial=False, *, nested=False):
        page = self.page
        page.listing.clear()
        for row in entries:
            suffix = Path(row["name"]).suffix.lower()
            glyph = (
                "folder" if row["directory"] else "image" if suffix in {".jpg", ".png", ".jpeg"} else "file"
            )
            item = QListWidgetItem(icon(glyph, BLUE if row["directory"] else SOFT, 16), " " + row["name"])
            item.setData(Qt.UserRole, row)
            item.setToolTip(row["path"])
            if nested and "/" in row["path"]:
                item.setText(item.text() + "   ·   " + row["path"].rsplit("/", 1)[0])
            page.listing.addItem(item)
        count = len(entries)
        page.status.setText(
            t(f"{count} items", f"Показано {count}")
            + (t("  ·  Partial results", "  ·  Часть результатов") if partial else "")
        )

    def filter(self, q):
        self.serial += 1
        self.search.stop()
        q = q.strip()
        if not q:
            return self.display(self.entries, self.partial)
        rows = [(score, row) for row in self.entries if (score := fuzzy_rank(q, row["name"])) is not None]
        self.display([row for _, row in sorted(rows, key=lambda pair: pair[0])], self.partial)
        self.search.start()

    def find(self):
        page, serial = self.page, self.serial
        query = page.filter.text().strip()

        def done(data, error):
            if not isValid(self) or page.host.closing or serial != self.serial:
                return
            if error:
                page.status.setText(error["message"])
            elif data.get("query") == query and data.get("directory") == (page.dir or "."):
                self.display(data["entries"], data["partial"], nested=True)

        page.host.tasks.service(
            "workspace_search", dict(workspace_root=str(page.root), path=page.dir, query=query), done
        )

    def watch(self):
        page = self.page
        path = page.root / page.selection
        for name in (str(path.parent), str(path)):
            if name not in self.watcher.files() and name not in self.watcher.directories():
                self.watcher.addPath(name)
        self.refresh.start()

    def signal(self, _path):
        self.revision += 1
        self.refresh.start()

    def recheck(self):
        page, rev = self.page, self.revision
        data = page.preview_data
        if page.host.closing or not data or not page.selection or "preview" not in data:
            return
        try:
            chat = page.host.store.chat(page.key)
            page.host.store.verify_project(chat.project)
            if Path(chat.workspace) != page.root:
                return
        except (ValueError, OSError, KeyError):
            page.attach_button.setEnabled(False)
            return

        def done(result, error):
            if (
                not isValid(self)
                or page.host.closing
                or rev != self.revision
                or page.preview_data is not data
                or data["path"] != page.selection
            ):
                return
            if error:
                page.attach_button.setEnabled(False)
                page.status.setText(
                    t(
                        "Could not reload. Showing the previous preview.",
                        "Не удалось перечитать файл. Оставлен старый просмотр.",
                    )
                )
                return
            page.attach_button.setEnabled(True)
            if not result["changed"]:
                path = str(page.root / page.selection)
                if path not in self.watcher.files():
                    self.watcher.addPath(path)
                return
            current = result["file"]
            if current["path"] != page.selection:
                return
            target = page.stack.currentWidget()
            y = target.verticalScrollBar().value()
            page.preview_data = current
            if target is page.markdown:
                target.present(current["preview"])
            else:
                target.setPlainText(current["preview"])
            target.verticalScrollBar().setValue(y)
            self.change = result
            self.compare.show()
            attached = any(
                it["kind"] == "files"
                and it["spec"].get("path") == page.selection
                and it["spec"]["sha256"] != current["sha256"]
                for it in page.host.store.chat(page.key).attachments
            )
            page.status.setText(
                t(
                    "Updated · Reattach to replace the draft file",
                    "Файл обновлён · Вложите снова, чтобы заменить в черновике",
                )
                if attached
                else t("File updated · Compare", "Файл обновлён · Можно сравнить")
            )
            self.watch()

        page.host.tasks.service(
            "workspace_file_update",
            dict(
                workspace_root=str(page.root),
                path=page.selection,
                sha256=data["sha256"],
                preview=data["preview"],
                truncated=data.get("truncated", False),
            ),
            done,
        )

    def compare_now(self):
        if self.change:
            title = t("Preview changes", "Изменения в просмотре")
            if self.change["partial"]:
                title += t(" · partial", " · фрагмент")
            patch = self.change["patch"] or t(
                "File changed outside the visible text.", "Байты файла изменились, видимый текст совпадает."
            )
            report(self.page, title, patch, code=True)
