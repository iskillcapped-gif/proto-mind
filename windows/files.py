"""Project-local file browsing, read-only previews and hash-bound attachments."""

from __future__ import annotations

import base64
import json
from pathlib import Path, PurePosixPath
from uuid import uuid4

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QWidget,
)
from shiboken6 import isValid

from proto_mind.native_images import MAX_IMAGES, MAX_TOTAL_IMAGE_BYTES
from proto_mind.native_workspace import MAX_CONTEXT_FILE_CHARS, MAX_CONTEXT_FILES
from windows.chat import Readable
from windows.design import (
    MINT,
    SOFT,
    Elide,
    Sheet,
    ask,
    box,
    button,
    icon,
    panel,
    text,
)
from windows.language import t
from windows.file_updates import FileUpdates

IMAGE = {".jpg", ".jpeg", ".png"}
OFFICE = {".docx", ".xlsx", ".pptx"}


def describe(item):
    content = item.get("content", {})
    return content["text"] if "text" in content else json.dumps(content, ensure_ascii=False, indent=2)


def relative_path(chat, path):
    if not chat.workspace:
        raise ValueError(
            t(
                "Choose a project folder before attaching source files.",
                "Перед добавлением исходников выберите папку проекта.",
            )
        )
    if not path.is_absolute():
        return path.as_posix()
    try:
        return path.relative_to(Path(chat.workspace)).as_posix()
    except ValueError:
        raise ValueError(
            t("Choose a file in this chat’s project.", "Выберите файл в проекте этого чата.")
        ) from None


def preview(host, key, path, callback, pages=None, expected=None):
    chat = host.store.chat(key)
    host.store.verify_project(chat.project)
    suffix = path.suffix.lower()
    params = {}
    if suffix in IMAGE | {".pdf"}:
        if not path.is_absolute():
            path = Path(chat.workspace) / path
        method = "image_preview" if suffix in IMAGE else "pdf_preview"
        params.update(path=str(path))
        if pages is not None:
            params["pages"] = pages
        if expected:
            params["expected_sha256"] = expected
    else:
        params["path"] = relative_path(chat, path)
        params["workspace_root"] = chat.workspace
        method = "document_read" if suffix in OFFICE else "workspace_read"

    def done(data, error):
        if host.closing:
            return
        if host.store.chat(key).workspace != chat.workspace:
            callback(None, {"message": t("Project changed.", "Проект изменился.")})
            return
        if not error and expected and suffix not in IMAGE | {".pdf"} and data.get("sha256") != expected:
            callback(
                None,
                {
                    "message": t(
                        "The file has changed. Open it again.", "Файл изменился. Откройте его заново."
                    )
                },
            )
            return
        callback(data, error)

    host.tasks.service(method, params, done)


def attach_result(host, key, path, data, parent):
    original = host.store.chat(key)
    generation = host.store.generation(key)

    def current_chat():
        # A modal question runs a nested Qt event loop. A second file may
        # already be attached, or the chat may have changed project/access.
        if host.closing:
            raise ValueError(t("The window is closing.", "Окно закрывается."))
        try:
            chat = host.store.chat(key)
        except KeyError:
            raise ValueError(t("Chat unavailable.", "Чат недоступен.")) from None
        if (chat.archived or chat.project != original.project or chat.workspace != original.workspace
                or generation != host.store.generation(key)):
            raise ValueError(t("Chat changed. Reopen the attachment.", "Чат изменился. Откройте вложение заново."))
        host.store.verify_project(chat.project)
        return chat

    suffix = path.suffix.lower()
    if suffix in OFFICE:
        part = describe(data)
        if ask(
            parent,
            t("Insert a document preview?", "Добавить текст документа?"),
            t(
                "A local excerpt will be placed in the draft. Review it before sending.",
                "В черновик попадёт извлечённый фрагмент. Проверьте его перед отправкой.",
            ),
        ):
            current_chat()
            host.insert(key, path.name + "\n" + part[:12000])
            return True
        return False
    if suffix in IMAGE:
        kind, spec = "images", data["image"]
    elif suffix == ".pdf":
        if not data.get("has_text"):
            raise ValueError(
                t(
                    "No text on the selected pages. Attach a screenshot of the page for image analysis.",
                    "На выбранных страницах нет текста. Для разбора изображения прикрепите скриншот.",
                )
            )
        kind, spec = "pdfs", data["pdf"]
    else:
        kind = "files"
        spec = {"path": data["path"], "sha256": data["sha256"]}
        if data["characters"] > MAX_CONTEXT_FILE_CHARS and not ask(
            parent,
            t("Attach an excerpt?", "Прикрепить фрагмент?"),
            t(
                f"Only the first {MAX_CONTEXT_FILE_CHARS} characters will be included.",
                f"Будут добавлены первые {MAX_CONTEXT_FILE_CHARS} символов.",
            ),
        ):
            return False
    chat = current_chat()
    items = [it for it in chat.attachments if (it["kind"], it["spec"].get("path")) != (kind, spec["path"])]
    if kind == "pdfs":
        items = [it for it in items if it["kind"] != "pdfs"]
    if (
        sum(1 for it in items if it["kind"] == kind)
        >= {"images": MAX_IMAGES, "pdfs": 1, "files": MAX_CONTEXT_FILES}[kind]
    ):
        raise ValueError(t("Too many attachments of this type.", "Слишком много вложений этого типа."))
    if (
        kind == "images"
        and sum(it["spec"]["size_bytes"] for it in items if it["kind"] == "images") + spec["size_bytes"]
        > MAX_TOTAL_IMAGE_BYTES
    ):
        raise ValueError(t("Images must total at most 8 MiB.", "Общий размер изображений до 8 МиБ."))
    items.append({"name": path.name, "kind": kind, "spec": spec})
    host.store.update(key, attachments=items)
    host.chat_changed(key)
    return True


def page_numbers(raw, total):
    selection = set()
    for group in raw.split(","):
        bounds = group.strip().split("-")
        if len(bounds) > 2 or not all(v.strip().isdigit() and len(v.strip()) <= 4 for v in bounds):
            raise ValueError(t("Enter pages like 1, 3-5.", "Укажите страницы, например 1, 3-5."))
        lo, hi = int(bounds[0]), int(bounds[-1])
        if not 1 <= lo <= hi <= total:
            raise ValueError(t("Check page numbers.", "Проверьте номера страниц."))
        selection.update(range(lo, hi + 1))
    if not 1 <= len(selection) <= 8:
        raise ValueError(t("Select up to eight pages.", "Выберите до восьми страниц."))
    return sorted(selection)


class PDFPages(Sheet):
    def __init__(self, host, key, parent, path, initial):
        super().__init__(parent, t("Select PDF pages", "Выберите страницы PDF"), 510, 480)
        self.host, self.key, self.path, self.data = host, key, path, initial
        self.pages = initial["pdf"]["page_count"]
        self.body.addWidget(
            text(f"{path.name}   ·   {self.pages} " + t("pages", "стр."), 13, SOFT, wrap=True)
        )
        self.numbers = self.field(
            t("Pages to include · 1 to 8", "Какие страницы добавить · до 8"), "1", "1, 3-5"
        )
        self.body.addWidget(
            text(
                t(
                    "Only extracted text is sent, up to 3,000 characters per page.",
                    "Будет отправлен только текст, до 3000 символов на страницу.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.excerpt = QPlainTextEdit()
        self.excerpt.setReadOnly(True)
        self.body.addWidget(self.excerpt, 1)
        self.numbers.textChanged.connect(self.changed)
        self.buttons(t("Attach", "Прикрепить"), self.apply)
        self.received(initial, None)

    def changed(self, raw):
        self.acceptButton.setEnabled(False)
        try:
            pages = page_numbers(raw, self.pages)
        except ValueError as exc:
            self.excerpt.setPlainText(str(exc))
            return

        def done(data, error):
            if isValid(self) and raw == self.numbers.text():
                self.received(data, error)

        preview(self.host, self.key, self.path, done, pages, self.data["pdf"]["sha256"])

    def received(self, data, error):
        if error:
            self.excerpt.setPlainText(error["message"])
            return
        self.data = data
        self.acceptButton.setEnabled(data["has_text"])
        self.excerpt.setPlainText(
            "\n\n".join(f"{p['number']}\n{p['text']}" for p in data["pages"])
            if data["has_text"]
            else t("These pages have no readable text.", "Здесь нет читаемого текста.")
        )

    def apply(self):
        try:
            if attach_result(self.host, self.key, self.path, self.data, self):
                self.accept()
        except (ValueError, OSError) as exc:
            self.host.toast(str(exc), self)


class Attachments:
    def attachment_library(self, key, parent, seq=None):
        from windows.shelf_view import Shelf

        dialog = Shelf(self, key, parent, seq)
        dialog.show()
        return dialog

    def attach(self, key, parent, paths=None):
        if not paths:
            paths, _ = QFileDialog.getOpenFileNames(
                parent, t("Select attachments", "Выбор вложений"), self.store.chat(key).workspace
            )
        from windows import video_files, video_view

        videos = [Path(raw) for raw in paths if Path(raw).suffix.lower() in video_files.EXTENSIONS]
        if videos:
            video_view.add(self, key, parent, videos)
        for raw in paths:
            path = Path(raw)
            if path in videos:
                continue

            def ready(data, error, path=path):
                if not isValid(parent) or self.closing:
                    return
                if error:
                    self.toast(error["message"], parent)
                    return
                if path.suffix.lower() == ".pdf":
                    PDFPages(self, key, parent, path, data).show()
                    return
                try:
                    attach_result(self, key, path, data, parent)
                except (OSError, ValueError) as exc:
                    self.toast(str(exc), parent)

            try:
                preview(self, key, path, ready)
            except (ValueError, OSError) as exc:
                self.toast(str(exc), parent)

    def attach_paste(self, key, parent, image):
        if image is None or image.isNull():
            return
        folder = self.store.profile.root / "clipboard"
        folder.mkdir(exist_ok=True)
        path = folder / (str(uuid4()) + ".png")
        if not image.save(str(path), "PNG"):
            self.toast(t("Could not save the pasted image.", "Не удалось сохранить изображение."), parent)
            return
        self.attach(key, parent, [path])

    def clear_clipboard_files(self):
        folder = self.store.profile.root / "clipboard"
        if not folder.is_dir() or folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
            return
        retained = {
            item["spec"]["path"]
            for archived in (True, False)
            for c in self.store.chats(archived=archived)
            for item in c.attachments
            if item["kind"] in ("images", "pdfs")
        }
        from uuid import UUID

        for image in folder.iterdir():
            if image.suffix.lower() not in IMAGE | {".pdf"}:
                continue
            try:
                if (
                    str(UUID(image.stem)) == image.stem
                    and str(image) not in retained
                    and not image.is_symlink()
                ):
                    image.unlink()
            except (ValueError, OSError):
                pass


class FilePage(QWidget):
    """A file tab has a stable project and a stable destination for attachments."""

    def __init__(self, pane, key, path=None):
        super().__init__()
        self.pane, self.key, self.host = pane, key, pane.host
        self.root = Path(self.host.store.chat(key).workspace)
        self.dir = ""
        self.ticket = 0
        self.preview_data = None
        self.selection = ""
        self.setWindowTitle(self.root.name)
        self.setMinimumWidth(200)
        l = box(self, gap=6, margin=(6, 0, 6, 8))
        self.tools, bar = panel(row=True, gap=3)
        self.back = button("prev", t("Up a folder", "На уровень вверх"), self.up, size=28)
        bar.addWidget(self.back)
        self.title = Elide(self.root.name, size=13, color=SOFT)
        bar.addWidget(self.title, 1)
        bar.addWidget(button("refresh", t("Refresh", "Обновить"), self.reload, size=28))
        bar.addWidget(button("detach", t("Open folder", "Открыть папку"), self.reveal, size=28))
        l.addWidget(self.tools)
        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        l.addWidget(self.split, 1)
        self.list_body, top = panel(gap=5)
        self.filter = QLineEdit()
        self.filter.setMaxLength(160)
        self.filter.setPlaceholderText(t("Search this folder and below…", "Поиск по папке и вложенным…"))
        self.filter.setObjectName("filter")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.filter_items)
        self.listing = QListWidget()
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.itemClicked.connect(self.activate)
        self.listing.itemActivated.connect(self.activate)
        top.addWidget(self.filter)
        top.addWidget(self.listing, 1)
        self.split.addWidget(self.list_body)
        self.preview_box, preview_layout = panel(gap=5)
        self.split.addWidget(self.preview_box)
        self.preview_box.hide()
        preview_bar = box(row=True, gap=3)
        self.name = Elide(size=13, bold=True)
        preview_bar.addWidget(self.name, 1)
        self.prev_page = button(
            "prev", t("Previous page", "Предыдущая страница"), lambda: self.pdf(self.pg - 1), size=26
        )
        self.page_label = text("", 12, SOFT)
        self.next_page = button(
            "next", t("Next page", "Следующая страница"), lambda: self.pdf(self.pg + 1), size=26
        )
        for ctrl in (self.prev_page, self.page_label, self.next_page):
            preview_bar.addWidget(ctrl)
        self.attach_button = button(
            "paperclip",
            t("Attach to original chat", "Вложить в исходный чат"),
            self.attach,
            size=26,
            color=MINT,
        )
        self.updates = FileUpdates(self, preview_bar)
        preview_bar.addWidget(self.attach_button)
        self.wide_button = button("expand", t("Expand preview", "Развернуть просмотр"), self.wide, size=26)
        preview_bar.addWidget(self.wide_button)
        preview_bar.addWidget(
            button("close", t("Close preview", "Закрыть просмотр"), self.close_preview, size=26)
        )
        preview_layout.addLayout(preview_bar)
        self.stack = QStackedWidget()
        self.plain = QPlainTextEdit()
        self.plain.setObjectName("mono")
        self.plain.setReadOnly(True)
        self.image = QLabel()
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.image.setAlignment(Qt.AlignCenter)
        self.markdown = Readable()
        self.markdown.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.markdown.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.markdown.setMinimumHeight(0)
        self.markdown.setMaximumHeight(16777215)
        self.markdown.document().documentLayout().documentSizeChanged.disconnect(self.markdown.fit)
        self.markdown.anchorClicked.connect(lambda url: self.host.follow_link(key, url, self))
        for item in (self.plain, self.image, self.markdown):
            self.stack.addWidget(item)
        preview_layout.addWidget(self.stack, 1)
        self.status = Elide("", size=12, color=SOFT)
        l.addWidget(self.status)
        if path:
            self.dir = str(PurePosixPath(path).parent)
            if self.dir == ".":
                self.dir = ""
        self.load(str(path) if path else None)

    def set_header(self, visible):
        self.tools.setVisible(visible)
        self.filter.setVisible(visible)
        self.status.setVisible(visible)
        for i in range(self.preview_box.layout().itemAt(0).layout().count()):
            item = self.preview_box.layout().itemAt(0).layout().itemAt(i).widget()
            if item in (self.prev_page, self.page_label, self.next_page):
                item.setVisible(visible and self.selection.lower().endswith(".pdf"))
            else:
                item.setVisible(visible)

    def reveal(self):
        self.host.store.verify_project(self.host.store.chat(self.key).project)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.root / self.dir)))

    def filter_items(self, q):
        self.updates.filter(q)

    def up(self):
        self.dir = str(PurePosixPath(self.dir).parent)
        if self.dir == ".":
            self.dir = ""
        self.reload()

    def reload(self):
        self.load(None)

    def load(self, selection):
        self.close_preview()
        self.updates.reset()
        token = self.ticket
        self.listing.clear()
        self.filter.clear()
        self.back.setEnabled(bool(self.dir))
        self.title.setText(self.root.name + ("  /  " + self.dir if self.dir else ""))
        self.status.setText(t("Reading folder…", "Читаю папку…"))

        def ready(data, error):
            if not isValid(self) or self.ticket != token:
                return
            if error:
                self.status.setText(error["message"])
                return
            self.updates.entries = data["entries"]
            self.updates.partial = data.get("partial",False)
            self.filter_items(self.filter.text())
            if selection:
                self.open_file(selection)

        self.host.tasks.service("workspace_list", {"workspace_root": str(self.root), "path": self.dir}, ready)

    def activate(self, item):
        row = item.data(Qt.UserRole)
        if row["directory"]:
            self.dir = row["path"]
            self.reload()
        else:
            self.open_file(row["path"])

    def open_file(self, value):
        self.updates.forget()
        self.ticket += 1
        token = self.ticket
        self.preview_data = None
        self.selection = value
        self.preview_box.show()
        self.name.setText(Path(value).name)
        self.attach_button.setEnabled(False)
        for ctrl in (self.prev_page, self.page_label, self.next_page):
            ctrl.hide()
        self.stack.setCurrentWidget(self.plain)
        self.plain.setPlainText(t("Opening…", "Открываю…"))
        self.setWindowTitle(Path(value).name)
        self.split.setSizes([140, 320])
        if self.height() < 460 and not self.list_body.isHidden():
            self.wide()

        def ready(data, error):
            if not isValid(self) or token != self.ticket:
                return
            if error:
                self.plain.setPlainText(error["message"])
                return
            self.preview_data = data
            self.attach_button.setEnabled(True)
            if "image" in data:
                self.show_image(data["data_base64"])
            elif "pdf" in data:
                self.pdf(1)
            elif "content" in data:
                self.plain.setPlainText(describe(data))
            else:
                self.updates.watch()
                if value.lower().endswith(".md"):
                    self.markdown.present(data["preview"])
                    self.stack.setCurrentWidget(self.markdown)
                else:
                    self.plain.setPlainText(data["preview"])
                self.status.setText(
                    t("Preview truncated", "Фрагмент файла")
                    if data.get("truncated")
                    else f"{data['size_bytes']:,} " + t("bytes", "байт")
                )

        try:
            preview(self.host, self.key, self.root / value, ready)
        except (ValueError, OSError) as exc:
            self.plain.setPlainText(str(exc))

    def show_image(self, b64):
        self.pix = QPixmap()
        if not self.pix.loadFromData(base64.b64decode(b64)):
            self.stack.setCurrentWidget(self.plain)
            self.plain.setPlainText(t("Preview is unavailable.", "Просмотр недоступен."))
            return
        self.stack.setCurrentWidget(self.image)
        self.scale()

    def pdf(self, n):
        meta = self.preview_data["pdf"]
        if not 1 <= n <= meta["page_count"]:
            return
        self.pg = n
        self.prev_page.setEnabled(n > 1)
        self.next_page.setEnabled(n < meta["page_count"])
        for item in (self.prev_page, self.page_label, self.next_page):
            item.show()
        self.page_label.setText(f"{n} / {meta['page_count']}")
        self.ticket += 1
        token = self.ticket

        def ready(data, error):
            if not isValid(self) or token != self.ticket:
                return
            if error:
                self.stack.setCurrentWidget(self.plain)
                self.plain.setPlainText(error["message"])
            else:
                self.show_image(data["png_base64"])

        self.host.tasks.service(
            "pdf_render_page", dict(path=meta["path"], page=n, expected_sha256=meta["sha256"]), ready
        )

    def scale(self):
        if self.stack.currentWidget() == self.image and hasattr(self, "pix") and not self.pix.isNull():
            self.image.setPixmap(
                self.pix.scaled(self.stack.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "stack"):
            self.scale()

    def attach(self):
        path = self.root / self.selection
        if path.suffix.lower() == ".pdf":
            PDFPages(self.host, self.key, self, path, self.preview_data).show()
        else:
            try:
                if not attach_result(self.host, self.key, path, self.preview_data, self):
                    return
            except (ValueError, OSError) as exc:
                self.host.toast(str(exc), self)
                return
            self.host.toast(
                t("Added to the original chat draft", "Добавлено в черновик исходного чата"), self
            )

    def close_preview(self):
        self.updates.forget()
        self.preview_data = None
        self.ticket += 1
        self.preview_box.hide()
        self.list_body.show()
        self.selection = ""
        self.setWindowTitle(self.root.name)
        self.wide_button.setIcon(icon("expand"))

    def wide(self):
        self.list_body.setVisible(self.list_body.isHidden())
        self.wide_button.setIcon(icon("shrink" if self.list_body.isHidden() else "expand"))
        self.scale()
