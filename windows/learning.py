"""Project learning controls shared by the main conversation and either pane."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QListWidget, QPlainTextEdit
from shiboken6 import isValid

from windows.design import MINT, SOFT, Sheet, box, button, text
from windows.knowledge import kinds
from windows.language import t
from windows.memory_sources import connection_label, date_text, destination, memory_archive, temporal_label


def scope(chat):
    args = {"conversation_id": chat.id}
    if chat.workspace:
        args["workspace_root"] = chat.workspace
    return args


def memory_kind(item):
    return temporal_label(item) or {"goal": t("Goal", "Цель"), "reason": t("Rationale", "Обоснование")}.get(
        item.get("facet"), kinds().get(item["kind"], t("Skill", "Навык")))


def evidence(item):
    if item.get("origin") == "manual" or item.get("verification") == "operator_asserted_not_independently_verified":
        return t("Manual note", "Записано вручную")
    return {
        "answer": t("Model hypothesis", "Гипотеза модели"),
        "checked": t("Test exited with code 0", "Тест завершился с кодом 0"),
        "accepted": t("Accepted by you", "Результат принят вами"),
        "applied": t("Patch applied, outcome unverified", "Изменения перенесены, результат не проверен"),
        "applied_checked": t("Applied, tested in the copy", "Перенесено после проверки в копии"),
        "reported_solution": t("Model hypothesis", "Гипотеза модели"),
        "observed_check": t("Test exited with code 0", "Тест завершился с кодом 0"),
        "operator_accepted": t("Accepted by you", "Результат принят вами"),
        "applied_only": t("Applied, outcome unverified", "Перенесено без проверки результата"),
        "applied_with_check": t("Applied, tested in the copy", "Перенесено после проверки в копии"),
    }.get(item.get("evidence", item.get("verification")), t("Your statement", "Ваши слова"))


def describe(item):
    fields = item.get("fields") or {}
    if not fields:
        return item["content"]
    return "\n".join(name + "  ·  " + fields[key] for key, name in (
        ("symptom", t("Symptom", "Симптом")), ("cause", t("Cause", "Причина")),
        ("failed", t("What failed", "Не помогло")), ("solution", t("Solution", "Решение")),
        ("check", t("Check", "Проверка")), ("limits", t("Applies when", "Границы применения")),
    ) if fields.get(key))


def controls(owner, layout):
    store = owner.store
    owner.section(layout, t("Learning", "Обучение"))
    modes = QComboBox()
    modes.setAccessibleName(t("Learning mode", "Режим обучения"))
    modes.addItem(t("Review first", "Под контролем"), "review")
    modes.addItem(t("Automatic", "Автоматически"), "automatic")
    modes.setCurrentIndex(int(store.get("learning_mode") == "automatic"))
    layout.addWidget(modes)
    detail = text("", 13, SOFT, wrap=True)
    layout.addWidget(detail)
    owner.toggle(layout, "memory_suggestions", t("Learn from conversations", "Учиться на сообщениях"), True)
    recall = owner.toggle(layout, "recall", t("Recall relevant memories", "Подбирать воспоминания"), modes.currentIndex() == 1)
    skills = owner.toggle(layout, "skills", t("Suggest relevant skills", "Подбирать навыки"), modes.currentIndex() == 1)
    archive = owner.toggle(layout, "memory_archive", t("Look up reasons in past chats", "Искать причины в прошлых чатах"), True)

    def update():
        auto = modes.currentData() == "automatic"
        archive.setEnabled(auto)
        detail.setText(t("Save useful statements and repair lessons automatically. Checked procedures can become skills.",
                         "Сохранять решения и выводы автоматически. Проверенные приёмы могут стать навыками.") +
                       t(" Questions about earlier choices can include short messages from this project and profile.",
                         " По вопросам о прошлом ПМ может добавить короткие фрагменты ваших сообщений из этого проекта и профиля.") if auto
                       else t("Review suggestions below replies and choose what to keep.",
                              "Проверяйте предложения под ответами и выбирайте, что сохранить."))
        for key, widget in (("recall", recall), ("skills", skills)):
            widget.blockSignals(True)
            widget.setChecked(bool(store.get(key, auto)))
            widget.blockSignals(False)

    def switch():
        store.set("learning_mode", modes.currentData())
        update()

    modes.currentIndexChanged.connect(switch)
    update()
    layout.addWidget(text(t("Settings apply to new turns. Relevant items may be sent to the selected model. Unfiled chats share preferences separately.",
                            "Настройки действуют со следующего сообщения. Выбранная модель получает подходящие записи. Чаты без проекта обмениваются только предпочтениями."),
                          12, SOFT, wrap=True))
    owner.link(layout, "memory", t("Experience and ratings", "Опыт и оценки"),
               lambda: LearningLibrary(owner, owner.host, owner.chat_key).show())


class LearningLibrary(Sheet):
    def __init__(self, parent, host, key):
        super().__init__(parent, t("Experience and ratings", "Опыт и оценки"), 655, 620)
        self.host, self.key = host, key
        self.chat = host.store.chat(key)
        self.args = scope(self.chat)
        self.generation = 0
        self.rows = []
        self.info = text("", 12, SOFT, wrap=True)
        self.body.addWidget(text(self.args.get("workspace_root", t("Chats without a project", "Чаты без проекта")), 13, MINT, wrap=True))
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Search by meaning or words", "Поиск по смыслу и словам"))
        self.query.setMaxLength(500)
        self.body.addWidget(self.query)
        self.view = QComboBox()
        self.view.setAccessibleName(t("Show memories", "Показать записи"))
        for value, label in (("all", t("All memories", "Все записи")), ("active", t("Active", "В памяти")),
                             ("history", t("History and sources", "История и источники")), ("hidden", t("Hidden", "Убрано"))):
            self.view.addItem(label, value)
        self.view.currentIndexChanged.connect(self.load)
        self.body.addWidget(self.view)
        self.body.addWidget(self.info)
        self.list = QListWidget()
        self.body.addWidget(self.list, 1)
        title = t("Show more", "Показать ещё")
        self.more = button("", title, lambda: self.load(more=True), label=title, style="neutral")
        self.body.addWidget(self.more)
        self.read = QPlainTextEdit()
        self.read.setReadOnly(True)
        self.body.addWidget(self.read, 1)
        title = t("Why did PM suggest this?", "Почему ПМ так решил?")
        self.explain = button("memory", title, self.show_sources, label=title, style="neutral")
        self.body.addWidget(self.explain)
        self.actions = {}
        for buttons in [
            [("helpful", t("Helpful", "Помогло")), ("unhelpful", t("Unhelpful", "Не помогло")),
             ("reset", t("Clear ratings", "Сбросить оценки"))],
            [("archive", t("Hide", "Убрать")), ("stale", t("Outdated", "Устарело")), ("restore", t("Restore", "Вернуть"))],
        ]:
            line = box(row=True, gap=5)
            for action, title in buttons:
                b = button("", title, lambda a=action: self.rate(a), label=title, style="neutral")
                line.addWidget(b)
                self.actions[action] = b
            line.addStretch()
            self.body.addLayout(line)
        self.list.currentRowChanged.connect(self.selected)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.load)
        self.query.textChanged.connect(lambda: self.timer.start(220))
        self.load()

    def load(self, *, more=False):
        self.generation += 1
        ticket = self.generation
        self.more.hide()
        if not more:
            self.rows = []
            self.list.clear()
            self.selected()
        args = dict(self.args, query=self.query.text().strip(), view=self.view.currentData(),
                    memory_archive=memory_archive(self.host.store, self.chat))
        if more:
            args.update(offset=len(self.rows), snapshot=self.snapshot)
        self.info.setText(t("Reading memory…", "Читаю память…"))

        def done(data, error):
            if not isValid(self) or ticket != self.generation:
                return
            if error or not same_target(self.host, self.chat, args):
                self.info.setText(error["message"] if error else t("Refresh the original chat.", "Обновите исходный чат."))
                return
            self.rows.extend(data["items"])
            self.snapshot = data["snapshot"]
            self.more.setVisible(data["more"])
            self.info.setText((t("Local semantic search", "Локальный смысловой поиск") if data["vectors"] else
                               t("Word matching only", "Только поиск по словам")) + f"   ·   {data['active']} / {data['count']}")
            for r in data["items"]:
                state = "" if r["state"] in ("active", "history") else t("[Hidden] ", "[Убрано] ")
                if r.get("connections"):
                    state += t("Linked · ", "Связь · ")
                self.list.addItem(state + memory_kind(r) + "  ·  " + (r["fields"].get("symptom") or r["content"])[:160])
            if self.rows and not more:
                self.list.setCurrentRow(0)

        self.host.tasks.service("learning_list", args, done, account=self.chat.model.account)

    def selected(self):
        i = self.list.currentRow()
        current = self.rows[i] if 0 <= i < len(self.rows) else None
        history = self.view.currentData() == "history"
        for key, b in self.actions.items():
            b.setVisible(not history)
            b.setEnabled(bool(current) and not history and (key == "restore") == (current["state"] != "active"))
        self.explain.setEnabled(bool(current and current.get("sources")))
        if not current:
            self.read.clear()
            return
        detail = describe(current) + "\n\n" + evidence(current) + " · " + date_text(current)
        if current["origin"] == "manual":
            detail += "\n" + current["basis"]
        if not history:
            detail += "\n" + t("Selected ", "Подобрано ") + str(current["used"]) + ("+" if current["used"] >= 3 else "")
            detail += f"   ·   +{current['helpful']}  −{current['unhelpful']}"
        self.read.setPlainText(detail)

    def show_sources(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.rows):
            LearningExplanation(self, self.host, self.key, item=self.rows[i]).show()

    def rate(self, action):
        i = self.list.currentRow()
        if not 0 <= i < len(self.rows):
            return
        item = self.rows[i]
        self.setEnabled(False)

        def done(data, error):
            if isValid(self):
                self.setEnabled(True)
                if error:
                    self.info.setText(error["message"])
                else:
                    self.load()

        self.host.tasks.service("learning_feedback", dict(self.args, id=item["id"], record_hash=item["record_hash"],
                                snapshot=self.snapshot, action=action, memory_archive=memory_archive(self.host.store, self.chat)),
                                done, account=self.chat.model.account)


class LearningOffer(Sheet):
    def __init__(self, parent, host, key, turn):
        super().__init__(parent, t("Review for memory", "Проверить для памяти"), 600, 530)
        self.host, self.key, self.turn = host, key, turn
        self.chat = host.store.chat(key)
        self.args = dict(scope(self.chat), run_id=turn, memory_archive=memory_archive(host.store, self.chat))
        self.info = text(t("Checking source…", "Проверяю источник…"), 13, SOFT, wrap=True)
        self.body.addWidget(self.info)
        self.form = box(gap=8)
        self.body.addLayout(self.form, 1)
        self.checks = {}
        self.buttons(t("Save selection", "Сохранить выбранное"), self.save)
        self.acceptButton.setEnabled(False)
        self.host.tasks.service("learning_preview", self.args, self.loaded, account=self.chat.model.account)

    def loaded(self, data, error):
        if not isValid(self):
            return
        if error or data.get("run_id") != self.turn or not same_target(self.host, self.chat, self.args):
            self.info.setText(error["message"] if error else t("Refresh the original chat.", "Обновите исходный чат."))
            return
        self.preview = data["preview"]
        self.info.setText(t("Only selected items will be saved.", "Сохранятся только отмеченные записи.") if data["entries"]
                          else t("No new items.", "Новых записей нет."))
        for item in data["entries"]:
            check = QCheckBox(memory_kind(item) + " · " + evidence(item))
            check.setChecked(True)
            check.toggled.connect(self.enabled)
            self.form.addWidget(check)
            self.checks[item["id"]] = check
            detail = describe(item)
            if item.get("previous"):
                detail += "\n\n" + t("Replaces the earlier decision", "Заменит прежнее решение") + "\n" + item["previous"]["content"]
            for link in item.get("connections", []):
                detail += "\n\n" + t("PM hypothesis · ", "Гипотеза ПМ · ") + connection_label(link) + "\n" + link["excerpt"]
            field = QPlainTextEdit(detail)
            field.setReadOnly(True)
            self.form.addWidget(field, 1)
        self.enabled()

    def enabled(self):
        self.acceptButton.setEnabled(any(c.isChecked() for c in self.checks.values()))

    def save(self):
        if not same_target(self.host, self.chat, self.args):
            self.info.setText(t("Project changed.", "Проект изменился."))
            return
        self.setEnabled(False)
        selected = [key for key, check in self.checks.items() if check.isChecked()]
        params = dict(self.args, preview=self.preview, selected=selected, confirmed=True)

        def done(data, error):
            if not isValid(self):
                return
            self.setEnabled(True)
            if error:
                self.info.setText(error["message"])
                return
            self.host.store.set("learning.reviewed." + self.turn, True)
            self.host.chat_changed(self.key)
            self.accept()

        self.host.tasks.service("learning_save", params, done, account=self.chat.model.account)


def same_target(host, chat, params):
    try:
        current = host.store.chat(chat.id)
        return (current.project == chat.project and current.model.account == chat.model.account
                and params["memory_archive"] == memory_archive(host.store, current))
    except KeyError:
        return False


class LearningExplanation(Sheet):
    def __init__(self, parent, host, key, *, turn=None, item=None):
        super().__init__(parent, t("Why did PM suggest this?", "Почему ПМ так решил?"), 610, 510)
        self.host, self.chat, self.turn = host, host.store.chat(key), turn
        self.sources = []
        self.info = text(t("Sources and decision history", "Источники ответа и история решений")
                         if turn else t("Sources of this memory", "Основания записи"), 13, SOFT, wrap=True)
        self.body.addWidget(self.info)
        self.list = QListWidget()
        self.list.setAccessibleName(t("Original messages", "Исходные сообщения"))
        self.body.addWidget(self.list, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.body.addWidget(self.detail, 1)
        title = t("Open message", "К сообщению")
        self.open_message_button = button("chats", title, self.jump, label=title, style="neutral")
        self.open_message_button.setEnabled(False)
        self.body.addWidget(self.open_message_button)
        self.list.currentRowChanged.connect(self.selected)
        self.list.itemDoubleClicked.connect(lambda *_: self.jump())
        self.args = dict(scope(self.chat), memory_archive=memory_archive(host.store, self.chat))
        if item:
            self.loaded({"items": [item]}, None)
        else:
            self.args["run_id"] = turn
            host.tasks.service("learning_explain", self.args, self.loaded, account=self.chat.model.account)

    def loaded(self, data, error):
        if not isValid(self):
            return
        if error or data.get("run_id") != self.turn or not same_target(self.host, self.chat, self.args):
            self.info.setText(t("Source unavailable.", "Источник недоступен."))
            return
        if data.get("unavailable"):
            self.info.setText(t("Some sources are hidden or unavailable.", "Часть источников скрыта или недоступна."))
        seen = set()
        links = {link["id"]: link["connection"] for item in data["items"] for link in item.get("connections", [])}
        for item in data["items"]:
            for row in item.get("sources", []) + ([] if self.turn else item.get("connections", [])):
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                if row["id"] in links:
                    row = dict(row, connection=links[row["id"]])
                earlier = row["relation"] == "previous"
                status = (t("Earlier", "Раньше") if earlier else
                          t("Included", "В запросе") if self.turn else temporal_label(item))
                link = t("Possible link", "Возможная связь") if row.get("connection") else None
                self.list.addItem("  ·  ".join(filter(None, (status, link, evidence(row), date_text(row)))))
                self.sources.append(row)
        if self.sources:
            self.list.setCurrentRow(0)

    def selected(self):
        i = self.list.currentRow()
        if not 0 <= i < len(self.sources):
            self.open_message_button.setEnabled(False)
            return
        row = self.sources[i]
        link = connection_label(row)
        status = temporal_label(row) if row["relation"] == "source" else None
        self.detail.setPlainText((status + "\n\n" if status else "")
                                 + (t("PM hypothesis · ", "Гипотеза ПМ · ") + link + "\n\n" if link else "")
                                 + row["excerpt"])
        self.open_message_button.setEnabled(bool(row["run_id"]))

    def jump(self):
        i = self.list.currentRow()
        if not 0 <= i < len(self.sources):
            return
        source = self.sources[i]
        result = destination(self.host.store, self.chat, source)
        if not result or not same_target(self.host, self.chat, self.args):
            self.info.setText(t("Source changed or unavailable.", "Источник изменился или больше недоступен."))
            self.open_message_button.setEnabled(False)
            return
        key, seq = result
        pane = next((p for p in self.host.panes if p.chat.key == self.chat.id and p.shown), self.host.panes[0])
        host = self.host
        parent = self.parentWidget()
        self.accept()
        if isinstance(parent, LearningLibrary):
            settings = parent.parentWidget()
            parent.accept()
            if isinstance(settings, Sheet):
                settings.close()
        host.open_chat(key, pane.index)
        find = pane.chat.findbar
        find.reset()
        find.reveal()
        find.query.blockSignals(True)
        find.query.setText(source["excerpt"].splitlines()[0][:80] if source["verification"] == "captured_statement" else "")
        find.query.blockSignals(False)
        find.matches = [seq]
        find.step(0)
