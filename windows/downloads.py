"""User-confirmed downloads shared between the browser and messenger panels."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QStandardPaths, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest
from PySide6.QtWidgets import QComboBox, QFileDialog, QProgressBar
from shiboken6 import isValid

from windows.design import MINT, SOFT, Elide, Sheet, ask, box, button, clear, panel, scroll, text, warn
from windows.language import t

LIMIT = 100
TEXT = {".md", ".txt", ".csv", ".log", ".json"}
MEDIA = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".mp3", ".m4a", ".wav", ".aac",
         ".flac", ".ogg", ".opus", ".m4v", ".wmv", ".wma"}
VIEWABLE = {".md", ".txt", ".log", ".csv", ".json", ".pdf", ".webp", ".jpg", ".jpeg", ".png",
            ".gif", ".heic", ".wav", ".mp3", ".m4a", ".mp4", ".mov", ".webm"}


def suggested(name):
    leaf = re.split(r"[/\\]", name)[-1]
    leaf = re.sub(r'[:<>|"?*\x00-\x1f\u202a-\u202e\u2066-\u2069]', "_", leaf).strip(" .")
    if not leaf or leaf.split(".")[0].upper() in {"CON", "AUX", "PRN", "NUL", *(f"{x}{i}" for x in ("COM","LPT") for i in range(1,10))}:
        leaf = "download" + Path(leaf).suffix
    return leaf


def file_size(n):
    if n < 1024:
        return t(f"{n} B", f"{n} Б")
    if n < 1024**2:
        return t(f"{n / 1024:.0f} KB", f"{n / 1024:.0f} КБ")
    if n < 1024**3:
        return t(f"{n / 1024**2:.1f} MB", f"{n / 1024**2:.1f} МБ")
    return t(f"{n / 1024**3:.1f} GB", f"{n / 1024**3:.1f} ГБ")


def web_source(url, page):
    if url.scheme() == "blob":
        nested = QUrl(url.toString()[5:])
        if not page or not web_source(nested, None):
            return False
        source = page.url()
        default = 443 if nested.scheme() == "https" else 80
        return (source.scheme() == nested.scheme() and source.host() == nested.host()
                and source.port(default) == nested.port(default))
    return url.scheme() in ("https", "http") and url.isValid() and bool(url.host()) and not url.userInfo()


def text_draft(path, draft):
    """An explicit, visible paste grants no project or Downloads directory access."""
    if path.suffix.lower() in TEXT:
        with path.open("rb") as stream:
            raw = stream.read(80_001)
        try:
            body = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            body = ""
        value = (draft + "\n\n" if draft else "") + f"«{path.name}»\n" + body
        if body.strip() and "\0" not in body and len(value) <= 20_000:
            return value
    raise ValueError(t(
        "Choose a short UTF-8 text, image, PDF or recording. Save larger documents in the project folder.",
        "Выберите короткий текст UTF-8, изображение, PDF или запись. Большие документы сохраняйте в папку проекта.",
    ))


class Downloads(QObject):
    changed = Signal()
    progress = Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.running = {}
        self.rows = host.store.get("downloads", [])[:LIMIT]
        for row in self.rows:
            if row["status"] == "active":
                row["status"] = "interrupted"
        self.timer = QTimer(self, singleShot=True, interval=140)
        self.timer.timeout.connect(self.progress.emit)

    def save(self):
        active = [row for row in self.rows if row["id"] in self.running]
        # A private download must not silently evict a saved ordinary one.
        # Apply independent caps while retaining the original display order.
        done = []
        remaining = {False: LIMIT, True: LIMIT}
        for row in self.rows:
            private = bool(row.get("private"))
            if row["id"] not in self.running and remaining[private]:
                done.append(row)
                remaining[private] -= 1
        self.rows = active + done
        self.changed.emit()
        try:
            self.host.store.set("downloads", [row for row in self.rows if not row.get("private")][:LIMIT])
        except Exception:
            self.host.toast(t("Could not save download history.", "Не удалось сохранить список загрузок."))

    def clear(self):
        self.rows = [row for row in self.rows if row["id"] in self.running]
        self.save()

    def receive(self, item, private=False):
        page = item.page()
        if self.host.closing or len(self.running) >= 10 or not web_source(item.url(), page):
            item.cancel()
            return
        owner = page.parent() if page and hasattr(page.parent(), "window") else self.host
        folder = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or str(Path.home() / "Downloads")
        name = suggested(item.suggestedFileName())
        target, _ = QFileDialog.getSaveFileName(
            owner, t("Save download", "Сохранить загрузку"), str(Path(folder) / name)
        )
        if not isValid(item):
            return
        if not target or self.host.closing:
            item.cancel()
            return
        dest = Path(target)
        if (not dest.is_absolute() or os.path.lexists(dest) or
                dest.resolve().is_relative_to(self.host.store.profile.root.resolve()) or
                any(Path(r["path"]) == dest and r["id"] in self.running for r in self.rows)):
            item.cancel()
            self.host.toast(t("Choose a new filename outside PM storage.", "Выберите новое имя файла вне папки данных ПМ."))
            return
        item.setDownloadDirectory(str(dest.parent))
        item.setDownloadFileName(dest.name)
        key = str(uuid4())
        row = dict(id=key, path=str(dest), time=time.time(), status="active", size=0, private=private)
        self.rows.insert(0, row)
        self.running[key] = item

        def update():
            if not self.timer.isActive():
                self.timer.start()

        def complete():
            if key not in self.running:
                return
            state = QWebEngineDownloadRequest.DownloadState
            value = item.state() if isValid(item) else None
            if value == state.DownloadCompleted:
                path = Path(item.downloadDirectory()) / item.downloadFileName()
                row.update(status="done", path=str(path), size=item.receivedBytes())
            elif value == state.DownloadCancelled:
                row.update(status="cancelled")
            else:
                row.update(status="interrupted")
            self.running.pop(key, None)
            self.save()
            if not self.host.closing and value != state.DownloadCancelled:
                self.host.toast(t("Download finished", "Загрузка завершена") if row["status"] == "done"
                                else t("Download interrupted", "Загрузка прервана"))
            if isValid(item):
                item.deleteLater()

        item.receivedBytesChanged.connect(update)
        item.totalBytesChanged.connect(update)
        item.isFinishedChanged.connect(complete)
        item.destroyed.connect(lambda *_: complete() if isValid(self) and key in self.running else None)
        self.save()
        item.accept()

    def cancel(self, key):
        item = self.running.get(key)
        if item is not None and isValid(item):
            item.cancel()

    def show(self, owner, chat_key):
        DownloadSheet(self, owner, chat_key).show()


class DownloadSheet(Sheet):
    def __init__(self, book, owner, chat_key):
        super().__init__(owner, t("Downloads", "Загрузки"), 626, 462)
        self.book = book
        bar = box(row=True)
        self.body.addLayout(bar)
        bar.addWidget(text(t("Up to 100 regular downloads are saved in history. Clearing the list keeps your files.",
                             "В истории сохраняется до 100 обычных загрузок. Очистка списка оставит файлы на диске."), 13, SOFT, wrap=True), 1)
        bar.addStretch()
        title = t("Clear list", "Очистить список")
        self.clear_list = button("trash", title, self.clear, label=" " + title, style="neutral")
        bar.addWidget(self.clear_list)
        target = box(row=True, gap=10)
        self.body.addLayout(target)
        target.addWidget(text(t("Add to draft", "В черновик"), 13, SOFT))
        self.recipient = QComboBox()
        self.recipient.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recipient.setMinimumContentsLength(12)
        self.recipient.addItem(t("Select chat", "Выберите чат"), None)
        store = book.host.store
        candidates = {}
        for key in dict.fromkeys([chat_key] + [p.chat.key for p in book.host.panes]):
            try:
                candidates[key] = store.chat(key)
            except KeyError:
                continue
        candidates.update((chat.id, chat) for chat in store.chats())
        for key, chat in candidates.items():
            if not chat.archived:
                title = chat.title or t("New chat", "Новый чат")
                if chat.workspace:
                    title += "  ·  " + Path(chat.workspace).name
                self.recipient.addItem(title[:110], key)
        if chat_key and self.recipient.findData(chat_key) > 0:
            self.recipient.setCurrentIndex(self.recipient.findData(chat_key))
        target.addWidget(self.recipient, 1)
        pane, self.list = panel(margin=2, gap=6)
        self.body.addWidget(scroll(pane), 1)
        book.changed.connect(self.refresh)
        book.progress.connect(self.progress)
        self.refresh()

    def clear(self):
        if ask(self, t("Clear completed downloads?", "Очистить историю загрузок?"),
               t("Files and active downloads are kept.", "Файлы и текущие загрузки сохранятся.")):
            self.book.clear()

    def progress(self):
        for key, (gauge, label) in self.gauges.items():
            item = self.book.running.get(key)
            if not item or not isValid(item):
                continue
            n, total = item.receivedBytes(), item.totalBytes()
            gauge.setRange(0, 100 if total > 0 else 0)
            gauge.setValue(int(n * 100 / total) if total > 0 else 0)
            label.setText(file_size(n) + (" / " + file_size(total) if total > 0 else ""))

    def use(self, path, action):
        if (not path.is_absolute() or not path.is_file() or path.is_symlink()
                or path.resolve().is_relative_to(self.book.host.store.profile.root.resolve())
                or (action == "open" and path.suffix.lower() not in VIEWABLE)):
            warn(self, t("File moved or missing.", "Файл перемещён или удалён."))
            return
        if action == "chat":
            host = self.book.host
            key = self.recipient.currentData()
            try:
                chat = host.store.chat(key)
                if chat.archived:
                    raise KeyError(key)
            except KeyError:
                warn(self, t("Choose a chat first.", "Сначала выберите чат."))
                return
            from windows.video_files import EXTENSIONS
            if path.suffix.lower() in EXTENSIONS:
                host.attach(key, self, [str(path)])
            elif path.suffix.lower() in MEDIA:
                host.media(key, self, path=path)
            elif (path.suffix.lower() in {".png", ".jpg", ".jpeg", ".pdf"}
                  or (chat.workspace and path.resolve().is_relative_to(Path(chat.workspace).resolve()))):
                host.attach(key, self, [str(path)])
            else:
                try:
                    host.store.update(key, draft=text_draft(path, chat.draft))
                    host.chat_changed(key)
                    host.toast(t("Text added to draft", "Текст добавлен в черновик"), self)
                except (OSError, ValueError) as exc:
                    warn(self, str(exc))
            return
        if action == "folder" and os.name == "nt":
            subprocess.Popen(["explorer.exe", "/select,", str(path)])
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if action == "open" else path.parent))):
            warn(self, t("Cannot open this file.", "Не удалось открыть файл."))

    def refresh(self):
        clear(self.list)
        self.gauges = {}
        self.clear_list.setEnabled(len(self.book.rows) > len(self.book.running))
        if not self.book.rows:
            self.list.addWidget(text(t("Downloads from the browser and messengers will appear here.",
                                       "Здесь появятся загрузки из браузера и мессенджеров."), 14, SOFT, wrap=True))
        for entry in self.book.rows:
            path, key = Path(entry["path"]), entry["id"]
            row, col = panel("chip", margin=(12, 8, 9, 8), gap=4)
            self.list.addWidget(row)
            head = box(row=True, gap=4)
            col.addLayout(head)
            left = box(gap=3)
            head.addLayout(left, 1)
            left.addWidget(Elide(path.name, bold=True))
            status = {"done": file_size(entry["size"]), "active": "", "interrupted": t("Interrupted", "Прервано"),
                      "cancelled": t("Cancelled", "Отменено")}[entry["status"]]
            detail = Elide(time.strftime("%d.%m  %H:%M  ·  ", time.localtime(entry["time"])) + status, size=12, color=SOFT)
            left.addWidget(detail)
            if key in self.book.running:
                gauge = QProgressBar()
                gauge.setTextVisible(False)
                gauge.setFixedHeight(4)
                col.addWidget(gauge)
                self.gauges[key] = (gauge, detail)
                head.addWidget(button("close", t("Cancel download", "Отменить загрузку"),
                                      lambda k=key: self.book.cancel(k)))
            elif entry["status"] == "done":
                if path.suffix.lower() in VIEWABLE:
                    head.addWidget(button("file", t("Open file", "Открыть файл"), lambda p=path: self.use(p, "open")))
                head.addWidget(button("folder", t("Show in folder", "Показать в папке"), lambda p=path: self.use(p, "folder")))
                head.addWidget(button("paperclip", t("Add to draft", "Добавить в черновик"), lambda p=path: self.use(p, "chat"), color=MINT))
        self.list.addStretch()
        self.progress()
