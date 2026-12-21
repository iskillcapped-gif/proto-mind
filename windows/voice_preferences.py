"""Free Windows and GPT Live voice choices. Browsing settings never starts a call."""

from __future__ import annotations

import threading

from PySide6.QtCore import QSignalBlocker, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QWidget

from windows import language
from windows.audio import Speaker
from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Background,
    ask,
    box,
    button,
    icon,
    line,
    panel,
    text,
    warn,
)
from windows.language import t
from windows.language_packs import PACKS, install
from windows.live import COMMAND_MODELS, VOICES, selected_command_model
from windows.voice_preview import LivePreview


def selected_language(store):
    key = store.get("voice.language", language.current)
    return key if key in PACKS else language.current


def live_name(key):
    return {"compas": "Compás", "luciernaga": "Luciérnaga"}.get(key, key.title())


def speaker_key(lang):
    return "voice.speaker." + lang


class VoicePreferences(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host, self.store, self.vault = host, host.store, host.tasks.vault
        self.preview = None
        self.sample = LivePreview(self, host)
        self.download = None
        self.progress = [0]
        self.check_timer = QTimer(self, interval=210)
        self.check_timer.timeout.connect(self.progress_label)
        layout = box(self, margin=(1, 3, 12, 8), gap=10)
        layout.addWidget(text(t("Voice conversation", "Голосовой разговор"), 17, TEXT, True))
        mode = box(row=True, gap=5)
        self.local = button(
            "audio",
            "Windows",
            lambda: self.choose("local"),
            label=t("  Windows   ·   Free", "  Windows   ·   Бесплатно"),
            style="neutral",
            size=36,
            color=MINT,
        )
        self.cloud = button(
            "spark",
            "GPT Live",
            lambda: self.choose("live"),
            label="  GPT Live 1.2   ·   API",
            style="neutral",
            size=36,
            color=MINT,
        )
        for b in (self.local, self.cloud):
            b.setCheckable(True)
            b.setStyleSheet("QPushButton:checked{background:#1b3d3d;color:#91f6e6;border-color:#369689;}")
            mode.addWidget(b, 1)
        layout.addLayout(mode)
        self.explain = text("", 13, SOFT, wrap=True)
        layout.addWidget(self.explain)
        self.live_page, cloud = panel(gap=8)
        cloud.addWidget(text("GPT Live 1.2", 14, TEXT, True))
        self.quiet_once = QCheckBox(t("Mute replies for the next call", "Следующий звонок без звука"))
        self.quiet_once.setChecked(host.quiet_next_live)
        self.quiet_once.toggled.connect(host.set_quiet_next_live)
        cloud.addWidget(self.quiet_once)
        cloud.addWidget(text(t(
            "For one call only. The mic and commands still work. Replies stay in the transcript. Live charges still apply.",
            "Только на один звонок. Микрофон и команды работают, ответы остаются в расшифровке. Оплата Live не меняется.",
        ), 13, SOFT, wrap=True))
        self.audio_only = QCheckBox(t("Audio only · WebSocket", "Только звук · WebSocket"))
        self.audio_only.setChecked(self.store.get("voice.audioOnly", False))
        self.audio_only.toggled.connect(lambda value: self.store.set("voice.audioOnly", value))
        cloud.addWidget(self.audio_only)
        cloud.addWidget(text(t(
            "Sharing starts off. Select the eye to choose a window, screen or region. WebRTC initialization includes the first 15 seconds. A command can include up to 8 recent frames, even briefly after stopping. Image tokens are billed separately.",
            "Показ выключен при старте. Нажмите на глаз и выберите окно, экран или область. Подключение WebRTC учитывает первые 15 секунд. Каждая команда может включать до 8 кадров даже сразу после остановки. Токены изображений оплачиваются отдельно."
        ), 12, SOFT, wrap=True))
        self.speakers = QComboBox()
        self.speakers.setMaxVisibleItems(10)
        for voice in VOICES:
            self.speakers.addItem(live_name(voice), voice)
        self.speakers.setCurrentIndex(max(0, self.speakers.findData(self.store.get("voice.live", "marin"))))
        self.speakers.currentIndexChanged.connect(self.change_live)
        row = box(row=True, gap=8)
        row.addWidget(self.speakers, 1)
        self.audition = button(
            "play",
            t("Preview voice", "Прослушать голос"),
            self.play_live,
            style="neutral",
            size=34,
            color=MINT,
        )
        self.audition.setFixedWidth(78)
        row.addWidget(self.audition)
        cloud.addLayout(row)
        self.demo_note = text("", 12, SOFT, wrap=True)
        cloud.addWidget(self.demo_note)
        self.sample.changed.connect(self.sample_state)
        self.sample.failed.connect(self.demo_note.setText)
        row = box(row=True, gap=8)
        label = t("Command model", "Модель для команд")
        row.addWidget(text(label, 14, TEXT, True))
        self.commands = QComboBox()
        self.commands.setAccessibleName(label)
        for model_id, model in COMMAND_MODELS.items():
            self.commands.addItem(model.title, model_id)
        self.commands.setCurrentIndex(self.commands.findData(selected_command_model(self.store)))
        self.commands.currentIndexChanged.connect(self.change_commands)
        row.addWidget(self.commands, 1)
        cloud.addLayout(row)
        self.rate = text("", 12, SOFT, wrap=True)
        self.show_rate()
        cloud.addWidget(self.rate)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setMaxLength(2048)
        self.key.setAccessibleName("OpenAI API key")
        cloud.addWidget(self.key)
        actions = box(row=True, gap=4)
        actions.addWidget(
            button(
                "save",
                t("Save key", "Сохранить ключ"),
                self.save,
                label=t("  Save key", "  Сохранить ключ"),
                style="neutral",
            )
        )
        self.remove = button(
            "close",
            t("Remove key", "Удалить ключ"),
            self.forget,
            label=t("  Remove", "  Удалить"),
            style="compact",
        )
        actions.addWidget(self.remove)
        actions.addStretch()
        cloud.addLayout(actions)
        self.reload_key()
        layout.addWidget(self.live_page)
        layout.addWidget(line())
        row = box(row=True, gap=6)
        row.addWidget(text(t("Dictation language", "Язык диктовки"), 14, TEXT, True))
        self.lang = QComboBox()
        for key, pack in PACKS.items():
            self.lang.addItem(pack.label, key)
        self.lang.setCurrentIndex(self.lang.findData(selected_language(self.store)))
        self.lang.currentIndexChanged.connect(self.refresh)
        row.addWidget(self.lang, 1)
        self.retrieve = button(
            "down", t("Get language", "Загрузить язык"), self.fetch, label="  ", style="neutral", color=MINT
        )
        row.addWidget(self.retrieve)
        layout.addLayout(row)
        self.info = text("", 13, SOFT, wrap=True)
        layout.addWidget(self.info)
        self.local_page, local = panel(gap=8)
        row = box(row=True, gap=8)
        self.voices = QComboBox()
        self.voices.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.voices.currentIndexChanged.connect(self.select)
        row.addWidget(self.voices, 1)
        self.play = button(
            "play", t("Preview voice", "Прослушать голос"), self.read, style="neutral", size=34, color=MINT
        )
        row.addWidget(self.play)
        local.addLayout(row)
        self.get_voice = button(
            "plus",
            t("Windows speech settings", "Параметры речи Windows"),
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:speech")),
            label=t("  Add a voice in Windows", "  Добавить голос в параметрах Windows"),
            style="nav",
            color=MINT,
        )
        local.addWidget(self.get_voice)
        cut = QCheckBox(t("Interrupt by speaking", "Перебивать голосом"))
        cut.setChecked(self.store.get("voice.interrupt", True))
        cut.toggled.connect(lambda v: self.store.set("voice.interrupt", v))
        local.addWidget(cut)
        local.addWidget(
            text(
                t(
                    "Listen during replies. Say “Task status”, “Stop the task”, or correct a running Codex or Claude task. Hanging up leaves work running.",
                    "Микрофон включён во время ответа. Скажите «Статус задачи», «Останови задачу» или уточните задание в Codex и Claude. Завершение разговора оставит задачу в чате.",
                ),
                12,
                SOFT,
                wrap=True,
            )
        )
        policy = QComboBox()
        for name, title in [
            ("standard", t("Automatic in standard chats", "После паузы в обычном чате")),
            ("manual", t("Always press Send", "Только по кнопке «Отправить»")),
            ("auto", t("Automatic in all chats", "После паузы во всех чатах")),
        ]:
            policy.addItem(title, name)
        policy.setCurrentIndex(max(0, policy.findData(self.store.get("voice.policy", "standard"))))
        local.addWidget(policy)
        self.policy_note = text("", 12, GOLD, wrap=True)
        local.addWidget(self.policy_note)
        self.set_note(policy.currentData())
        policy.currentIndexChanged.connect(lambda _: self.set_policy(policy.currentData()))
        layout.addWidget(self.local_page)
        from windows.consent import CloudSwitch

        self.consent = CloudSwitch(host)
        layout.addWidget(self.consent)
        layout.addStretch()
        self.refresh()
        self.choose(self.store.get("voice.mode", "local"), save=False)
        if host.voice_active() or host.dictation:
            layout.insertWidget(
                1,
                text(
                    t(
                        "Finish the current voice session to change these settings.",
                        "Чтобы изменить параметры, завершите разговор или диктовку.",
                    ),
                    13,
                    GOLD,
                    wrap=True,
                ),
            )
            self.setEnabled(False)

    def stop_samples(self):
        self.sample.stop()
        if self.preview:
            self.preview.stop()
        if self.host.sample_owner is self:
            self.host.sample_owner = None

    def sample_state(self):
        voice, lang = self.speakers.currentData(), self.lang.currentData()
        paid = self.sample.billable(voice, lang)
        active = self.sample.active
        self.audition.setIcon(icon("stop" if active else "play", MINT))
        self.audition.setText("  API" if paid and not active else "")
        hint = t("Preview voice", "Прослушать голос")
        if active:
            hint = t("Stop preview", "Остановить пример")
            detail = (
                t("Playing example…", "Воспроизвожу пример…")
                if self.sample.playback.output
                else t("Preparing example…", "Готовлю пример…")
            )
        elif paid:
            hint = t("Paid API preview", "Платный пример через API")
            detail = t(
                "Generate a sample via the paid API after confirmation.",
                "Создать платный пример через API можно только после подтверждения.",
            )
        elif voice in self.sample.public:
            detail = t("Listen to an OpenAI recording for free.", "Бесплатно прослушайте запись OpenAI.")
        else:
            detail = t("Replay your sample for free.", "Повторное прослушивание бесплатно.")
        self.audition.setToolTip(hint)
        self.audition.setAccessibleName(hint)
        self.demo_note.setText(detail)

    def show_rate(self):
        model = COMMAND_MODELS[self.commands.currentData()]
        self.rate.setText(
            t(
                f"Per 1M tokens · {model.input_price} input · {model.output_price} output. "
                "Standard rates without caching (Dec 2026). Tasks keep their chat model.",
                f"За 1 млн токенов · {model.input_price.replace('.', ',')} за ввод · "
                f"{model.output_price.replace('.', ',')} за вывод. Тарифы без кэша за декабрь 2026. "
                "Задачи выполняет модель чата.",
            )
        )

    def change_commands(self, *_):
        choice = self.commands.currentData()
        if self.host.voice_active() or self.host.dictation or choice not in COMMAND_MODELS:
            with QSignalBlocker(self.commands):
                self.commands.setCurrentIndex(self.commands.findData(selected_command_model(self.store)))
            return
        self.store.set("voice.commandModel", choice)
        self.show_rate()

    def change_live(self, *_):
        self.stop_samples()
        self.store.set("voice.live", self.speakers.currentData())

    def play_live(self):
        if self.sample.active:
            return self.stop_samples()
        voice, lang = self.speakers.currentData(), self.lang.currentData()
        paid = self.sample.billable(voice, lang)
        if paid:
            if not self.store.get("consent") or not self.vault.has("live"):
                self.demo_note.setText(
                    t(
                        "Add your API key and allow cloud processing.",
                        "Добавьте ключ API и разрешите облачную обработку.",
                    )
                )
                return
            if not ask(
                self,
                t("Generate a paid API preview?", "Создать пример через платный API?"),
                live_name(voice)
                + " · "
                + t(
                    "One GPT Live 1.2 session at API rates, up to 10 seconds. Only a sample phrase, no microphone or chats. Replay the generated clip for free.",
                    "Один сеанс GPT Live 1.2 по тарифу API, до 10 секунд. Только тестовая фраза, без микрофона и чатов. Повторное прослушивание бесплатно.",
                ),
                ok=t("Generate preview", "Создать пример"),
            ):
                return
        if (
            not self.isVisible()
            or not self.cloud.isChecked()
            or (voice, lang) != (self.speakers.currentData(), self.lang.currentData())
        ):
            return
        self.host.stop_samples()
        if self.host.reader:
            self.host.reader.stop()
        self.host.sample_owner = self
        self.sample.play(voice, lang, confirmed=paid)

    def choose(self, mode, save=True):
        active = mode == "live"
        self.local.setChecked(not active)
        self.cloud.setChecked(active)
        self.live_page.setVisible(active)
        self.local_page.setVisible(not active)
        self.explain.setText(
            t(
                "OpenAI receives audio, shared video and requested task data. API rates are $0.05/min for voice, $0.07/min with video. Commands are extra. Changes apply to the next call.",
                "OpenAI получает звук, показанное видео и запрошенные данные задач. Голос стоит $0,05/мин, с видео $0,07/мин. Команды оплачиваются отдельно. Выбор действует со следующего звонка.",
            )
            if active
            else t(
                "Recognition and playback use your PC. Text goes to the chat model, with its own limits and pricing.",
                "Речь распознаётся и озвучивается на компьютере. Текст получает модель чата с её лимитами и тарифами.",
            )
        )
        self.stop_samples()
        if save:
            if not active:
                self.quiet_once.setChecked(False)
            self.store.set("voice.mode", mode)

    def refresh(self, *_):
        self.stop_samples()
        lang = self.lang.currentData()
        pack = PACKS[lang]
        if _:
            self.store.set("voice.language", lang)
        installed = pack.available(self.store.profile.root)
        self.retrieve.setVisible(not installed)
        self.retrieve.setText(f"  {round(pack.size / 1024**2)} " + t("MB", "МБ"))
        self.retrieve.setToolTip(t("Download from alphacephei.com", "Загрузить с alphacephei.com"))
        self.info.setText(
            t(
                "Offline recognition is ready. Dictation only edits your draft.",
                "Распознавание доступно офлайн. Диктовка меняет только черновик.",
            )
            if installed
            else t(
                "Download the Vosk language pack once for offline dictation and free voice.",
                "Для диктовки и бесплатного голоса загрузите пакет Vosk один раз. Дальше распознавание работает офлайн.",
            )
        )
        if self.preview:
            self.preview.stop()
            self.preview.deleteLater()
        current = self.store.get(speaker_key(lang), "")
        self.preview = Speaker(self, pack, current)
        self.preview.failed.connect(self.info.setText)
        self.voices.blockSignals(True)
        self.voices.clear()
        self.voices.addItem(
            t("System voice", "Системный голос")
            if self.preview.choices
            else t("No installed voice", "Нет установленного голоса"),
            "",
        )
        for voice in self.preview.choices:
            self.voices.addItem(voice.name(), voice.name())
        self.voices.setCurrentIndex(max(0, self.voices.findData(current)))
        self.voices.blockSignals(False)
        self.voices.setEnabled(bool(self.preview.choices))
        self.play.setEnabled(bool(self.preview.choices))
        self.get_voice.setVisible(not self.preview.choices)

    def select(self, index):
        if self.preview:
            self.preview.stop()
        self.store.set(speaker_key(self.lang.currentData()), self.voices.currentData())
        if self.preview:
            self.preview.choose(self.voices.currentData())

    def read(self):
        if self.preview.busy:
            return self.preview.stop()
        if self.host.voice_active() or self.host.dictation:
            return
        self.host.stop_samples()
        if self.host.reader:
            self.host.reader.stop()
        self.host.sample_owner = self
        self.preview.say(
            {
                "ru": "Привет! Чем займёмся сегодня?",
                "en": "Hello! What shall we work on today?",
                "uk": "Привіт! Чим займемося сьогодні?",
            }[self.lang.currentData()]
        )

    def set_note(self, key):
        self.policy_note.setText(
            {
                "standard": t(
                    "Full access and API chats require Send.",
                    "В чатах с полным доступом и через API нажмите «Отправить».",
                ),
                "manual": t(
                    "Review every message before sending.", "Проверяйте текст перед каждой отправкой."
                ),
                "auto": t(
                    "Any recognized speech can start a paid or full-access task.",
                    "Любая распознанная фраза может запустить задачу с полным доступом или через платный API.",
                ),
            }[key]
        )

    def set_policy(self, key):
        self.store.set("voice.policy", key)
        self.set_note(key)

    def fetch(self):
        if self.download:
            self.download.set()
            return
        pack = PACKS[self.lang.currentData()]
        root = self.store.profile.root
        stop = self.download = threading.Event()
        self.destroyed.connect(lambda *_: stop.set())
        self.lang.setEnabled(False)
        progress = self.progress = [0]
        self.check_timer.start()
        self.retrieve.setText(t("  Cancel", "  Отмена"))

        def done(_, error):
            self.check_timer.stop()
            self.lang.setEnabled(True)
            self.download = None
            self.refresh()
            if error and not stop.is_set():
                self.info.setText(
                    t(
                        "Download failed. Check connectivity and available space.",
                        "Загрузка не удалась. Проверьте сеть и свободное место.",
                    )
                )

        Background(
            self,
            lambda: install(root, pack, progress=lambda n: progress.__setitem__(0, n), cancelled=stop.is_set),
            done,
        )

    def progress_label(self):
        self.info.setText(
            t("Downloading and verifying…  ", "Загружаю и проверяю…  ") + str(self.progress[0]) + "%"
        )

    def reload_key(self):
        saved = self.vault.has("live")
        self.key.clear()
        self.key.setPlaceholderText(
            t("Key saved in Windows", "Ключ сохранён в Windows") if saved else "OpenAI API key"
        )
        self.remove.setEnabled(saved)

    def save(self):
        value = self.key.text().strip()
        if not value or any(not 32 < ord(c) < 127 for c in value):
            return warn(self, t("Check your API key.", "Проверьте API-ключ."))
        try:
            self.vault.put("live", value)
        except (OSError, ValueError) as exc:
            return warn(self, exc)
        self.reload_key()

    def forget(self):
        if ask(
            self,
            t("Remove GPT Live key?", "Удалить ключ GPT Live?"),
            t("This only removes your local copy.", "Будет удалена только локальная копия."),
        ):
            self.vault.delete("live")
            self.reload_key()

    def hideEvent(self, event):
        self.stop_samples()
        super().hideEvent(event)
