"""Compact, per-window preferences with lazy provider and voice settings."""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QStackedWidget,
)

from windows import VERSION, language
from windows.connections import Services
from windows.design import (
    GHOST,
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Sheet,
    box,
    button,
    icon,
    line,
    panel,
    scroll,
    text,
)
from windows.language import t
from windows.providers import Connections, Picker


class Settings(Sheet):
    def __init__(self, parent, host, section="general", *, chat_key=None):
        super().__init__(parent, t("Settings", "Настройки"), 765, 610)
        self.host, self.store = host, host.store
        self.chat_key = chat_key or host.active_chat()
        self.from_picker = isinstance(parent, Picker)
        self.initial_model = (
            parent.selected_source() if self.from_picker else self.store.chat(self.chat_key).model
        )
        self.picked_source = None
        self.created = {}
        self.pages = [
            ("general", "settings", t("General", "Основные"), self.general),
            (
                "providers",
                "spark",
                t("Models", "Модели"),
                lambda: Connections(host, self.initial_model, self.choose_model),
            ),
            ("voice", "audio", t("Voice", "Голос"), self.voice),
            ("studio", "video", t("Media Studio", "Медиастудия"), self.media_studio),
            ("windows", "cube", t("Appearance", "Оформление"), self.windows),
            ("memory", "memory", t("Memory", "Память"), self.memory),
            ("services", "link", t("Connections", "Подключения"), lambda: Services(host)),
            ("privacy", "shield", t("Privacy", "Приватность"), self.privacy),
            ("about", "info", t("About", "О программе"), self.about),
        ]
        compact = self.width() < 725
        main = box(row=not compact, gap=10 if compact else 18)
        self.body.addLayout(main, 1)
        self.tabs = QListWidget()
        self.tabs.setObjectName("prefs")
        self.tabs.setFixedWidth(184)
        self.tabs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        main.addWidget(self.tabs)
        if compact:
            sections = QComboBox()
            sections.setObjectName("prefsCompact")
            sections.setAccessibleName(t("Settings section", "Раздел настроек"))
            for _, name, title, _ in self.pages:
                sections.addItem(icon(name, MINT), title)
            sections.currentIndexChanged.connect(self.tabs.setCurrentRow)
            self.tabs.currentRowChanged.connect(sections.setCurrentIndex)
            self.tabs.hide()
            main.addWidget(sections)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        selected = 0
        for i, (key, name, title, _) in enumerate(self.pages):
            self.tabs.addItem(QListWidgetItem(icon(name, MINT), "  " + title))
            if key == section:
                selected = i
        self.tabs.currentRowChanged.connect(self.navigate)
        self.tabs.setCurrentRow(selected)
        name = t("Done", "Готово")
        foot = box(row=True, gap=7)
        foot.addWidget(text("Proto-Mind    /    " + VERSION + "    ·    Windows", 12, GHOST))
        foot.addStretch()
        foot.addWidget(button("", name, self.accept, label=name, style="primary"))
        self.body.addLayout(foot)

    def choose_model(self, model):
        # Keep changes explicit and scoped to the chat that opened this sheet.
        if self.chat_key in self.host.tasks.running or self.store.chat(self.chat_key).archived:
            self.host.toast(
                t("Open an idle chat to switch models.", "Выберите свободный чат для смены модели."), self
            )
            return
        self.picked_source = model
        parent = self.parentWidget()
        self.accept()
        if not self.from_picker:
            Picker(self.host, self.chat_key, parent, initial=model).show()

    def navigate(self, index):
        if index < 0:
            return
        key, _, _, factory = self.pages[index]
        if key not in self.created:
            page = scroll(factory())
            self.created[key] = page
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(self.created[key])

    @staticmethod
    def base():
        return panel(margin=(1, 5, 11, 10), gap=9)

    @staticmethod
    def section(l, title, help_=None):
        l.addWidget(text(title, 16, TEXT, True))
        if help_:
            l.addWidget(text(help_, 13, SOFT, wrap=True))

    def toggle(self, l, key, caption, default=False, callback=None):
        c = QCheckBox(caption)
        c.setChecked(bool(self.store.get(key, default)))

        def changed(value):
            self.store.set(key, value)
            if callback:
                callback(value)

        c.toggled.connect(changed)
        l.addWidget(c)
        return c

    @staticmethod
    def link(l, name, title, fn):
        l.addWidget(button(name, title, fn, label="  " + title, style="nav", color=MINT, size=36))

    def general(self):
        w, l = self.base()
        self.section(l, t("Interface language", "Язык интерфейса"))
        lang = QComboBox()
        lang.addItem("English", "en")
        lang.addItem("Русский", "ru")
        lang.setCurrentIndex(max(0, lang.findData(self.store.get("language", language.current))))
        l.addWidget(lang)
        notice = text(
            t("Reopen Proto-Mind to apply the language.", "Перезапустите Proto-Mind для смены языка."),
            13,
            GOLD,
            wrap=True,
        )
        notice.setVisible(lang.currentData() != language.current)
        l.addWidget(notice)

        def apply():
            self.store.set("language", lang.currentData())
            notice.setVisible(lang.currentData() != language.current)

        lang.currentIndexChanged.connect(apply)
        l.addSpacing(7)
        self.toggle(
            l,
            "notifications",
            t("Notify me when background tasks finish", "Уведомлять о завершении фоновых задач"),
            True,
        )
        l.addWidget(line())
        self.section(l, t("Updates", "Обновления"))
        self.toggle(
            l,
            "check_updates",
            t("Check GitHub on startup and every 6 hours", "Проверять GitHub при запуске и каждые 6 часов"),
            True,
        )
        self.link(l, "download", t("Check now", "Проверить сейчас"), lambda: self.host.check_update(self))
        l.addWidget(line())
        self.section(l, t("Keyboard shortcuts", "Сочетания клавиш"))
        for k, v in (
            ("Ctrl + N", t("New chat", "Новый чат")),
            ("Ctrl + K", t("Find a chat", "Найти чат")),
            ("Ctrl + F", t("Find in the current chat", "Найти в текущем чате")),
            ("Ctrl + J", t("Tasks and replies", "Задачи и ответы")),
            ("Ctrl + O", t("Choose project", "Выбрать проект")),
            ("Ctrl + 2 / 3", t("Side windows", "Боковые окна")),
            ("Ctrl + Shift + Space", t("Cube", "Куб")),
            ("Ctrl + Shift + V", t("Voice", "Голос")),
        ):
            row = box(row=True)
            row.addWidget(text(v, 13, SOFT), 1)
            row.addWidget(text(k, 13, TEXT, True))
            l.addLayout(row)
        l.addStretch()
        return w

    def studio_accounts(self):
        self.accept()
        self.host.studio.open(self.host, self.chat_key, page="accounts")

    def media_studio(self):
        w, layout = self.base()
        self.section(layout, t("Media Studio", "Медиастудия"),
                     t("Choose defaults for video, music, speech and effects. Choose Studio in a side window.",
                       "Выбери модели для видео, музыки, озвучки и эффектов. Студия доступна в любом боковом окне."))
        layout.addWidget(text("Google Gemini   ·   ElevenLabs   ·   Runway   ·   Suno", 14, SOFT, wrap=True))
        layout.addWidget(button("link", t("Media services", "Сервисы студии"),
                         self.studio_accounts,
                         label=t(" Connections and models", " Сервисы и модели"), style="tag", color=MINT))
        layout.addWidget(text(t("You can edit local files without any accounts.",
                                "Для монтажа локальных файлов аккаунты не нужны."), 13, SOFT, wrap=True))
        layout.addStretch()
        return w

    def voice(self):
        from windows.voice_preferences import VoicePreferences

        return VoicePreferences(self.host)

    def windows(self):
        from windows.color_settings import WorkspaceColors
        from windows.duck import DuckOptions
        w, l = self.base()
        self.section(l, t("Desktop character", "Персонаж на рабочем столе"))
        l.addWidget(DuckOptions(self.host))
        l.addWidget(line())
        self.section(l, t("Interface color", "Цвет интерфейса"))
        l.addWidget(WorkspaceColors(self.store))
        l.addWidget(line())
        self.section(l, t("Side windows", "Боковые окна"))
        for p in self.host.panes[1:]:
            control = QCheckBox(
                t("Upper window", "Верхнее окно") if p.index == 1 else t("Lower window", "Нижнее окно")
            )
            control.setChecked(p.shown)
            control.toggled.connect(lambda val, i=p.index: self.host.show_side(i, val))
            l.addWidget(control)
        self.toggle(
            l,
            "autohide",
            t("Auto-hide headers in small windows", "Скрывать шапки маленьких окон"),
            True,
            lambda _: self.host.hover(),
        )
        self.toggle(
            l,
            "remember_positions",
            t("Remember window positions per project", "Запоминать расположение окон для каждого проекта"),
            True,
        )
        l.addWidget(line())
        self.section(
            l,
            t("Opacity", "Непрозрачность"),
            t(
                "Applies to the workspace in cube mode and to undocked windows.",
                "Действует в режиме куба и в отделённых окнах.",
            ),
        )
        for key, name in [
            ("main", t("Workspace", "Рабочая область")),
            ("1", t("Upper window", "Верхнее окно")),
            ("2", t("Lower window", "Нижнее окно")),
        ]:
            k = "opacity_" + key
            header = box(row=True)
            header.addWidget(text(name, 14), 1)
            val = self.store.get(k, 100)
            pct = text(str(val) + "%", 14, MINT)
            header.addWidget(pct)
            l.addLayout(header)
            slider = QSlider(Qt.Horizontal)
            slider.setAccessibleName(name)
            slider.setRange(35, 100)
            slider.setValue(val)

            def changed(value, k=k, pct=pct):
                pct.setText(str(value) + "%")
                self.store.set(k, value)
                self.host.apply_preferences()

            slider.valueChanged.connect(changed)
            l.addWidget(slider)
        l.addStretch()
        return w

    def memory(self):
        w, l = self.base()
        from windows.learning import controls

        controls(self, l)
        l.addWidget(line())
        self.section(l, t("Project context", "Контекст проекта"))
        self.toggle(
            l,
            "delegate_access",
            t(
                "Pass full access to one approved subtask turn",
                "Передать полный доступ на один ход подзадачи",
            ),
        )
        l.addWidget(line())
        key = self.chat_key
        self.link(l, "memory", t("Review memory", "Открыть память"), lambda: self.host.memory(key, self))
        self.link(
            l,
            "book",
            t("Skills, goals and local commands", "Навыки, цели и команды"),
            lambda: self.host.library(key, self),
        )
        self.link(
            l,
            "save",
            t("Export current conversation", "Экспортировать текущий чат"),
            lambda: self.host.export_chat(key, self),
        )
        l.addStretch()
        return w

    def privacy(self):
        w, l = self.base()
        from windows.data_center import DataCenter, guest
        from windows.history_cipher import DB, encrypted

        protected = encrypted(self.store.profile.root / DB)
        self.section(l, t("Local data", "Локальные данные"),
                     t("History encrypted · Windows DPAPI protects the key.", "История зашифрована · Ключ защищён Windows DPAPI.")
                     if protected else t("Local history is stored unencrypted. Windows DPAPI protects API keys.",
                                         "Локальная история хранится без шифрования. Ключи API защищены Windows DPAPI."))
        if not self.store.profile.guest:
            self.link(l, "shield", t("Data center…", "Управление данными…"), lambda: DataCenter(self, self.host).show())
            self.link(l, "account", t("Open a guest window", "Открыть гостевое окно"), lambda: guest(self))
        l.addWidget(text(t("Guest windows use a temporary PM profile under your Windows user. It is cleared on normal exit. Downloads, changes to files and activity at providers remain.",
                           "Гостевое окно использует ваши права Windows. Временный профиль ПМ очищается при штатном выходе. Загрузки, изменения файлов и данные у провайдеров останутся."), 13, SOFT, wrap=True))
        self.link(
            l,
            "folder",
            t("Show profile folder", "Открыть папку профиля"),
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.profile.root))),
        )
        from windows.history_view import transfer

        self.link(
            l,
            "save",
            t("Export chats and drafts…", "Экспорт чатов и черновиков…"),
            lambda: transfer(self, self.host, True),
        )
        self.link(
            l,
            "handoff",
            t("Import chat text from Mac or Windows…", "Импорт чатов с Mac или Windows…"),
            lambda: transfer(self, self.host, False),
        )
        self.toggle(
            l,
            "keep_attachments",
            t(
                "Keep local copies of attachments after delivery",
                "Хранить локальные копии вложений после отправки",
            ),
        )
        l.addWidget(
            text(
                t(
                    "The library normally stores file references only. Copies keep the original file, including all PDF pages. Up to 256 MiB, outside chat exports.",
                    "Обычно библиотека хранит только ссылки. При включении сохраняет весь файл, включая все страницы PDF. До 256 МиБ. Копии не входят в экспорт чатов.",
                ),
                12,
                SOFT,
                wrap=True,
            )
        )
        l.addWidget(line())
        self.section(l, t("Browser", "Браузер"))
        self.link(l, "download", t("Downloads", "Загрузки"), lambda: self.host.downloads.show(self, self.chat_key))
        self.toggle(
            l,
            "history_suggestions",
            t("Suggest recently visited sites", "Подсказывать недавние сайты"),
            True,
            lambda _: self.refresh_suggestions(),
        )

        def forget():
            with self.store.db:
                self.store.db.execute("DELETE FROM prefs WHERE key='addresses' OR key LIKE 'addresses.%'")
            self.refresh_suggestions()
            self.host.toast(
                t(
                    "Recent addresses cleared. Bookmarks kept.",
                    "Недавние адреса удалены. Закладки сохранены.",
                ),
                self,
            )

        self.link(l, "trash", t("Clear recent addresses", "Очистить недавние адреса"), forget)
        l.addWidget(line())
        self.section(
            l,
            t("Computer control", "Управление компьютером"),
            t(
                "Full access can run commands as you. Screen interaction also requires approval for the current task.",
                "При полном доступе модель может выполнять команды от вашего имени. Для управления экраном ПМ дополнительно запросит разрешение на текущую задачу.",
            ),
        )

        def revoke(enabled):
            if not enabled:
                for run in self.host.tasks.running.values():
                    run.screen = False
                if self.host.router.screen:
                    self.host.router.screen.shutdown()

        self.toggle(
            l,
            "screen_tools",
            t("Offer screen tools in full-access chats", "Инструменты экрана при полном доступе"),
            callback=revoke,
        )
        l.addStretch()
        return w

    def refresh_suggestions(self):
        for p in self.host.panes:
            for page in p.pages.values():
                if hasattr(page, "fill_suggestions"):
                    page.fill_suggestions()

    def about(self):
        from windows.bridge import ROOT

        w, l = self.base()
        self.section(
            l,
            "Proto-Mind " + VERSION,
            t("Windows x64 · Preview build", "Windows x64 · Предварительная сборка"),
        )
        self.link(l, "browser", "VIRENCORE", lambda: QDesktopServices.openUrl(QUrl("https://virencore.com/")))
        self.link(
            l,
            "github",
            "GitHub",
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/iskillcapped-gif/proto-mind")),
        )
        self.link(
            l,
            "download",
            t("Check for updates", "Проверить обновления"),
            lambda: self.host.check_update(self),
        )
        notice = ROOT / "Third-party notices.txt"
        if notice.is_file():
            self.link(
                l,
                "book",
                t("Third-party notices", "Лицензии компонентов"),
                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(notice))),
            )
        l.addStretch()
        return w
