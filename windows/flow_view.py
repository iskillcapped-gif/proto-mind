"""Task controls shared by the main and detached chat views."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QMenu, QPlainTextEdit
from shiboken6 import isValid

from windows.design import (
    GOLD,
    MINT,
    SOFT,
    Sheet,
    action,
    ask,
    box,
    button,
    clear,
    line,
    panel,
    pop,
    report,
    scroll,
    text,
    warn,
)
from windows.language import effort_name, t
from windows.task_flow import exhausted, turn_ref


def mode_title(mode):
    return {
        "chat": t("Chat only", "Только чат"),
        "project": t("Project edits", "Работа в проекте"),
        "full_access": t("Full access", "Полный доступ"),
    }[mode]


def guarded(view, callback):
    try:
        return callback()
    except (ValueError, RuntimeError, KeyError, sqlite3.Error, OSError) as exc:
        if isValid(view):
            warn(view, str(exc))


def access_menu(view):
    host, key = view.host, view.key
    chat = host.store.chat(key)
    if chat.model.provider != "codex" or not chat.workspace:
        return host.access(key, view)
    menu = QMenu(view)
    flow = host.tasks.flow
    current = flow.mode(chat)

    def select(mode):
        if view.key != key or host.store.chat(key) != chat or mode == current:
            return
        if mode == "full_access":
            return host.access(key, view)
        if mode == "project" and (
            not host.ready(key, view)
            or not ask(
                view,
                t("Allow project edits?", "Разрешить правки в проекте?"),
                chat.workspace
                + "\n\n"
                + t(
                    "Codex can run commands and edit this project. Network access is off by default. Requests for wider access appear here for a one-time decision. Desktop control is off.",
                    "Codex сможет запускать команды и менять файлы проекта. Сеть по умолчанию отключена. Для расширения доступа потребуется разовое подтверждение. Управление экраном отключено.",
                ),
                t("Allow", "Разрешить"),
            )
        ):
            return
        if view.key == key and host.store.chat(key) == chat:
            flow.project(key, mode == "project")
            host.chat_changed(key)

    for mode, glyph in (("chat", "chats"), ("project", "folder"), ("full_access", "shield")):
        action(
            menu,
            glyph,
            mode_title(mode),
            lambda mode=mode: guarded(view, lambda: select(mode)),
            checked=current == mode,
        )
    pop(view.access, menu)


def response_actions(menu, view, key, row):
    flow = view.tasks.flow
    ref = turn_ref(view.store.chat(key), row)
    if not ref:
        return
    idle = key not in view.tasks.running and key not in flow.maintenance

    def recovered(data, err):
        if not isValid(view):
            return
        if err:
            return warn(view, err["message"])
        if data["status"] != "recovered":
            return warn(
                view,
                t(
                    "No confirmed final text. No new request was sent.",
                    "Подтверждённого ответа нет. Повторной отправки не было.",
                ),
            )
        view.host.chat_changed(key)

    if row["role"] == "notice":
        import json

        if not json.loads(row["detail"]).get("recovered"):
            action(
                menu,
                "refresh",
                t("Look for a saved answer", "Проверить, сохранился ли ответ"),
                lambda: guarded(view, lambda: flow.manage(key, "recover", ref, recovered)),
                enabled=idle,
            )
        return
    if row["role"] != "assistant":
        return

    def branch(isolated):
        if isolated and not ask(
            view,
            t("Create a separate Git checkout?", "Создать отдельную копию Git?"),
            t(
                "Start at the current commit. Uncommitted edits stay in the source folder.",
                "Копия начнётся с текущего коммита. Правки без коммита останутся в исходной папке.",
            ),
        ):
            return
        host = view.host
        sides = [p for p in host.panes[1:] if p.chat is not view]
        target = next((p for p in sides if not p.shown), sides[0])
        original = target.chat.key

        def opened(new, err):
            if not isValid(host):
                return
            if err:
                return warn(host, err["message"])
            if isValid(view) and view.key == key and target.chat.key == original:
                host.open_chat(new, target.index)
            else:
                host.toast(
                    t(
                        "The window changed. Select the branch again.",
                        "Окно сменилось. Выберите ветку снова.",
                    ),
                    host,
                )

        flow.fork(key, ref, isolated, opened)

    action(
        menu,
        "side1",
        t("Continue from here in a side window", "Продолжить отсюда в боковом окне"),
        lambda: guarded(view, lambda: branch(False)),
        enabled=idle,
    )
    if ref.get("workspace_root"):
        action(
            menu,
            "github",
            t("Branch in a separate Git checkout…", "Ветка в отдельной копии Git…"),
            lambda: guarded(view, lambda: branch(True)),
            enabled=idle,
        )


def usage_label(usage):
    if not usage:
        return ""
    count = f"{usage['used']:,}".replace(",", " ")
    if "window" in usage:
        count += f" / {usage['window']:,}".replace(",", " ")
    return count + t(" tokens", " токенов")


def flow_controls(view, chat, run):
    flow = view.tasks.flow
    key = chat.id
    data = run.flow if run else {}
    items = flow.queue(key)
    armed = flow.armed(chat)
    branch = view.store.get("branch." + key)
    goal = flow.goal(chat)
    message = ""
    if key in flow.maintenance:
        message = t("Codex · Working…", "Codex · Выполняется…")
    elif data.get("approval"):
        message = t("Permission requested · Review", "Запрос доступа · Проверить")
    elif branch:
        message = t("Branch · ", "Ветка · ") + mode_title(branch["ref"]["mode"])
    elif data.get("applied") or data.get("rerouted"):
        message = data.get("rerouted") or data["applied"]
    elif items:
        message = (
            t("Up next", "Следом") if armed else t("Queue paused", "Очередь на паузе")
        ) + f" · {len(items)}"
    elif exhausted(goal):
        message = t("Goal budget reached", "Бюджет цели исчерпан")
    elif usage := data.get("usage"):
        message = t("Context · ", "Контекст · ") + usage_label(usage)
    can_queue = bool(
        run
        and not run.stopping
        and not run.done
        and not run.ancestors
        and chat.draft.strip()
        and not chat.draft.lstrip().startswith("/")
        and not chat.attachments
        and not view.store.get("plan." + key)
        and run.mode == flow.mode(chat)
    )
    view.flow_strip.setVisible(bool(message or can_queue))
    view.next_button.setVisible(can_queue)
    view.flow_hint.setVisible(bool(message))
    view.flow_hint.setToolTip(message)
    view.flow_hint.setAccessibleName(message)
    view.flow_hint.setText(
        view.fontMetrics().elidedText(message, Qt.ElideRight, max(55, view.content.width() - 155))
    )
    view.flow_button.setToolTip(
        t("Tasks and context", "Задачи и контекст") + ("\n" + message if message else "")
    )


def _button(title, cb, symbol="", strong=False):
    return button(
        symbol, title, cb, label=(" " if symbol else "") + title, style="primary" if strong else "neutral"
    )


class FlowSheet(Sheet):
    def __init__(self, view):
        super().__init__(view, t("Tasks and context", "Задачи и контекст"), 552, 610)
        self.view, self.key, self.tasks, self.store = view, view.key, view.tasks, view.store
        self.flow = self.tasks.flow
        self.capabilities = set()
        self.rendered = None
        self.question = ""
        self.notice = text("", 13, MINT, wrap=True)
        self.notice.hide()
        self.body.addWidget(self.notice)
        page, self.layout_body = panel(gap=11, margin=(0, 1, 10, 8))
        self.content = scroll(page)
        self.body.addWidget(self.content, 1)
        self.tasks.changed.connect(self.refresh)
        self.tasks.started.connect(self.refresh)
        self.refresh(self.key)
        chat = self.store.chat(self.key)
        if chat.model.provider == "codex":
            self.tasks.service("codex_capabilities", {}, self.features, account=chat.model.account)

    def features(self, data, err):
        if isValid(self):
            if err:
                self.feedback(err["message"])
            else:
                self.capabilities = set(data.get("capabilities", ()))
                self.refresh(self.key)

    def feedback(self, value):
        self.notice.setText(value)
        self.notice.setVisible(bool(value))

    def refresh(self, key):
        if key != self.key or not isValid(self):
            return
        chat, run = self.store.chat(key), self.tasks.running.get(key)
        flow, area = self.flow, self.layout_body
        rows, goal = flow.queue(key), flow.goal(chat)
        data = run.flow if run else {}
        branch = self.store.get("branch." + key)
        maintenance = flow.maintenance.get(key)
        auth = data.get("approval")
        active = (run.turn, bool(run.steering), run.stopping, run.done) if run else None
        signature = (
            self.store.generation(key),
            active,
            repr(rows),
            flow.armed(chat),
            repr(goal),
            repr(branch),
            bool(maintenance),
            chat.model,
            frozenset(self.capabilities),
            tuple(data.get("features", ())),
            tuple(sorted(data.get("pending", set()))),
            data.get("applied"),
            data.get("rerouted"),
            (auth or {}).get("challenge"),
            id(flow.outputs.get(key)),
        )
        if signature == self.rendered:
            if run and data.get("usage") and getattr(self, "usage", None) is not None and isValid(self.usage):
                self.usage.setText(usage_label(data["usage"]))
            return
        self.rendered = signature
        clear(area)
        self.usage = None
        area.addWidget(
            text(
                (chat.title or t("New chat", "Новый чат"))[:68] + "  ·  " + mode_title(flow.mode(chat)),
                13,
                SOFT,
                wrap=True,
            )
        )
        if maintenance:
            area.addWidget(
                _button(
                    t("Stop Codex operation", "Остановить операцию Codex"), lambda: flow.cancel(key), "stop"
                )
            )
        if run and auth and not run.stopping:
            self.approval(run, auth)
        if branch:
            area.addWidget(
                text(
                    t("Branch from ", "Ветка из чата «") + branch["title"][:65] + t("", "»"),
                    15,
                    bold=True,
                    wrap=True,
                )
            )
            area.addWidget(
                text(
                    (
                        t("Separate Git checkout.", "Отдельная копия Git.")
                        if branch["isolated"]
                        else t("The files remain shared.", "Файлы останутся общими.")
                    )
                    + " "
                    + t("Send the first message with access mode ", "Для первого сообщения выберите режим «")
                    + mode_title(branch["ref"]["mode"])
                    + t(".", "»."),
                    13,
                    SOFT,
                    wrap=True,
                )
            )
            if not run and not maintenance:
                area.addWidget(_button(t("Cancel branch", "Отменить ветку"), self.drop_branch, "close"))
        if run and not run.stopping and not run.done and run.steering:
            self.live_actions(run)
        if key in flow.outputs and flow.outputs[key][2] == self.store.generation(key):
            name, value, _ = flow.outputs[key]
            title = (
                t("Separate answer", "Отдельный ответ") if name == "ask" else t("Code review", "Ревью кода")
            )
            area.addWidget(_button(title, lambda: report(self, title, value), "book"))
        if not run and not maintenance and chat.model.provider == "codex" and not branch:
            self.idle_actions(chat, goal)
        area.addWidget(line())
        self.queue_controls(chat, rows)
        area.addStretch()

    def drop_branch(self):
        self.store.set("branch." + self.key, None)
        self.tasks.changed.emit(self.key)

    def queue_controls(self, chat, rows):
        area, flow, key = self.layout_body, self.flow, self.key
        header = box(row=True, gap=8)
        header.addWidget(
            text(t("Up next", "Следом") + ("  ·  " + str(len(rows)) if rows else ""), 16, bold=True)
        )
        header.addStretch()
        area.addLayout(header)
        if not rows:
            area.addWidget(
                text(
                    t(
                        "During a task, Enter sends a correction. Use Up next to start a separate task after this one.",
                        "Во время задачи Enter отправляет уточнение. Нажмите «Следом», чтобы добавить отдельную задачу в очередь.",
                    ),
                    13,
                    SOFT,
                    wrap=True,
                )
            )
            return
        armed = flow.armed(chat)

        def toggle():
            if armed:
                flow.pause(key)
                self.tasks.changed.emit(key)
            elif ask(
                self,
                t("Resume this queue?", "Продолжить очередь?"),
                mode_title(flow.mode(chat))
                + "\n"
                + chat.model.provider
                + " · "
                + (chat.model.model or t("Default", "По умолчанию"))
                + "\n"
                + chat.workspace,
            ):
                guarded(self, lambda: flow.resume(key))

        header.addWidget(_button(t("Pause", "Пауза") if armed else t("Resume", "Продолжить"), toggle))
        for i, row in enumerate(rows):
            line_box = box(row=True, gap=3)
            area.addLayout(line_box)
            line_box.addWidget(text(str(i + 1), 13, SOFT))
            line_box.addWidget(
                text(row["text"][:150] + ("…" if len(row["text"]) > 150 else ""), 14, wrap=True), 1
            )
            for name, label, change in (
                ("up", t("Move up", "Выше"), {"move": -1}),
                ("down", t("Move down", "Ниже"), {"move": 1}),
                ("new", t("Edit", "Изменить"), {}),
                ("close", t("Remove", "Удалить"), {"remove": True}),
            ):
                ctrl = button(
                    name,
                    label,
                    lambda row=row, change=change: guarded(self, lambda: self.change_row(row, change)),
                    size=28,
                    pixels=15,
                )
                if change.get("move"):
                    ctrl.setEnabled(0 <= i + change["move"] < len(rows))
                line_box.addWidget(ctrl)

    def change_row(self, row, change):
        if change:
            return self.flow.edit(self.key, row, **change)
        self.flow.pause(self.key)
        self.tasks.changed.emit(self.key)
        editor = Sheet(self, t("Edit queued task", "Изменить задачу"), 450, 285)
        body = QPlainTextEdit()
        body.setPlainText(row["text"])
        editor.body.addWidget(body)
        editor.body.addWidget(
            text(
                t(
                    "The queue is paused while you edit. Resume when ready.",
                    "Очередь приостановлена. После правки нажмите «Продолжить».",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )

        def save():
            self.flow.edit(self.key, row, text=body.toPlainText())
            editor.accept()

        editor.buttons(t("Save", "Сохранить"), lambda: guarded(editor, save))
        editor.show()

    def approval(self, run, auth):
        area = self.layout_body
        area.addWidget(text(t("One-time access request", "Запрос на разовый доступ"), 16, GOLD, True))
        area.addWidget(
            text(
                auth.get("reason", "")
                or t("Check the operation before allowing it.", "Проверьте действие перед подтверждением."),
                13,
                SOFT,
                wrap=True,
            )
        )
        raw = QPlainTextEdit()
        raw.setObjectName("mono")
        raw.setPlainText(auth["details"])
        raw.setReadOnly(True)
        raw.setFixedHeight(135)
        area.addWidget(raw)
        buttons = box(row=True, gap=9)

        def choose(allow):
            guarded(
                self,
                lambda: self.flow.live(
                    run, "approval", self.live_done, challenge=auth["challenge"], allow=allow
                ),
            )

        for yes, label in ((False, t("Decline", "Отклонить")), (True, t("Allow once", "Разрешить один раз"))):
            ctrl = _button(label, lambda yes=yes: choose(yes))
            ctrl.setEnabled("approval" not in run.flow.get("pending", ()))
            buttons.addWidget(ctrl)
        area.addLayout(buttons)
        area.addWidget(line())

    def live_actions(self, run):
        area, data = self.layout_body, run.flow
        features, pending = data.get("features", ()), data.get("pending", ())
        if not features:
            return
        self.usage = text(
            usage_label(data.get("usage")) or t("Counting context…", "Ожидаю данные о контексте…"), 13, SOFT
        )
        area.addWidget(self.usage)
        if "switch" in features and data.get("models"):
            requested = data.get("applied") or run.chat.model.model or t("Default", "По умолчанию")
            area.addWidget(
                text(
                    t("Selected for this turn · ", "Выбор для этого хода · ") + requested,
                    14,
                    bold=True,
                    wrap=True,
                )
            )
            if data.get("rerouted"):
                area.addWidget(
                    text(t("Codex reported · ", "По данным Codex · ") + data["rerouted"], 13, MINT)
                )
            ctrl = _button(
                t("Switch model for this turn", "Сменить модель до конца ответа"),
                lambda: self.show_models(run, ctrl),
                "spark",
            )
            ctrl.setEnabled("switch" not in pending)
            area.addWidget(ctrl)
            area.addWidget(
                text(
                    t(
                        "Applies to subsequent steps only. The next message uses the saved model.",
                        "Меняет только следующие шаги. Для нового сообщения вернётся сохранённая модель.",
                    ),
                    13,
                    SOFT,
                    wrap=True,
                )
            )
        if "ask" in features:
            entry = QLineEdit(self.question)
            entry.setPlaceholderText(t("Ask during this task…", "Спросить по ходу задачи…"))
            entry.setAccessibleName(entry.placeholderText())
            entry.setMaxLength(4000)
            entry.textChanged.connect(lambda s: setattr(self, "question", s))
            area.addWidget(entry)

            def send():
                if not self.question.strip():
                    return
                self.flow.live(run, "ask", self.live_done, text=self.question)
                self.question = ""

            sending = "ask" in pending
            label = (
                t("Waiting for Codex…", "Жду ответ Codex…")
                if sending
                else t("Ask separately · uses quota", "Спросить отдельно · расходует лимит")
            )
            submit = _button(label, lambda: guarded(self, send), "chats")
            submit.setEnabled(not sending and not data.get("approval"))
            entry.setEnabled(not sending)
            entry.returnPressed.connect(submit.click)
            area.addWidget(submit)
        if "terminals" in features:
            usage = _button(
                t("Background processes · Codex", "Фоновые процессы Codex"),
                lambda: guarded(self, lambda: self.flow.live(run, "terminals", self.live_done)),
                "terminal",
            )
            usage.setEnabled("terminals" not in pending)
            area.addWidget(usage)
            if "terminals" in data:
                stats = data["terminals"]
                if stats["rows"]:
                    area.addWidget(
                        text(t("Background terminal commands", "Команды фоновых терминалов"), 13, SOFT)
                    )
                for index, row in enumerate(stats["rows"] + stats.get("processes", [])):
                    if index == len(stats["rows"]):
                        area.addWidget(
                            text(
                                t(
                                    "Codex and its child processes on this PC",
                                    "Процесс Codex и его дочерние процессы на ПК",
                                ),
                                13,
                                SOFT,
                                wrap=True,
                            )
                        )
                    parts = [row["command"]]
                    if "pid" in row:
                        parts.append("PID " + str(row["pid"]))
                    if "cpu" in row:
                        parts.append(f"CPU {row['cpu']}%")
                    if "rss_kb" in row:
                        parts.append(f"{row['rss_kb'] / 1024:.1f} MiB")
                    area.addWidget(text("  ·  ".join(parts), 13, SOFT, wrap=True))
                if stats.get("more"):
                    area.addWidget(
                        text(t("Showing up to 50 processes.", "Показано до 50 процессов."), 13, SOFT)
                    )
                if not stats["rows"]:
                    area.addWidget(
                        text(
                            t("No background terminals in this task.", "В задаче нет фоновых терминалов."),
                            13,
                            SOFT,
                        )
                    )

    def live_done(self, data, err):
        if not isValid(self):
            return
        if err:
            self.feedback(err["message"])
        elif data.get("status") == "applied":
            self.feedback(
                t(
                    "Codex accepted the change for subsequent steps.",
                    "Codex принял изменение для следующих шагов.",
                )
            )
        elif data.get("text"):
            report(self, t("Separate answer", "Отдельный ответ"), data["text"])

    def show_models(self, run, ctrl):
        menu = QMenu(self)

        def select(model, effort):
            self.feedback(t("Requesting ", "Запрашиваю ") + model + " · " + effort_name(effort))
            guarded(self, lambda: self.flow.live(run, "switch", self.live_done, model=model, effort=effort))

        for choice in run.flow["models"]:
            target = menu.addMenu(choice.get("name") or choice["id"])
            for effort in choice.get("reasoning_efforts") or [{"id": ""}]:
                option = effort["id"]
                action(
                    target,
                    "",
                    effort_name(option) if option else t("Default", "По умолчанию"),
                    lambda model=choice["id"], value=option: select(model, value),
                )
        pop(ctrl, menu, above=False)

    def idle_actions(self, chat, goal):
        area = self.layout_body
        ref, usage = self.flow.latest(chat)
        area.addWidget(text(t("Chat context", "Контекст чата"), 16, bold=True))
        if usage:
            value = usage_label(usage)
            if "remaining" in usage:
                value += t("   ·   about ", "   ·   осталось ≈ ") + str(usage["remaining"]) + t("% left", "%")
            area.addWidget(text(value, 14, MINT, wrap=True))
            area.addWidget(
                text(
                    t(
                        "Last reported usage. Automatic compaction may start earlier.",
                        "Последний замер Codex. Автосжатие может начаться раньше.",
                    ),
                    13,
                    SOFT,
                    wrap=True,
                )
            )
        else:
            area.addWidget(
                text(
                    t(
                        "Usage appears after a new Codex response.",
                        "Данные появятся после нового ответа Codex.",
                    ),
                    13,
                    SOFT,
                    wrap=True,
                )
            )
        if (
            ref
            and "compact" in self.capabilities
            and not self.store.db.execute(
                "SELECT json_extract(detail,'$.codex_compacted') FROM turns WHERE chat=? AND id=?",
                (chat.id, ref["run_id"]),
            ).fetchone()[0]
        ):
            area.addWidget(
                _button(t("Compact now…", "Сжать сейчас…"), lambda: self.cloud("compact", ref), "shrink")
            )
        if chat.workspace and "review" in self.capabilities:
            area.addWidget(
                _button(
                    t("Review Git changes…", "Проверить изменения Git…"),
                    lambda: self.cloud("review", None),
                    "github",
                )
            )
        if not ref or "goal" not in self.capabilities:
            return
        area.addWidget(line())
        area.addWidget(text(t("Session goal", "Цель сессии"), 16, bold=True))
        if goal:
            area.addWidget(text(goal["objective"], 14, wrap=True))
            state = (
                t("Budget reached", "Бюджет исчерпан")
                if exhausted(goal)
                else t("Paused", "На паузе")
                if goal["paused"]
                else t("Active", "Активна")
            )
            area.addWidget(
                text(
                    f"{state}   ·   ≈ {goal['spent']:,} / {goal['budget']:,}   ·   {goal['seconds'] // 60}:{goal['seconds'] % 60:02d}",
                    13,
                    MINT,
                )
            )
            buttons = box(row=True, gap=7)
            if not exhausted(goal):

                def pause():
                    self.store.set("goal." + self.key, dict(goal, paused=not goal["paused"]))
                    self.tasks.changed.emit(self.key)

                buttons.addWidget(
                    _button(t("Resume", "Возобновить") if goal["paused"] else t("Pause", "Пауза"), pause)
                )
            buttons.addWidget(
                _button(
                    t("Remove goal", "Убрать цель"),
                    lambda: guarded(self, lambda: self.manage("goal_clear", goal["ref"])),
                )
            )
            area.addLayout(buttons)
        else:
            area.addWidget(
                _button(
                    t("Set a goal and budget…", "Задать цель и бюджет…"), lambda: self.edit_goal(ref), "star"
                )
            )
        area.addWidget(
            text(
                t(
                    "PM adds this goal to subsequent messages. The token estimate pauses queued tasks at the budget. No automatic extra turns.",
                    "PM добавляет цель к следующим сообщениям. Когда оценка расхода достигнет бюджета, очередь остановится. Цель сама не запускает задач.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )

    def edit_goal(self, ref):
        sheet = Sheet(self, t("Session goal", "Цель сессии"), 450, 335)
        value = QPlainTextEdit()
        value.setPlaceholderText(t("What should the task achieve?", "Какого результата нужно достичь?"))
        sheet.body.addWidget(value)
        limit = sheet.field(t("Approximate token budget", "Ориентир по токенам"), "100000")

        def save():
            if (
                not value.toPlainText().strip()
                or len(value.toPlainText()) > 2000
                or not limit.text().isdigit()
                or not 100 <= int(limit.text()) <= 10**9
            ):
                raise ValueError(
                    t(
                        "Check the goal and budget (100 to 1,000,000,000).",
                        "Укажите цель и бюджет от 100 до 1 000 000 000.",
                    )
                )
            self.manage("goal_set", ref, objective=value.toPlainText().strip(), budget=int(limit.text()))
            sheet.accept()

        sheet.buttons(t("Set goal", "Задать цель"), lambda: guarded(sheet, save))
        sheet.show()

    def cloud(self, action_name, ref):
        title = (
            t("Review uncommitted changes?", "Проверить правки без коммита?")
            if action_name == "review"
            else t("Compact this context?", "Сжать этот контекст?")
        )
        note = (
            t(
                "A separate read-only Codex session will inspect the selected Git project.",
                "Отдельная сессия Codex с доступом на чтение проверит выбранный Git-проект.",
            )
            if action_name == "review"
            else t(
                "A summary will replace older context for the model. PM retains your messages.",
                "В контексте модели старые сообщения заменит сводка. История PM сохранится.",
            )
        )
        if ask(self, title, note + "\n" + t("Uses cloud quota.", "Расходует лимит подписки.")):
            guarded(self, lambda: self.manage(action_name, ref))

    def manage(self, action_name, ref, **kwargs):
        def done(data, err):
            if not isValid(self):
                return
            if err:
                self.feedback(err["message"])
            elif action_name == "review":
                report(self, t("Code review", "Ревью кода"), data["text"])
            else:
                self.feedback(
                    t("Context compacted.", "Контекст сжат.")
                    if action_name == "compact"
                    else t("Goal updated.", "Цель обновлена.")
                )

        self.feedback("")
        self.flow.manage(self.key, action_name, ref, done, **kwargs)
