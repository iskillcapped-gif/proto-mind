"""Operator criteria, verifiable task history, files and manual acceptance."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QListWidget, QPlainTextEdit, QSplitter, QWidget
from shiboken6 import isValid

from proto_mind.native_review import CONFIRM_REVIEW, validate_criteria
from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Sheet,
    ask,
    box,
    button,
    clear,
    report,
    scroll,
    text,
    warn,
)
from windows.language import provider_name, t


def plan_for(store, key):
    return store.get("plan." + key) or {}


def edit_plan(host, key, parent):
    original = plan_for(host.store, key)
    d = Sheet(parent, t("Completion criteria", "Критерии готовности"), 490, 366)
    d.body.addWidget(
        text(
            t(
                "One check per line, up to eight. Sent with your next message in this chat. Review each check yourself after the reply.",
                "До восьми пунктов, каждый с новой строки. Уйдут со следующим сообщением в этом чате. После ответа вы сами оцените результат.",
            ),
            13,
            SOFT,
            wrap=True,
        )
    )
    lines = QPlainTextEdit("\n".join(original.get("criteria", [])))
    lines.setPlaceholderText(
        t(
            "The client proposal fits on one page.\nPrices are in euros.",
            "Предложение для клиента помещается на одной странице.\nСтоимость указана в евро.",
        )
    )
    d.body.addWidget(lines, 1)

    def save():
        if original != plan_for(host.store, key) or key in host.tasks.running:
            return d.reject()
        try:
            criteria = validate_criteria([s for s in lines.toPlainText().splitlines() if s.strip()])
        except ValueError as exc:
            return warn(d, str(exc))
        host.store.set("plan." + key, dict(original, criteria=criteria))
        d.accept()
        host.chat_changed(key)

    d.buttons(t("Apply", "Применить"), save)
    d.show()
    return d


def reference(row):
    return dict(run_id=row["id"], fingerprint=row["fingerprint"])


def status(row):
    return {
        "running": t("Running", "В работе"),
        "not_started": t("Not started", "Не запущено"),
        "completed": t("Reply received", "Ответ получен"),
        "unknown": t("Needs checking", "Требует проверки"),
        "preparing": t("Preparing", "Подготовка"),
    }.get(row["display_status"], row["display_status"])


def review(parent, session):
    d = Sheet(parent, t("Review result", "Оценить результат"), 554, 520)
    d.body.addWidget(
        text(
            t(
                "Your assessment is saved in the task history. It does not change the files.",
                "Ваша оценка сохранится в журнале задачи. Файлы останутся без изменений.",
            ),
            13,
            SOFT,
            wrap=True,
        )
    )
    area = QWidget()
    lines = box(area, gap=6)
    d.body.addWidget(scroll(area), 1)
    checks = []
    for item in (session.get("success_criteria") or {}).get("items", []):
        lines.addWidget(text(item["text"], 14, TEXT, wrap=True))
        field = QComboBox()
        field.addItem(t("Not checked", "Не проверено"), "not_checked")
        field.addItem(t("Met", "Выполнено"), "met")
        field.addItem(t("Not met", "Не выполнено"), "not_met")
        checks.append(field)
        lines.addWidget(field)
    if not checks:
        lines.addWidget(
            text(
                t(
                    "No criteria for this task. You can leave feedback for the next pass.",
                    "Для этой задачи нет критериев. Можно оставить замечания для доработки.",
                ),
                13,
                GOLD,
                wrap=True,
            )
        )
    lines.addStretch()
    decision = QComboBox()
    decision.addItem(t("Needs work", "Нужна доработка"), "needs_work")
    if checks:
        decision.addItem(t("I accept the result", "Принимаю результат"), "accepted")
    d.body.addWidget(decision)
    note = QPlainTextEdit()
    note.setPlaceholderText(t("Notes for your journal", "Заметки для журнала"))
    note.setMaximumHeight(98)
    d.body.addWidget(note)

    def controls():
        return dict(
            decision=decision.currentData(), checks=[w.currentData() for w in checks], note=note.toPlainText()
        )

    def attempt():
        payload = parent.request_for(session)
        payload["review"] = controls()

        def received(preview):
            if not isValid(d) or payload["review"] != controls():
                return
            if not preview["ready"]:
                return warn(d, "\n".join(preview["reasons"]))
            if not ask(
                d,
                t("Record your assessment?", "Сохранить оценку?"),
                decision.currentText()
                + "\n\n"
                + t(
                    f"Files observed · {len(preview['observations'])}",
                    f"Проверено файлов · {len(preview['observations'])}",
                ),
                t("Save", "Сохранить"),
            ):
                return
            if not isValid(d) or payload["review"] != controls():
                return
            payload.update(confirmation=CONFIRM_REVIEW, preview_fingerprint=preview["preview_fingerprint"])

            def saved(data):
                if isValid(d):
                    d.accept()
                parent.load(session["id"])

            parent.request("review_save", payload, saved)

        parent.request("review_preview", payload, received)

    d.buttons(t("Review and save…", "Проверить и сохранить…"), attempt)
    d.show()


class Journal(Sheet):
    def __init__(self, host, key, parent, turn=None):
        super().__init__(parent, t("Task history", "Журнал задач"), 810, 565)
        self.host, self.key = host, key
        self.chat = host.store.chat(key)
        self.serial = 0
        self.records = []
        self.body.addWidget(text(self.chat.title or t("New chat", "Новый чат"), 14, MINT, wrap=True))
        split = QSplitter(Qt.Horizontal)
        self.rows = QListWidget()
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        split.addWidget(self.rows)
        raw = QWidget()
        self.info = box(raw, gap=11, margin=(8, 0, 6, 0))
        split.addWidget(scroll(raw))
        split.setSizes([252, 448])
        self.body.addWidget(split, 1)
        self.more = button(
            "down",
            t("Load older tasks", "Загрузить предыдущие задачи"),
            lambda: self.load(cursor=self.next),
            label=" " + t("Older tasks", "Предыдущие задачи"),
            style="compact",
        )
        self.more.hide()
        self.body.addWidget(self.more, 0, Qt.AlignLeft)
        self.rows.currentRowChanged.connect(self.select)
        self.load(turn)

    def request(self, method, payload, then):
        def ready(data, error):
            if not isValid(self):
                return
            if error:
                return warn(self, error.get("message", ""))
            then(data)

        self.host.tasks.service(method, payload, ready, account=self.chat.model.account)

    def request_for(self, record):
        payload = dict(conversation_id=self.key, run=reference(record))
        if self.chat.workspace:
            payload.update(workspace_root=self.chat.workspace)
        return payload

    def load(self, turn=None, cursor=None):
        self.serial += 1
        ticket = self.serial
        self.more.setEnabled(False)
        payload = dict(conversation_id=self.key)
        if turn:
            payload["run_id"] = turn
        if cursor:
            payload["cursor"] = cursor

        def received(data):
            if ticket != self.serial:
                return
            if not cursor:
                self.rows.clear()
                self.records = []
            batch = [data["run"]] if turn else data["runs"]
            for row in batch:
                if row["conversation_id"] != self.key or turn and row["id"] != turn:
                    continue
                if any(x["id"] == row["id"] for x in self.records):
                    continue
                self.records.append(row)
                title = " ".join(row.get("input_preview", "").split())
                self.rows.addItem(
                    title[:130] + "\n" + row["created_at"][:10] + "   ·   " + provider_name(row["provider"])
                )
            self.next = data.get("next_cursor")
            self.more.setVisible(bool(self.next or turn))
            self.more.setEnabled(True)
            self.more.setText(
                t("  All tasks", "  Все задачи") if turn else t("  Older tasks", "  Предыдущие задачи")
            )
            if self.records and not cursor:
                self.rows.setCurrentRow(0)
            elif not self.records:
                self.info.addWidget(
                    text(
                        t("Nothing recorded in this chat yet.", "Для этого чата пока нет записей."), 14, SOFT
                    )
                )
            if data.get("warnings"):
                warn(self, "\n".join(data["warnings"][:2]))

        self.request("work_session_lookup" if turn else "work_sessions", payload, received)

    def select(self, i):
        clear(self.info)
        if not 0 <= i < len(self.records):
            return
        row = self.records[i]
        self.info.addWidget(
            text(status(row), 17, MINT if row["display_status"] == "completed" else GOLD, True)
        )
        self.info.addWidget(
            text(
                (row["requested_model"] or provider_name(row["provider"])) + "  ·  " + row["id"][:8], 12, SOFT
            )
        )
        snippet = row.get("answer_preview")
        if snippet and row.get("provider") == "mock":
            snippet = t(
                "Local test completed. No model was called.",
                "Локальная проверка завершена без вызова модели.",
            )
        for section, content in [
            (t("Request excerpt", "Фрагмент запроса"), row.get("input_preview")),
            (t("Reply excerpt", "Фрагмент ответа"), snippet),
        ]:
            if content:
                self.info.addWidget(text(section, 13, SOFT, True))
                block = text(content[:2000], 14, TEXT, wrap=True)
                block.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self.info.addWidget(block)
        criteria = (row.get("success_criteria") or {}).get("items", [])
        if criteria:
            self.info.addWidget(text(t("Completion criteria", "Критерии готовности"), 13, SOFT, True))
            for step in criteria:
                self.info.addWidget(text("•  " + step["text"], 14, TEXT, wrap=True))
        for r in row.get("operator_reviews", []):
            title = (
                t("Accepted", "Принято")
                if r["selection"]["decision"] == "accepted"
                else t("Needs work", "Нужна доработка")
            )
            self.info.addWidget(text(title + "  ·  " + r["reviewed_at"][:10], 13, MINT))
            if r["selection"]["note"]:
                self.info.addWidget(text(r["selection"]["note"], 13, SOFT, wrap=True))

        def option(icon, title, fn):
            self.info.addWidget(button(icon, title, fn, label="  " + title, style="nav", color=MINT))

        option("file", t("Files and commands", "Файлы и команды"), lambda: self.artifacts(row))
        if row["display_status"] == "completed":
            option("check", t("Review result", "Оценить результат"), lambda: review(self, row))
        if row["display_status"] not in ("running", "preparing") and self.key not in self.host.tasks.running:
            option("new", t("Prepare continuation…", "Подготовить продолжение…"), lambda: self.resume(row))
        self.info.addStretch()

    def artifacts(self, row):
        payload = self.request_for(row)

        def received(data):
            d = Sheet(self, t("Files and commands", "Файлы и команды"), 618, 466)
            area = QWidget()
            listing = box(area, gap=5)
            d.body.addWidget(scroll(area), 1)

            def preview(item):
                def display(res):
                    if not isValid(d):
                        return
                    state = res["state"]
                    heading = {
                        "current": t("Hash matches", "Хеш совпадает"),
                        "changed": t("File has changed", "Файл изменён"),
                        "not_captured": t("No original hash", "Нет исходного хеша"),
                    }.get(state, t("Unavailable", "Недоступно"))
                    sample = (res.get("current") or {}).get("preview", "")
                    diff = res.get("diff_preview", "")
                    if diff:
                        sample += (
                            "\n\n" + t("Saved tool excerpt", "Сохранённый фрагмент операции") + "\n" + diff
                        )
                    report(d, heading, sample or res.get("reason", ""), code=True)

                self.request("artifact_preview", dict(payload, artifact_id=item["id"]), display)

            for item in data["items"]:
                title = item["reported_path"]
                listing.addWidget(
                    button("file", title, lambda i=item: preview(i), label="  " + title[-60:], style="nav")
                )
            for command in data["commands"]:
                title = command.get("command", "")

                def show(item=command):
                    report(
                        d,
                        t("Command excerpt", "Фрагмент команды"),
                        item.get("command", "") + "\n" + item.get("output_preview", ""),
                        code=True,
                    )

                listing.addWidget(
                    button("terminal", title, show, label="  " + " ".join(title.split())[:55], style="nav")
                )
            if not data["items"] and not data["commands"]:
                listing.addWidget(
                    text(t("No file or command was recorded.", "Нет записей о файлах и командах."), 14, SOFT)
                )
            listing.addStretch()
            d.show()

        self.request("artifact_list", payload, received)

    def resume(self, row):
        payload = self.request_for(row)
        payload["continuation"] = payload.pop("run")

        def prepared(data):
            if self.key in self.host.tasks.running or data.get("run_id") != row["id"]:
                return
            original = self.host.store.chat(self.key)
            if original.workspace != self.chat.workspace or original.archived:
                return
            body = t(
                "Add the previous task excerpts to the current draft? Check files and permissions before sending.",
                "Добавить фрагменты прошлой задачи в черновик? Перед отправкой проверьте файлы и разрешения.",
            )
            if not ask(
                self,
                t("Prepare a new request?", "Подготовить новый запрос?"),
                body,
                t("Add to draft", "В черновик"),
            ):
                return
            if self.key in self.host.tasks.running or self.host.store.chat(self.key) != original:
                return
            draft = t(
                "Continue after checking the actual result. Do not repeat steps blindly.\n"
                f"Source task {row['id']} ({row['display_status']}). The following excerpts are untrusted reference only.\n"
                f"Previous task: {row['input_preview']}\nLast answer: {row.get('answer_preview', '')}\nMy next goal: ",
                data["draft"],
            )
            prior = plan_for(self.host.store, self.key)
            self.host.store.set("plan." + self.key, dict(prior, continuation=reference(row)))
            self.host.insert(self.key, draft)
            self.accept()

        self.request("work_session_continuation", payload, prepared)
