"""A single conversation view used by all three windows."""

from __future__ import annotations

import json
import math
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPen,
    QTextBlockFormat,
    QTextCursor,
    QTextDocument,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QMenu,
    QPlainTextEdit,
    QSizePolicy,
    QTextBrowser,
    QWidget,
)
from shiboken6 import isValid

from proto_mind.native_bridge import describe_input
from windows import video_files, video_view
from windows.inline_document import InlineDocument, answer_parts, live_text
from windows.chat_activity import activity_text, live_items, live_log, segments, stream_tail
from windows.clarifications import QuestionArea
from windows import appearance
from windows.design import (
    GOLD,
    INK,
    MINT,
    SOFT,
    TEXT,
    action,
    ask,
    box,
    button,
    clear,
    icon,
    panel,
    pop,
    report,
    scroll,
    text,
)
from windows.language import effort_name, label, provider_name, t
from windows.inline_card import InlineCard
from windows.studio import StudioBadge, storyboard
from windows.flow_view import FlowSheet, access_menu, flow_controls, guarded, mode_title, response_actions


class Entry(QPlainTextEdit):
    send = Signal()
    dropped = Signal(list)
    imagePasted = Signal(object)

    def __init__(self):
        super().__init__()
        self.setObjectName("entry")
        self.setAccessibleName(t("Message", "Сообщение"))
        self.setTabChangesFocus(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setFixedHeight(50)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.textChanged.connect(self.fit)

    def fit(self, *args):
        lines = sum(
            self.document().findBlockByNumber(i).lineCount() for i in range(min(self.blockCount(), 10))
        )
        wanted = min(180, max(50, int(self.fontMetrics().lineSpacing() * lines + 18)))
        if self.height() != wanted:
            self.setFixedHeight(wanted)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & (
            Qt.ShiftModifier | Qt.AltModifier
        ):
            self.send.emit()
            e.accept()
        else:
            super().keyPressEvent(e)

    def canInsertFromMimeData(self, source):
        return source.hasUrls() or source.hasImage() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasUrls() and all(x.isLocalFile() for x in source.urls()):
            self.dropped.emit([u.toLocalFile() for u in source.urls()])
        elif source.hasImage():
            self.imagePasted.emit(source.imageData())
        else:
            super().insertFromMimeData(source)


class Readable(QTextBrowser):
    """Native Markdown selection and links. Rendering an answer never fetches a URL."""

    def __init__(self, value="", user=False):
        super().__init__()
        self.user = user
        self.last = None
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setReadOnly(True)
        self.setTextInteractionFlags(
            Qt.TextSelectableByMouse
            | Qt.TextSelectableByKeyboard
            | Qt.LinksAccessibleByMouse
            | Qt.LinksAccessibleByKeyboard
        )
        self.setFrameShape(QFrame.NoFrame)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setLineWrapMode(QTextBrowser.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("font-size:15px; background:transparent; color:#e4e8ed; border:none; padding:0px")
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.present(value)

    def loadResource(self, kind, url):
        return None

    def wheelEvent(self, event):
        if self.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff:
            event.ignore()
        else:
            super().wheelEvent(event)

    def fit(self, *args):
        height = max(22, math.ceil(self.document().size().height()) + 3)
        if height != self.height():
            self.setFixedHeight(height)

    def present(self, value):
        if value == self.last:
            return
        self.last = value
        if self.user:
            self.setPlainText(value)
        else:
            flags = QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML
            self.document().setMarkdown(value, flags)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        block = self.document().firstBlock()
        while block.isValid():
            fmt = block.blockFormat()
            fmt.setLineHeight(130, QTextBlockFormat.ProportionalHeight.value)
            fmt.setBottomMargin(4 if block.textList() else 8)
            fmt.setTopMargin(7 if fmt.headingLevel() else 0)
            cursor.setPosition(block.position())
            cursor.setBlockFormat(fmt)
            block = block.next()
        cursor.endEditBlock()
        self.fit()


class Pulse(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(17, 17)
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.update)

    def showEvent(self, e):
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#33403f"), 2))
        p.drawEllipse(QRectF(2, 2, 13, 13))
        p.setPen(QPen(QColor(appearance.accent()), 2, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(2, 2, 13, 13), int((-time.monotonic() * 350 % 360) * 16), 112 * 16)
        p.end()


class Start(QWidget):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.host = view.host
        self.lay = box(self, gap=12)
        self.lay.addStretch(5)
        mark = appearance.Mark("cube", 64)
        self.mark = mark
        self.lay.addWidget(mark, 0, Qt.AlignCenter)
        self.title = text(t("What shall we work on?", "Чем займёмся?"), 28, TEXT, True, True)
        self.title.setAlignment(Qt.AlignCenter)
        self.lay.addWidget(self.title)
        self.summary = text("", 14, SOFT, False, True)
        self.summary.setAlignment(Qt.AlignCenter)
        self.lay.addWidget(self.summary)
        self.lay.addSpacing(12)
        self.options = box(row=True, gap=8)
        self.lay.addLayout(self.options)
        self.lay.addStretch(6)

    def refresh(self, chat, small):
        clear(self.options)
        connect = not self.host.store.get("consent", False) and chat.model.cloud
        self.summary.setText(
            Path(chat.workspace).name
            if chat.workspace
            else t(
                "Connect an account, an API or a local model.",
                "Подключите аккаунт, API или локальную модель.",
            )
            if connect
            else t("Start with a question or bring a project.", "Задайте вопрос или выберите проект.")
        )
        tight = small and self.host.minimum_pane_width < 290
        self.options.setSpacing(4 if tight else 8)
        self.options.addStretch()

        items = [
            ("folder", t("Open project", "Открыть проект"), self.view.choose_project),
            (
                "video",
                t("Attach videos", "Добавить видео"),
                lambda: video_view.choose(self.host, self.view.key, self.view),
            ),
            ("memory", t("Memory", "Память"), lambda: self.host.memory(self.view.key, self.view)),
        ]
        if connect:
            items[0] = (
                "link",
                t("Connect AI", "Подключить ИИ"),
                lambda: self.host.settings(self.view, "providers", chat_key=self.view.key),
            )
        for name, label_, cb in items:
            primary = name == "link"
            b = button(
                name,
                label_,
                cb,
                label="" if small and not primary else (" " if tight else "  ") + label_,
                size=34 if tight else 40,
                style="primary" if primary else "neutral",
                color=INK if primary else MINT,
            )
            if tight and primary:
                b.setStyleSheet("QPushButton#primary { padding:0 6px; font-size:13px; }")
            self.options.addWidget(b)
        self.options.addStretch()

    def resizeEvent(self, event):
        self.mark.setVisible(self.height() > 218)
        self.summary.setVisible(self.height() > 164)
        self.title.setVisible(self.height() > 94)
        width = self.width()
        size = 18 if width < 330 else 21 if width < 460 else 28
        self.title.setStyleSheet(f"color:{TEXT};font-size:{size}px;font-weight:600;")
        super().resizeEvent(event)


class ChatView(QFrame):
    selected = Signal(str)

    def __init__(self, host, key):
        super().__init__()
        self.host, self.store, self.tasks = host, host.store, host.tasks
        self.key = ""
        self.compact = False
        self.micro = False
        self.binding = False
        self.shown_count = 40
        self.auto_bottom = True
        self.cards = {}
        self.example = None
        self.last_rows = ()
        self.live_text = None
        self.setMinimumWidth(min(272, host.minimum_pane_width))
        outer = box(self)
        self.content = QWidget()
        self.content.setMaximumWidth(796)
        self.content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        outer.addWidget(self.content, 1)
        outer.setAlignment(self.content, Qt.AlignHCenter)
        inner = box(self.content, gap=6)
        from windows.find import FindBar

        self.findbar = FindBar(self)
        inner.addWidget(self.findbar)
        from windows.home import HomePanel
        self.home = HomePanel(self)
        inner.addWidget(self.home.header)
        inner.addWidget(self.home)
        self.start = Start(self)
        self.start.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        inner.addWidget(self.start, 1)
        self.page, self.thread = panel(margin=(1, 18, 6, 10), gap=16)
        self.questions = QuestionArea(self)
        self.questions.setParent(self.page)
        self.view = scroll(self.page)
        self.view.viewport().installEventFilter(self)
        self.view.verticalScrollBar().rangeChanged.connect(self.grew)
        self.view.verticalScrollBar().valueChanged.connect(self.scrolled)
        inner.addWidget(self.view, 1)
        from windows.action_preview import ActionPreview

        self.preview = ActionPreview(self)
        self.attention = button(
            "info", "", self.open_attention, label=" ", style="tag", color=MINT
        )
        self.attention.hide()
        inner.addWidget(self.attention)
        self.jump = button("down", t("Latest message", "В конец чата"), self.bottom, style="neutral", size=30)
        self.jump.setParent(self.view.viewport())
        self.jump.hide()
        self.badge = button(
            "folder",
            t("Project folder", "Папка проекта"),
            self.choose_project,
            label=t("  Project folder", "  Папка проекта"),
            color=SOFT,
            style="compact",
            size=28,
        )
        inner.addWidget(self.badge, 0, Qt.AlignCenter)
        self.composer, composer = panel("composer", gap=4, margin=(10, 10, 10, 9))
        self.studio_badge = StudioBadge(self, inner)
        inner.addWidget(self.composer)
        self.videos = box(gap=2)
        composer.addLayout(self.videos)
        self.attachments = box(row=True, gap=5)
        composer.addLayout(self.attachments)
        self.plan = box(row=True, gap=5)
        composer.addLayout(self.plan)
        self.flow_strip, strip = panel(row=True,gap=4)
        self.flow_hint = button("tasks", t("Tasks and context","Задачи и контекст"), self.open_flow,
                                label=" ", style="tag", size=26, pixels=14, color=MINT)
        self.next_button = button("next",t("Queue the next task","Добавить в очередь"),self.enqueue,
                                  label=t(" Up next"," Следом"),style="tag",size=26,pixels=14,color=MINT)
        strip.addWidget(self.flow_hint)
        strip.addStretch()
        strip.addWidget(self.next_button)
        composer.addWidget(self.flow_strip)
        self.input = Entry()
        composer.addWidget(self.input)
        self.input.send.connect(self.send)
        self.input.textChanged.connect(self.input_changed)
        self.input.dropped.connect(lambda files: self.host.attach(self.key, self, files))
        self.input.imagePasted.connect(lambda image: self.host.attach_paste(self.key, self, image))
        bar = box(row=True, gap=3)
        composer.addLayout(bar)
        self.plus = button("plus", t("Attach files and open tools", "Вложения и инструменты"), self.plus_menu, pixels=20)
        self.access = button("shield", t("Access", "Доступ"), self.full_menu, style="compact")
        self.access.setMinimumWidth(30)
        self.models = button(
            "", t("Model and effort", "Модель и усилие"), self.model_menu, label="Model", style="compact"
        )
        self.mic = button("mic", t("Dictate", "Диктовка"), lambda: host.dictate(self.key, self), pixels=18)
        self.submit = button(
            "send", t("Send", "Отправить"), self.send_or_stop, style="send", color=INK, size=34, pixels=20
        )
        self.flow_button = button("tasks", t("Tasks and context","Задачи и контекст"),self.open_flow,size=28,pixels=16)
        bar.addWidget(self.plus)
        bar.addWidget(self.flow_button)
        bar.addWidget(self.access)
        bar.addStretch()
        bar.addWidget(self.models)
        bar.addWidget(self.mic)
        bar.addWidget(self.submit)
        self.setAcceptDrops(True)
        self.updateTimer = QTimer(self, interval=1000)
        self.updateTimer.timeout.connect(self.tick)
        host.tasks.changed.connect(self.refresh)
        host.tasks.started.connect(self.refresh)
        self.open(key)

    def open(self, key):
        self.findbar.reset()
        if getattr(self, "key", None) and self.key != key:
            self.host.stop_dictation(self)
            self.dismiss_example(refresh=False)
        self.key = key
        self.preview.sync()
        self.shown_count = 40
        self.auto_bottom = True
        self.last_rows = None
        self.refresh(key)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and all(url.isLocalFile() for url in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self.host.attach(self.key, self, [url.toLocalFile() for url in e.mimeData().urls()])
            e.acceptProposedAction()

    def scrolled(self, value):
        bar = self.view.verticalScrollBar()
        self.auto_bottom = self.findbar.active is None and value >= bar.maximum() - 34
        self.jump.setVisible(not self.auto_bottom)
        self.jump.move(
            (self.view.viewport().width() - self.jump.width()) // 2, self.view.viewport().height() - 38
        )
        self.jump.raise_()

    def grew(self, *args):
        if hasattr(self, "preview") and self.preview.isVisible() and self.preview.anchor is None:
            self.preview.place()
        # A queued layout or range change can land after a search result.
        # Only an explicit jump to the end should dismiss a match.
        if self.auto_bottom and self.findbar.active is None:
            self.bottom()

    def bottom(self):
        if isValid(self):
            if self.findbar.active is not None:
                return self.findbar.exit()
            self.auto_bottom = True
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())
            self.jump.hide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        compact, micro = w < 564, w < 425
        gutter = 9 if compact else min(38, max(22, (w - 740) // 4))
        self.layout().setContentsMargins(gutter, 0, gutter, 10 if compact else 19)
        self.content.setFixedWidth(max(224, min(796, w - 2 * gutter)))
        if self.key and (compact, micro) != (self.compact, self.micro):
            self.compact, self.micro = compact, micro
            self.controls(self.store.chat(self.key))
            self.start.refresh(self.store.chat(self.key), compact)
            self.chips(self.store.chat(self.key))
        elif self.key and hasattr(self, "model_caption"):
            self.fit_model_caption()
        if self.key:
            self.scrolled(self.view.verticalScrollBar().value())

    def refresh(self, key):
        if self.key != key:
            return
        self.update_attention()
        self.studio_badge.refresh(key)
        chat = self.store.chat(key)
        run = self.tasks.running.get(key)
        self.binding = True
        if self.input.toPlainText() != chat.draft:
            self.input.setPlainText(chat.draft)
            self.input.moveCursor(QTextCursor.End)
        self.binding = False
        ticket = self.tasks.renewals.pending.get(key)
        renewal = (ticket.checking, ticket.after) if ticket else None
        snapshot = (
            self.store.revision(key),
            bool(run),
            self.shown_count,
            renewal,
            bool(run and run.unsaved),
            stream_tail(run),
            self.findbar.active,
        )
        if self.last_rows != snapshot:
            rows = self.store.messages(key, self.shown_count + 1, near=self.findbar.active)
            self.last_rows = snapshot
            if self.example and self.example_seq != (rows[-1]["seq"] if rows else None):
                self.dismiss_example(refresh=False)
            is_home = key == self.store.home_id()
            self.home.show_chat(chat, is_home, not rows and self.example is None)
            self.start.setVisible(not is_home and not rows and self.example is None)
            self.view.setVisible(bool(rows) or self.example is not None)
            self.badge.setVisible(not rows and not is_home)
            self.start.refresh(chat, self.compact)
            if chat.workspace:
                self.badge.setText(
                    "  " + self.fontMetrics().elidedText(Path(chat.workspace).name, Qt.ElideMiddle, 210)
                )
                self.badge.setToolTip(chat.workspace)
            else:
                self.badge.setText(t("  Project folder", "  Папка проекта"))
                self.badge.setToolTip(t("Project folder", "Папка проекта"))
            self.render(chat, rows, run if self.findbar.active is None else None)
            self.chips(chat)
        self.controls(chat)
        if run:
            self.tick()
            if self.isVisible():
                self.updateTimer.start()
        else:
            self.updateTimer.stop()

    def open_attention(self):
        if self.questions.prompts and self.questions.prompts[0].kind == "tool":
            self.bottom()
            self.questions.stack.itemAt(0).widget().entry.setFocus()
            return
        self.host.review_attention(self.key, self)

    def update_attention(self):
        from windows.agent import pending_note

        note = pending_note(self.store, self.key)
        if note and note[0] == "repair" and self.key in self.tasks.running:
            note = None
        self.attention.setVisible(bool(note))
        if note:
            label = (
                t("Answer a question", "Ответить на вопрос")
                if note[0] == "question"
                else t("Review next step", "Посмотреть следующий шаг")
            )
            if note[0] == "repair":
                label = t("Review repair", "Проверить исправление")
            self.attention.setText("  " + label)
            self.attention.setToolTip(note[1]["text"][:220])
            self.attention.setAccessibleName(label)

    def hideEvent(self, e):
        if getattr(self.host, "dictation", None) and self.host.dictation.view is self:
            self.host.stop_dictation()
        self.updateTimer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        if self.key in self.tasks.running:
            self.updateTimer.start()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.view.viewport():
            if hasattr(self, "preview") and self.preview.current():
                self.preview.fit()
            for card in self.cards.values():
                card.fit()
            if self.example is not None:
                self.example.fit()
        return super().eventFilter(obj, event)

    def render(self, chat, rows, run):
        # An ordinary status update rebuilds the transcript. Move live cards
        # out before deleting the old rows so their JS state survives.
        previous, self.cards = self.cards, {}
        for card in previous.values():
            card.setParent(self.page)
        if self.example is not None:
            self.thread.removeWidget(self.example)
        if self.questions.parentWidget() is not self.page:
            self.questions.setParent(self.page)
            self.questions.hide()
        self.thread.removeWidget(self.questions)
        clear(self.thread)
        self.live_text = None
        if len(rows) > self.shown_count:
            title = t("Earlier messages", "Предыдущие сообщения")
            self.thread.addWidget(
                button("up", title, self.more, label=title, style="compact"), 0, Qt.AlignCenter
            )
        visible = rows[-self.shown_count :]
        question = self.questions.sync(chat, run, visible)
        progress = segments(visible, run)
        tail = stream_tail(run)
        placed = False
        if run:
            self.live_text = Readable()
            self.live_text.anchorClicked.connect(lambda url: self.host.follow_link(chat.id, url, self))
        for row in visible:
            position = row["turn"], row["seq"]
            for line in progress.get(position, []):
                self.thread.addWidget(text(line, 13, SOFT, wrap=True))
            if tail == str(row["seq"]) and row["turn"] == run.turn:
                self.thread.addWidget(self.live_text)
                placed = True
            self.message(chat, row, previous, correction=position in progress and row["role"] == "user")
        for card in previous.values():
            card.release()
            card.deleteLater()
        if run:
            holder, l = panel(gap=8)
            if not placed:
                l.addWidget(self.live_text)
            headline = box(row=True, gap=7)
            if not run.done:
                headline.addWidget(Pulse())
            self.status = text("", 13, SOFT, wrap=True)
            headline.addWidget(self.status, 1)
            if run.unsaved:
                title = t("Save again", "Сохранить ещё раз")
                headline.addWidget(
                    button(
                        "save",
                        title,
                        lambda: self.tasks.persist(chat.id, run.turn),
                        label=" " + title,
                        style="tag",
                    )
                )
            headline.addWidget(
                button("more", t("Activity", "Ход работы"), lambda: self.show_log(run), size=25)
            )
            l.addLayout(headline)
            self.thread.addWidget(holder)
        if question != "finished":
            self.thread.addWidget(self.questions)
        self.questions.setVisible(bool(question))
        if self.example is not None:
            self.thread.addWidget(self.example)
        self.thread.addStretch(1)
        if self.auto_bottom and self.findbar.active is None:
            QTimer.singleShot(0, self, self.grew)

    def more(self):
        self.shown_count += 40
        prev_height = self.view.verticalScrollBar().maximum()
        self.refresh(self.key)

        def settle():
            v = self.view.verticalScrollBar()
            v.setValue(v.maximum() - prev_height)

        QTimer.singleShot(1, self, settle)

    def tick(self):
        run = self.tasks.running.get(self.key)
        if run and self.live_text:
            if run.unsaved:
                self.updateTimer.stop()
                self.status.setText(t("Unsaved result", "Результат не сохранён"))
                self.live_text.setVisible(True)
                self.live_text.present(run.text)
                return
            latest = live_log(run)
            question = self.questions.sync(run.chat, run)
            mode = (t("Question", "Уточнение") if question == "commentary" else
                    t("Stopping", "Останавливаю") if run.stopping else run.video_status or activity_text(latest, live_items(run)))
            elapsed = int(time.monotonic() - run.start)
            self.status.setText(f"{mode}   ·   {elapsed // 60}:{elapsed % 60:02}")
            self.live_text.setVisible(bool(run.text) and question != "stream")
            if run.text and question != "stream":
                self.live_text.present(live_text(run.text, t("Preparing interactive preview", "Готовлю интерактив")))

    def show_log(self, run):
        latest = next((e["log"] for e in reversed(run.log) if "log" in e), {})
        self.host.receipt(run.chat.id, self, {"work_log": latest}, "running")

    def message(self, chat, row, previous, *, correction=False):
        user = row["role"] == "user"
        notice = row["role"] == "notice"
        holder, l = panel("bubble" if user else "", margin=(14, 10, 14, 8) if user else 0, gap=4)
        if notice or row["pending"] == -1 or user and row["status"] == "unknown":
            l.addWidget(
                text(
                    t("Check delivery before retrying", "Проверьте результат перед повтором")
                    if row["status"] == "unknown" or row["pending"]
                    else t("Stopped", "Остановлено")
                    if row["status"] == "stopped"
                    else t("Couldn’t complete this request", "Не удалось завершить запрос"),
                    13,
                    GOLD,
                    True,
                    True,
                )
            )
        elif row["pending"]:
            l.addWidget(text(t("Correction pending", "Отправляю уточнение"), 12, SOFT))
        value = row["text"]
        if user and row.get("videos"):
            l.addWidget(video_view.strip(self, json.loads(row["videos"])))
        if user and row.get("filenames"):
            names = row["filenames"]
            from windows.pictures import previews

            thumbs = previews(self.host, self, row["seq"], min(565, round(self.width() * 0.72)))
            if thumbs:
                l.addLayout(thumbs)
            l.addWidget(
                button(
                    "paperclip",
                    names,
                    lambda: self.host.attachment_library(chat.id, self, row["seq"]),
                    label=" "
                    + self.fontMetrics().elidedText(
                        names, Qt.ElideMiddle, max(90, min(320, self.width() // 2))
                    ),
                    style="tag",
                    size=27,
                    color=MINT,
                ),
                0,
                Qt.AlignLeft,
            )
        if not user and not notice and json.loads(row["model"]).get("provider") == "mock":
            value = t(
                "**Offline demo**\n\nYour message made a round trip through the local engine. No model was called. Open the task details to inspect the test response.",
                "**Офлайн-демо**\n\nЗапрос прошёл через локальное ядро. Модель не вызывалась. Тестовый ответ доступен в деталях задачи.",
            )
        detail = json.loads(row["detail"])
        if not user and not notice and detail.get("recovered"):
            l.addWidget(text(t("Recovered text · verify files separately","Текст восстановлен · проверьте файлы отдельно"),13,MINT,wrap=True))
        if not user and detail.get("sender"):
            l.addWidget(text(t("Passed by ","Передал ") + detail["sender"],12,SOFT,wrap=True))
        finding = row["seq"] == self.findbar.active
        ready = row["role"] == "assistant" and row["status"] == "complete" and not row["pending"]
        script = storyboard(value) if ready and not finding else None
        if script is not None:
            l.addWidget(button(
                "video", t("Review storyboard", "Проверить сценарий"),
                lambda: self.host.studio.open(self, chat.id, assistant=row["text"]),
                label=t(" Open storyboard", " Открыть сценарий"), color=MINT, style="tag", size=34,
            ), 0, Qt.AlignLeft)
            value = script
        parts = answer_parts(value) if ready and not finding else [value]
        if (ready and not finding and self.questions.prompts and self.questions.prompts[0].kind == "finished"
                and self.questions.prompts[0].source == str(row["seq"])):
            l.addWidget(self.questions)
            parts = []
        for index, part in enumerate(parts):
            if isinstance(part, InlineDocument):
                key = (chat.id, row["seq"], index, part)
                card = previous.pop(key, None) or InlineCard(part, self.view)
                self.cards[key] = card
                l.addWidget(card)
                card.fit()
                card.show()
                continue
            body = Readable(part, user or notice)
            if finding:
                self.findbar.highlight(body)
            body.anchorClicked.connect(lambda url: self.host.follow_link(chat.id, url, self))
            l.addWidget(body)
        if user:
            if correction:
                when = datetime.fromisoformat(row["time"]).astimezone().strftime("%H:%M")
                l.addWidget(text(t("Correction", "Уточнение") + "  ·  " + when, 11, SOFT))
            line = box(row=True)
            line.addStretch(1)
            line.addWidget(holder, 5)
            self.thread.addLayout(line)
            return
        feedback = box(row=True, gap=3)
        copy = button("copy", t("Copy answer", "Копировать ответ"), size=27, pixels=15)

        def copied():
            QApplication.clipboard().setText(value)
            copy.setIcon(icon("check", MINT))
            QTimer.singleShot(1500, copy, lambda: copy.setIcon(icon("copy")))

        copy.clicked.connect(copied)
        extra = button("more", t("More", "Подробнее"), size=27, pixels=16)
        extra.clicked.connect(lambda: self.response_menu(chat.id, dict(row, text=value), extra))
        feedback.addWidget(copy)
        feedback.addWidget(extra)
        learning_state = (detail.get("learning") or {}).get("state")
        turn_id = row["turn"] or ""
        if turn_id and detail.get("turn_reference") and (detail.get("knowledge_context") or {}).get("project_memory"):
            from windows.learning import LearningExplanation

            title = t("Why did PM suggest this?", "Почему ПМ так решил?")
            l.addWidget(button("memory", title, lambda: LearningExplanation(self, self.host, chat.id, turn=turn_id).show(),
                               label=title, style="neutral", size=28, pixels=15))
        offer = learning_state == "review" or (learning_state == "waiting_for_patch"
                                                and self.host.store.get("learning.offer." + turn_id, False))
        if offer and turn_id and not self.host.store.get("learning.reviewed." + turn_id, False):
            from windows.learning import LearningOffer

            label = t("Review for memory", "Проверить для памяти")
            feedback.addWidget(button("memory", label, lambda: LearningOffer(self, self.host, chat.id, row["turn"]).show(),
                                      label=label, style="neutral", size=27))
        elif not learning_state and detail.get("memory_suggestions"):
            from windows.suggestions import add_button

            add_button(self.host, self, chat, row, detail["memory_suggestions"], feedback)
        if notice and detail.get("resets_at"):
            label = self.tasks.renewals.label(chat.id, row["turn"])
            if label:
                b = button(
                    "clock",
                    label,
                    lambda: self.tasks.renewals.toggle(chat.id, row["turn"]),
                    label=" " + label,
                    style="tag",
                    color=MINT,
                )
                feedback.addWidget(b)
                l.addWidget(
                    text(
                        t(
                            "Runs once while PM is open. Your draft stays here.",
                            "Выполнится один раз, пока PM открыт. Черновик останется здесь.",
                        ),
                        12,
                        SOFT,
                        wrap=True,
                    )
                )
        if notice and detail.get("partial_reply"):
            hint = t("Partial reply", "Часть ответа")
            feedback.addWidget(
                button(
                    "file",
                    hint,
                    lambda: report(self, hint, detail["partial_reply"]),
                    label=" " + hint,
                    style="compact",
                )
            )
        if detail.get("agent_run") or detail.get("work_log"):
            title = t("Activity", "Ход работы")
            feedback.addWidget(
                button(
                    "clock",
                    title,
                    lambda: self.host.receipt(chat.id, self, detail, row["status"]),
                    label="  " + title,
                    style="compact",
                    size=27,
                    pixels=14,
                )
            )
        feedback.addStretch()
        l.addLayout(feedback)
        if detail.get("agent_run"):
            self.host.change_card(chat.id, l, detail["agent_run"], self)
        self.thread.addWidget(holder)

    def response_menu(self, key, row, b):
        menu = QMenu(self)
        response_actions(menu,self,key,row)
        if row["role"] == "assistant":
            active = bool(self.host.reader and self.host.reader.busy)
            action(
                menu,
                "stop" if active else "audio",
                t("Stop reading", "Остановить чтение") if active else t("Read aloud", "Прочитать вслух"),
                lambda: self.host.read_aloud(self, row["text"]),
            )
        action(
            menu,
            "save",
            t("Save as Markdown…", "Сохранить в Markdown…"),
            lambda: self.host.save_text(self, row["text"]),
        )
        action(
            menu,
            "handoff",
            t("Hand off to a chat…", "Передать в чат…"),
            lambda: self.host.handoff(key, self, row["text"]),
        )
        action(
            menu,
            "memory",
            t("Save to memory…", "Сохранить в память…"),
            lambda: self.host.memory(key, self, row["text"]),
        )
        action(menu, "tasks", t("Task history…", "Журнал задач…"), lambda: self.journal(row["turn"]))
        action(
            menu,
            "clock",
            t("Task details", "Детали задачи"),
            lambda: self.host.receipt(key, self, json.loads(row["detail"]), row["status"]),
        )
        if row["role"] == "notice":
            msg = next(
                (
                    m["text"]
                    for m in self.store.messages(key)
                    if m["turn"] == row["turn"] and m["role"] == "user"
                ),
                "",
            )
            action(
                menu,
                "new",
                t("Copy request to a draft", "Перенести запрос в черновик"),
                lambda: self.host.insert(key, msg),
            )
        pop(b, menu)

    def show_example(self):
        if self.findbar.active is not None:
            self.findbar.exit()
        if self.example is None:
            try:
                document = InlineDocument.example(t("en", "ru"))
            except (OSError, UnicodeError):
                report(self, t("Interactive demo", "Интерактив"), t("Example unavailable", "Пример недоступен"))
                return
            rows = self.store.messages(self.key, 1)
            self.example_seq = rows[-1]["seq"] if rows else None
            self.example = InlineCard(document, self.view, self.dismiss_example)
            self.last_rows = None
            self.refresh(self.key)
        QTimer.singleShot(0, self, self.bottom)

    def dismiss_example(self, *, refresh=True):
        if self.example is not None:
            self.thread.removeWidget(self.example)
            self.example.release()
            self.example.hide()
            self.example.deleteLater()
            self.example = None
            if refresh:
                self.last_rows = None
                self.refresh(self.key)

    def plus_menu(self):
        menu = QMenu(self)
        key = self.key
        action(
            menu, "paperclip", t("Attach files…", "Прикрепить файлы…"), lambda: self.host.attach(key, self)
        )
        action(
            menu,
            "clock",
            t("Previous attachments…", "Прошлые вложения…"),
            lambda: self.host.attachment_library(key, self),
        )
        action(
            menu,
            "image",
            t("Paste image", "Вставить изображение"),
            lambda: self.host.attach_paste(key, self, QApplication.clipboard().image()),
            enabled=not QApplication.clipboard().image().isNull(),
        )
        action(menu, "video", t("Videos…", "Видео…"), lambda: video_view.choose(self.host, key, self),
               enabled=key not in self.tasks.running and key not in self.tasks.importing_videos)
        action(menu, "play", t("Show Me · record or trim…", "Show Me · запись или фрагмент…"), lambda: self.host.media(key, self))
        action(menu, "video", t("Media Studio…", "Медиастудия…"), lambda: self.host.studio.open(self, key))
        action(menu, "wave", t("Interactive demo", "Интерактив"), self.show_example)
        chat = self.store.chat(key)
        if chat.model.provider == "api":
            action(menu, "browser",
                   t("Disable web search", "Отключить поиск в сети") if self.tasks.web_sessions.get(key) == chat.model
                   else t("Enable web search · Bing", "Включить поиск в сети · Bing"),
                   self.toggle_web, enabled=key not in self.tasks.running)
        menu.addSeparator()
        action(
            menu,
            "folder",
            t("Project folder…", "Папка проекта…"),
            self.choose_project,
            enabled=key not in self.tasks.running,
        )
        action(menu, "memory", t("Project memory", "Память проекта"), lambda: self.host.memory(key, self))
        action(
            menu,
            "library",
            t("Skills and commands", "Навыки и команды"),
            lambda: self.host.library(key, self),
        )
        action(
            menu,
            "check",
            t("Completion criteria…", "Критерии готовности…"),
            self.criteria,
            enabled=key not in self.tasks.running,
        )
        action(menu, "tasks", t("Task history…", "Журнал задач…"), self.journal)
        if self.micro:
            action(menu, "shield", t("Access…", "Доступ…"), self.full_menu)
        action(
            menu,
            "audio",
            t("Voice conversation", "Голосовой режим"),
            lambda: self.host.voice_for(key, self),
            color=MINT,
        )
        self.host.reply_sound_action(menu)
        pop(self.plus, menu)

    def journal(self, turn=None):
        from windows.journal import Journal

        d = Journal(self.host, self.key, self, turn)
        d.show()
        return d

    def criteria(self):
        from windows.journal import edit_plan

        return edit_plan(self.host, self.key, self)

    def choose_project(self):
        self.host.choose_project(self)

    def open_flow(self):
        dialog = FlowSheet(self)
        dialog.show()

    def enqueue(self):
        self.host.stop_dictation(self)
        guarded(self,lambda:self.tasks.flow.enqueue(self.key,self.input.toPlainText()))

    def toggle_web(self):
        key = self.key
        chat = self.store.chat(key)
        if chat.model.provider != "api" or key in self.tasks.running:
            return
        if self.tasks.web_sessions.get(key) == chat.model:
            self.tasks.web_sessions.pop(key, None)
        else:
            self.tasks.web_sessions[key] = chat.model
        self.host.chat_changed(key)
        self.controls(chat)

    def full_menu(self):
        if self.store.chat(self.key).model.provider == "api":
            return self.toggle_web()
        access_menu(self)

    def model_menu(self):
        self.host.model_picker(self.key, self)

    def input_changed(self):
        if self.binding or not self.key:
            return
        self.host.stop_dictation(self)
        value = self.input.toPlainText()
        self.store.update(self.key, draft=value)
        self.send_state(self.store.chat(self.key))
        self.host.draft_changed(self)

    def chips(self, chat):
        clear(self.plan)
        plan = self.store.get("plan." + chat.id) or {}
        if plan.get("criteria"):
            title = t("Criteria", "Критерии") + " · " + str(len(plan["criteria"]))
            self.plan.addWidget(
                button("check", title, self.criteria, label=" " + title, style="tag", size=25, pixels=13)
            )
        if plan.get("continuation"):

            def unlink():
                value = self.store.get("plan." + chat.id) or {}
                value.pop("continuation", None)
                self.store.set("plan." + chat.id, value)
                self.host.chat_changed(chat.id)

            title = t("Continuation", "Продолжение")
            self.plan.addWidget(
                button("close", title, unlink, label=" " + title, style="tag", size=25, pixels=13)
            )
        if self.plan.count():
            self.plan.addStretch()
        clear(self.videos)
        if chat.id in self.tasks.importing_videos:
            self.videos.addWidget(text(t("Checking videos locally…", "Проверяю видео на компьютере…"), 12, SOFT))
        if movies := video_files.specs(chat.attachments):
            self.videos.addWidget(video_view.strip(self, movies, editing=True))
        clear(self.attachments)
        other = [(i, item) for i, item in enumerate(chat.attachments) if item["kind"] != "videos"]
        for i, item in other[: 1 if self.compact else 3]:
            if item["kind"] == "images":
                from windows.pictures import draft

                self.attachments.addWidget(draft(self.host, self, item, lambda i=i: self.remove(i)))
                continue
            name = item.get("name") or Path(item["spec"].get("path", "")).name
            short = self.fontMetrics().elidedText(name, Qt.ElideMiddle, 105)
            self.attachments.addWidget(
                button(
                    "close",
                    t("Remove ", "Убрать ") + name,
                    lambda i=i: self.remove(i),
                    label=" " + short,
                    style="tag",
                    size=25,
                    pixels=13,
                )
            )
        if len(other) > (1 if self.compact else 3):
            self.attachments.addWidget(
                button("more", t("All attachments", "Все вложения"), self.all_chips, size=25)
            )
        if other:
            self.attachments.addStretch()

    def all_chips(self):
        menu = QMenu(self)
        for i, item in enumerate(self.store.chat(self.key).attachments):
            action(menu, "close", item.get("name", str(i + 1)), lambda i=i: self.remove(i))
        pop(self.plus, menu)

    def remove(self, i):
        rows = self.store.chat(self.key).attachments
        if i < len(rows):
            rows.pop(i)
            self.store.update(self.key, attachments=rows)
            self.host.chat_changed(self.key)

    def controls(self, chat):
        full = chat.full
        api = chat.model.provider == "api"
        web = api and self.tasks.web_sessions.get(chat.id) == chat.model
        self.access.setVisible(api or not self.micro)
        self.access.setObjectName("access" if full else "compact")
        self.access.setIcon(icon("shield", GOLD if full else SOFT))
        value = mode_title(self.tasks.flow.mode(chat))
        self.access.setText("" if self.compact else " " + value + "  ⌃")
        self.access.setToolTip(t("Choose access", "Выбрать доступ") + "\n" + value)
        if api:
            self.access.setIcon(icon("browser", MINT if web else SOFT))
            value = t("Web on", "Сеть вкл.") if web else t("Web", "Поиск")
            self.access.setText("" if self.compact or self.micro else " " + value)
            self.access.setToolTip(value + "\n" + t(
                "Bing search and public pages for this chat until restart. Requires function calling. No browser cookies.",
                "Поиск Bing и публичные страницы в этом чате до перезапуска. Нужна поддержка вызова функций. Без файлов cookie."))
            self.access.setAccessibleName(value)
        if self.compact or self.micro:
            self.access.setFixedWidth(30)
        else:
            self.access.setFixedWidth(self.access.fontMetrics().horizontalAdvance(self.access.text()) + 38)
        self.access.style().polish(self.access)
        ms = chat.model
        value = label(ms)
        if ms.provider == "acp":
            label_ = self.host.store.get("acp_connections", {}).get(ms.connection, {}).get("name", "ACP")
            value = label_ + (" · " + ms.model if ms.model else "")
        if ms.effort:
            value += " · " + effort_name(ms.effort)
        provider = provider_name(ms.provider)
        summary = provider if value == provider else provider + "  ·  " + value
        title = t("Model and effort", "Модель и усилие")
        self.models.setToolTip(title + "\n" + summary)
        self.models.setAccessibleName(title + " · " + summary)
        self.model_caption = value
        self.fit_model_caption()
        idle = chat.id not in self.tasks.running and chat.id not in self.tasks.flow.maintenance
        self.models.setEnabled(idle)
        self.access.setEnabled(idle)
        self.send_state(chat)

    def fit_model_caption(self):
        used = 175 + (0 if self.access.isHidden() else self.access.width())
        maximum = max(44, min(198 if self.compact else 350, self.content.width() - used))
        value = self.model_caption
        if maximum < 82:
            if value == "ChatGPT":
                value = "GPT"
            caption = self.models.fontMetrics().elidedText(value, Qt.ElideMiddle, maximum - 16) + " ⌃"
        else:
            caption = "  " + self.models.fontMetrics().elidedText(value, Qt.ElideMiddle, maximum - 26) + "  ⌃"
        self.models.setText(caption.replace("&", "&&"))

    def send_state(self, chat):
        run = self.tasks.running.get(self.key)
        flow_controls(self,chat,run)
        filled = bool(chat.draft.strip() or chat.attachments)
        is_stop = bool(self.key in self.tasks.importing_videos or run and (not filled or run.video_stop and not run.sent))
        title = (
            t("Stop", "Стоп")
            if is_stop
            else (t("Send correction", "Отправить уточнение") if run else t("Send", "Отправить"))
        )
        self.submit.setIcon(icon("stop" if is_stop else "send", INK, 20))
        self.submit.setToolTip(title)
        self.submit.setAccessibleName(title)
        self.submit.setEnabled(bool(self.key not in self.tasks.flow.maintenance and (filled or is_stop) and not (run and (run.stopping or run.done))))
        self.input.setPlaceholderText(
            t("Add a correction…", "Дополнить задачу…")
            if run
            else t("Message Proto-Mind…", "Сообщение Proto-Mind…")
        )

    def send_or_stop(self):
        chat = self.store.chat(self.key)
        if cancel := self.tasks.importing_videos.get(self.key):
            cancel.set()
            return
        run = self.tasks.running.get(self.key)
        if run and ((not chat.draft.strip() and not chat.attachments) or run.video_stop and not run.sent):
            self.tasks.stop(self.key)
        else:
            self.send()

    def send(self, *, detect_schedule=True):
        self.host.stop_dictation(self)
        key = self.key
        chat = self.store.chat(key)
        message = chat.draft.strip()
        if not message and not chat.attachments:
            return
        if not message:
            message = (t("Analyze the videos and highlight key moments with timestamps.",
                         "Разбери видео. Отметь важные моменты с таймкодами.")
                       if video_files.specs(chat.attachments)
                       else t("Review the attached files.", "Изучи приложенные файлы."))
        try:
            if key in self.tasks.running:
                self.tasks.steer(key, message)
            else:
                approved = False
                if (detect_schedule and not chat.attachments and getattr(self.host, "automations", None)
                        and self.host.automations.propose(key, message, self)):
                    return
                if message.startswith("/"):
                    meta = describe_input(message)
                    if meta.get("requires_confirmation"):
                        approved = ask(self, t("Run this command?", "Выполнить команду?"), message)
                        if not approved or chat != self.store.chat(key):
                            return
                elif not self.host.ready(key, self):
                    return
                if self.store.chat(key) != chat:
                    return
                self.tasks.start(key, message, approved=approved, use_plan=True)
            self.bottom()
        except (ValueError, OSError, RuntimeError) as exc:
            self.host.toast(str(exc), self)
