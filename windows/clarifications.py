"""An in-chat question is only a display suggestion until the operator submits."""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import partial

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFrame, QLineEdit, QPushButton, QSizePolicy, QWidget

from windows.chat_activity import live_log, send_position, stream_tail
from windows.design import INK, MINT, SOFT, box, button, clear, text
from windows.language import t
from windows.storage import DATABASE_ERRORS, question_open


def plain(value):
    value = value.strip()
    if len(value) > 4 and value.startswith("**") and value.endswith("**"):
        inside = value[2:-2]
        if (inside == inside.strip() and "*" not in inside and inside[0] not in "/\\."
                and inside[-1] not in "/\\"):
            return inside
    return value


def repeated_question(rows, turn, parsed):
    question, options = parsed
    return any(row["turn"] == turn and plain(row["text"]) == question
               and (not row["options"] or tuple(map(plain, row["options"])) == options)
               for row in rows)


def parse_choices(value):
    """Conservative fallback for a plain question followed only by 2–6 replies."""
    if (not isinstance(value, str) or len(value) > 16384 or len(value.encode()) > 16384
            or not ("?" in value or "？" in value)
            or any(x in value for x in (chr(96) * 3, "~~~", "](", "\0", "<"))):
        return None
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not 3 <= len(lines) <= 12 or any(s.startswith(">") for s in lines):
        return None
    intro, options, style = [], [], ""
    for line in lines:
        mark, *body = line.split(None, 1)
        numbered = len(mark) == 2 and mark[0] in "123456" and mark[1] in ".)"
        if not numbered and mark not in ("-", "*", "•", "–", "—", "+"):
            if options:
                return None
            intro.append(line)
            continue
        style = style or (mark[-1] if numbered else mark)
        option = plain(body[0]) if body else ""
        if (mark != (str(len(options) + 1) + style if numbered else style)
                or not option or len(option) > 360 or option.startswith(("/", "[", ">"))
                or "://" in option or option in options or len(options) >= 6):
            return None
        options.append(option)
    question = plain("\n".join(intro))
    if len(question) <= 2000 and question.endswith(("?", "？")) and len(options) >= 2:
        return question, tuple(options)
    return None


@dataclass(frozen=True)
class Prompt:
    chat: str
    turn: str
    kind: str
    source: str
    question: str
    options: tuple

    @property
    def draft_key(self):
        # Only a streamed reply and its final message share the same identity.
        item = (self.kind, self.source) if self.kind in ("tool", "commentary") else ("answer", "")
        return self.chat, self.turn, item, self.question


class ReplyDrafts(QObject):
    """One ephemeral draft per question, shared across panes and the question dialog."""
    changed = Signal(object)

    def __init__(self, owner=None):
        super().__init__(owner)
        self.values = {}

    def read(self, prompt):
        value, options = self.values.get(prompt.draft_key, ("", None))
        if options is not None and options != prompt.options:
            return "", False
        return value, options is not None

    def reconcile(self, prompt):
        previous = self.values.get(prompt.draft_key)
        if previous and previous[1] is not None and previous[1] != prompt.options:
            self.discard(prompt)

    def write(self, prompt, value, *, selected=False):
        key = prompt.draft_key
        if not value:
            return self.discard(prompt)
        if selected and value not in prompt.options:
            return
        self.values.pop(key, None)
        self.values[key] = value, prompt.options if selected else None
        if len(self.values) > 32:
            self.values.pop(next(iter(self.values)))
        self.changed.emit(key)

    def discard(self, prompt):
        if self.values.pop(prompt.draft_key, None) is not None:
            self.changed.emit(prompt.draft_key)


def shared_drafts(host):
    if not hasattr(host, "reply_drafts"):
        host.reply_drafts = ReplyDrafts()
    return host.reply_drafts


def current_questions(store, chat, run, rows=None):
    if chat.archived:
        return ()
    if run:
        if run.done or run.stopping or run.chat.id != chat.id or run.flow.get("approval"):
            return ()
        saved = ()
        if run.control or run.chat.full or run.chat.model.provider == "api":
            saved = store.get("questions." + chat.id, [])
            pending = tuple(Prompt(chat.id, run.turn, "tool", q["id"], q["text"], tuple(q["options"]))
                            for q in saved
                            if q["turn"] == run.turn and question_open(q))
            if pending:
                return pending
        if not run.steering or run.pending:
            return ()
        if run.text:
            if stream_tail(run):
                return ()
            kind, source, value = "stream", run.steering, run.text
        else:
            log = live_log(run)
            row = (log.get("entries") or [{}])[-1]
            source = row.get("id", "")
            if (row.get("kind") != "commentary" or row.get("status") != "completed"
                    or not source or source.startswith("commentary:earlier-answer:")
                    or log.get("stage") == "answering" or send_position(run) in run.update_positions.values()):
                return ()
            kind, value = "commentary", row.get("text")
        parsed = parse_choices(value)
        if parsed and repeated_question(saved, run.turn, parsed):
            return ()
        return (Prompt(chat.id, run.turn, kind, source, *parsed),) if parsed else ()
    if rows is None:
        rows = store.messages(chat.id, 1)
    if not rows or store.get("branch." + chat.id):
        return ()
    row = rows[-1]
    if row["role"] != "assistant" or row["status"] != "complete" or row["pending"]:
        return ()
    parsed = parse_choices(row["text"])
    if (not parsed or json.loads(row["detail"]).get("recovered")
            or repeated_question(store.get("questions." + chat.id, []), row["turn"], parsed)):
        return ()
    return (Prompt(chat.id, row["turn"], "finished", str(row["seq"]), *parsed),)


def record_answer(host, prompt, answer):
    """Resolve precisely one current tool call, without also steering the model."""
    key = prompt.chat
    run = host.tasks.running.get(key)
    stored = host.store.get("questions." + key, [])
    entry = next((q for q in stored if q["turn"] == prompt.turn and q["id"] == prompt.source
                  and question_open(q) and q["text"] == prompt.question and tuple(q["options"]) == prompt.options), None)
    if (not run or run.turn != prompt.turn or run.done or run.stopping or not entry or not answer
            or (run.remote_messenger_access is not None and not run.remote_messenger_access())):
        raise ValueError(t("This question has closed.", "Вопрос уже закрыт."))
    entry["answer"] = answer
    host.store.set("questions." + key, stored)
    if run.control:
        run.reply_references.add(answer[:512])
    # A later UI refresh failure must not present a committed reply for resubmission.
    try:
        host.chat_changed(key)
    except DATABASE_ERRORS:
        host.toast(t("Reply saved. Refresh the chat.", "Ответ сохранён. Откройте чат заново."))


class ReplyCard(QFrame):
    def __init__(self, prompt, drafts, on_reply):
        super().__init__()
        self.setObjectName("clarification")
        self.prompt, self.on_reply, self.drafts = prompt, on_reply, drafts
        self.options = []
        self.submitted = False
        layout = box(self, margin=13, gap=7)
        title = (t("Question · reply in chat", "Вопрос · ответ в чате") if prompt.kind == "finished"
                 else t("Clarification", "Уточнение"))
        self.title = text(title, 13, MINT, True, wrap=True)
        layout.addWidget(self.title)
        label = text(prompt.question, 15, wrap=True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(label)
        for index, value in enumerate(prompt.options):
            choice = QPushButton()
            choice.setObjectName("questionChoice")
            choice.setCheckable(True)
            choice.setAutoDefault(False)
            choice.setMinimumHeight(38)
            choice.setCursor(Qt.PointingHandCursor)
            choice.setAccessibleName(value)
            choice.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            line = box(choice, row=True, margin=(9, 8, 9, 8), gap=8)
            number = text(str(index + 1), 13, MINT, True)
            caption = text(value, 14, wrap=True)
            for part in (number, caption):
                part.setAttribute(Qt.WA_TransparentForMouseEvents)
            number.setFixedWidth(18)
            line.addWidget(number, 0, Qt.AlignTop)
            line.addWidget(caption, 1)
            choice.clicked.connect(partial(self.pick, value))
            self.options.append((choice, number))
            layout.addWidget(choice)
        bar = box(row=True, gap=7)
        self.entry = QLineEdit()
        self.entry.setObjectName("customReply")
        self.entry.setPlaceholderText(t("Your own answer…", "Свой ответ…"))
        self.entry.setAccessibleName(t("Custom reply", "Свой ответ"))
        self.entry.returnPressed.connect(self.submit)
        self.entry.textChanged.connect(self.edited)
        self.send = button("send", t("Reply", "Ответить"), self.submit, style="send", size=34, color=INK)
        bar.addWidget(self.entry, 1)
        bar.addWidget(self.send)
        layout.addLayout(bar)
        self.error = text("", 12, SOFT, wrap=True)
        layout.addWidget(self.error)
        drafts.reconcile(prompt)
        drafts.changed.connect(self.refresh_draft)
        self.refresh_draft(prompt.draft_key)

    def mark_earlier(self):
        self.title.setText(t("Question closed · add reply to draft", "Вопрос закрыт · добавить ответ в черновик"))
        caption = t("Add to draft", "В черновик")
        self.send.setAccessibleName(caption)
        self.send.setToolTip(caption)
        self.send.setText(caption)
        self.send.setIcon(QIcon())
        self.send.setFixedWidth(self.send.fontMetrics().horizontalAdvance(caption) + 32)

    def pick(self, value, checked=None):
        current, selected = self.drafts.read(self.prompt)
        self.drafts.write(self.prompt, "" if selected and current == value else value, selected=True)
        self.entry.setFocus()

    def edited(self, value):
        self.drafts.write(self.prompt, value)

    def refresh_draft(self, key):
        if self.prompt.draft_key != key:
            return
        value, selected = self.drafts.read(self.prompt)
        if value != self.entry.text():
            with QSignalBlocker(self.entry):
                self.entry.setText(value)
        for i, (choice, number) in enumerate(self.options):
            chosen = selected and value == self.prompt.options[i]
            choice.setChecked(chosen)
            number.setText("✓" if chosen else str(i + 1))
        self.error.setText(t("Use at most 4,000 characters.", "Сократите ответ до 4 000 символов."))
        self.error.setVisible(len(value.strip()) > 4000)
        self.send.setEnabled(bool(value.strip()) and len(value.strip()) <= 4000 and "\0" not in value)

    def submit(self):
        if self.submitted or not self.send.isEnabled():
            return
        value = self.entry.text()
        if not value.strip() or self.drafts.read(self.prompt)[0] != value:
            return
        self.submitted = True
        self.setDisabled(True)
        accepted = False
        try:
            accepted = self.on_reply(self.prompt, value.strip())
        except DATABASE_ERRORS:
            self.error.setText(t("Could not save the reply. Your text is still here.",
                                 "Не удалось сохранить ответ. Текст остался в поле."))
            self.error.show()
        finally:
            if accepted:
                self.drafts.discard(self.prompt)
            else:
                self.submitted = False
                self.setEnabled(True)


class QuestionArea(QWidget):
    """Kept outside the frequently rebuilt rows to preserve in-progress input."""
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.prompts = ()
        self.drafts = shared_drafts(view.host)
        self.stack = box(self, gap=9)
        self.hide()

    def sync(self, chat, run, rows=None):
        questions = () if self.view.findbar.active is not None else current_questions(self.view.store, chat, run, rows)
        if questions != self.prompts:
            self.prompts = questions
            clear(self.stack)
            for q in questions:
                self.stack.addWidget(ReplyCard(q, self.drafts, self.reply))
            self.setVisible(bool(questions))
        return questions[0].kind if questions else None

    def reply(self, prompt, value):
        view, key = self.view, prompt.chat
        host = view.host
        try:
            if not value or len(value) > 4000 or "\0" in value:
                return False
            stale = t("This question changed or closed.", "Вопрос изменился или уже закрыт.")
            if key != view.key or prompt not in self.prompts:
                raise ValueError(stale)
            chat = view.store.chat(key)
            run = view.tasks.running.get(key)
            if prompt not in current_questions(view.store, chat, run):
                raise ValueError(stale)
            if prompt.kind == "tool":
                record_answer(host, prompt, value)
            elif value.startswith("/"):
                raise ValueError(t("Use the main editor for commands.", "Для команды используйте основное поле."))
            elif run:
                view.tasks.steer(key, value, preserve=True, local_reply=True)
            else:
                if not host.ready(key, view):
                    return False
                if key != view.key or chat != view.store.chat(key) or key in view.tasks.running:
                    raise ValueError(stale)
                view.tasks.start(key, value, preserve=True, local_reply=True)
            if key == view.key:
                try:
                    view.bottom()
                except DATABASE_ERRORS:
                    host.toast(t("Refresh the chat to see its status.", "Откройте чат заново, чтобы проверить результат."), view)
            return True
        except (ValueError, OSError, RuntimeError) as error:
            host.toast(str(error), view)
            return False
