"""Project learning controls shared by the main conversation and either pane."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QListWidget, QPlainTextEdit
from shiboken6 import isValid

from windows.design import MINT, SOFT, Sheet, box, button, text
from windows.knowledge import kinds
from windows.language import t


def scope(chat):
    args = {"conversation_id": chat.id}
    if chat.workspace:
        args["workspace_root"] = chat.workspace
    return args


def memory_kind(item):
    return kinds().get(item["kind"], t("Skill", "Навык"))


def evidence(item):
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

    def update():
        auto = modes.currentData() == "automatic"
        detail.setText(t("Save useful statements and repair lessons automatically. Checked procedures can become skills.",
                         "Сохранять решения и выводы автоматически. Проверенные приёмы могут стать навыками.") if auto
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
        self.args = scope(host.store.chat(key))
        self.generation = 0
        self.rows = []
        self.info = text("", 12, SOFT, wrap=True)
        self.body.addWidget(text(self.args.get("workspace_root", t("Chats without a project", "Чаты без проекта")), 13, MINT, wrap=True))
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Search by meaning or words", "Поиск по смыслу и словам"))
        self.query.setMaxLength(500)
        self.body.addWidget(self.query)
        self.body.addWidget(self.info)
        self.list = QListWidget()
        self.body.addWidget(self.list, 1)
        title = t("Show more", "Показать ещё")
        self.more = button("", title, lambda: self.load(more=True), label=title, style="neutral")
        self.body.addWidget(self.more)
        self.read = QPlainTextEdit()
        self.read.setReadOnly(True)
        self.body.addWidget(self.read, 1)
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
        args = dict(self.args, query=self.query.text().strip())
        if more:
            args.update(offset=len(self.rows), snapshot=self.snapshot)
        self.info.setText(t("Reading memory…", "Читаю память…"))

        def done(data, error):
            if not isValid(self) or ticket != self.generation:
                return
            if error:
                self.info.setText(error["message"])
                return
            self.rows.extend(data["items"])
            self.snapshot = data["snapshot"]
            self.more.setVisible(data["more"])
            self.info.setText((t("Local semantic search", "Локальный смысловой поиск") if data["vectors"] else
                               t("Word matching only", "Только поиск по словам")) + f"   ·   {data['active']} / {data['count']}")
            for r in data["items"]:
                state = "" if r["state"] == "active" else t("[Hidden] ", "[Убрано] ")
                self.list.addItem(state + memory_kind(r) + "  ·  " + (r["fields"].get("symptom") or r["content"])[:160])
            if self.rows and not more:
                self.list.setCurrentRow(0)

        self.host.tasks.service("learning_list", args, done)

    def selected(self):
        i = self.list.currentRow()
        current = self.rows[i] if 0 <= i < len(self.rows) else None
        for key, b in self.actions.items():
            b.setEnabled(bool(current) and (key == "restore") == (current["state"] != "active"))
        self.read.setPlainText("" if not current else describe(current) + "\n\n" + evidence(current) + " · "
                               + current["basis"] + "\n" + t("Selected ", "Подобрано ") + str(current["used"]) + ("+" if current["used"] >= 3 else "")
                               + f"   ·   +{current['helpful']}  −{current['unhelpful']}")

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
                                                          snapshot=self.snapshot, action=action), done)


class LearningOffer(Sheet):
    def __init__(self, parent, host, key, turn):
        super().__init__(parent, t("Review for memory", "Проверить для памяти"), 600, 530)
        self.host, self.key, self.turn = host, key, turn
        self.args = dict(scope(host.store.chat(key)), run_id=turn)
        self.info = text(t("Checking source…", "Проверяю источник…"), 13, SOFT, wrap=True)
        self.body.addWidget(self.info)
        self.form = box(gap=8)
        self.body.addLayout(self.form, 1)
        self.checks = {}
        self.buttons(t("Save selection", "Сохранить выбранное"), self.save)
        self.acceptButton.setEnabled(False)
        self.host.tasks.service("learning_preview", self.args, self.loaded)

    def loaded(self, data, error):
        if not isValid(self):
            return
        if error or data.get("run_id") != self.turn:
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
            field = QPlainTextEdit(describe(item))
            field.setReadOnly(True)
            self.form.addWidget(field, 1)
        self.enabled()

    def enabled(self):
        self.acceptButton.setEnabled(any(c.isChecked() for c in self.checks.values()))

    def save(self):
        if scope(self.host.store.chat(self.key)) != {k: v for k, v in self.args.items() if k != "run_id"}:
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

        self.host.tasks.service("learning_save", params, done)
