"""Always-detachable voice panel. Session lifetime is independent of chat windows."""

from __future__ import annotations

import time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QDialog
from shiboken6 import isValid

from windows.audio import Speaker
from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Elide,
    box,
    button,
    icon,
    panel,
    report,
    text,
    warn,
)
from windows.language import t
from windows.language_packs import PACKS
from windows.live import COMMAND_MODELS, Live, selected_command_model
from windows.live_screen import ScreenCard, interrupts_capture
from windows.local_voice import Dictation, LocalVoice, spoken_markdown
from windows.orbit import Orb
from windows.panes import fit_rect
from windows.voice_preferences import live_name, selected_language, speaker_key


def round_control(name, title, callback, size=46, red=False):
    b = button(name, title, callback, size=size, color=TEXT, pixels=29 if red else int(size * 0.48))
    bg, hover = ("#fe525f", "#ff747c") if red else ("#202430", "#373d4b")
    b.setStyleSheet(
        "QPushButton{background:"
        + bg
        + ";border-radius:"
        + str(size // 2)
        + "px;border:1px solid rgba(255,255,255,37);}"
        "QPushButton:hover,QPushButton:focus{background:" + hover + ";border-color:#72cce6;}"
        "QPushButton:disabled{background:#12151d;border-color:#1e232e;}"
    )
    return b


class VoicePanel(QDialog):
    def __init__(self, host, key, *, demo=False):
        super().__init__(None, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.host, self.key, self.store = host, key, host.store
        self.closed = False
        self.demo = demo
        self.channel = None
        self.transcript = []
        self.muted = False
        self.pending = ""
        self.message = ""
        self.latest = ""
        self.drag = None
        self.compact = False
        self.phase = "connecting"
        self.lang = selected_language(self.store)
        self.pack = PACKS[self.lang]
        self.local = self.store.get("voice.mode", "local") != "live"
        self.replies_muted = not self.local and bool(getattr(host, "quiet_next_live", False))
        self.command_model = selected_command_model(self.store) if not self.local else None
        self.setWindowTitle(t("Proto-Mind voice", "Голос Proto-Mind"))
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        screen = host.screen().availableGeometry()
        preferred = QRect(screen.right() - 448, screen.center().y() - 279, 414, 558)
        position = fit_rect(self.store.get("voice.frame"), preferred)
        self.setFixedSize(414, min(558, position.height()))
        self.move(position.topLeft())
        self.main = box(self, margin=(21, 18, 21, 14), gap=6)
        bar = box(row=True, gap=6)
        items = box(gap=3)
        title = box(row=True, gap=6)
        symbol = text("")
        symbol.setPixmap(icon("audio", MINT).pixmap(18, 18))
        title.addWidget(symbol)
        title.addWidget(text(t("PC voice", "Голос ПК") if self.local else "GPT Live 1.2", 15, TEXT, True))
        name = (
            (self.store.get(speaker_key(self.lang), "") or "Windows")
            if self.local
            else live_name(self.store.get("voice.live", "marin"))
        )
        self.speaker_name = name
        self.speaker_label = Elide(name, size=13, color=SOFT)
        title.addWidget(self.speaker_label, 1)
        items.addLayout(title)
        chat = self.store.chat(key)
        target = chat.title or t("New chat", "Новый чат")
        subtitle = Elide(("●   " if chat.full else "") + target, size=12, color=GOLD if chat.full else SOFT)
        subtitle.setToolTip(target)
        items.addWidget(subtitle)
        bar.addLayout(items, 1)
        self.started = 0.0
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)
        self.clock = text("00:00", 13, TEXT, True)
        bar.addWidget(self.clock)
        if hasattr(host, "duck"):
            self.walk_button = round_control("duck", t("Let Duck roam", "Отпустить Уточку гулять"),
                                             lambda: host.duck.set_walking(not host.duck.walking), 32)
            bar.addWidget(self.walk_button)
        bar.addWidget(round_control("settings", t("Voice settings", "Настройки голоса"), self.settings, 32))
        self.shrink = round_control("shrink", t("Fold into the cube", "Свернуть в куб"), self.collapse, 32)
        bar.addWidget(self.shrink)
        self.main.addLayout(bar)
        self.orb = Orb()
        self.orb.setMinimumHeight(105)
        self.main.addWidget(self.orb, 1)
        self.duck_picture = None
        if hasattr(host, "duck"):
            host.duck.changed.connect(self.sync_character)
            self.sync_character()
        self.screen_card = None
        if not self.local and not self.store.get("voice.audioOnly", False):
            self.screen_card = ScreenCard(self)
            self.main.addWidget(self.screen_card, 1)
        self.title = text("", 22, TEXT, True)
        self.title.setAlignment(Qt.AlignCenter)
        self.detail = text("", 14, "#c7cfdf", wrap=True)
        self.detail.setAlignment(Qt.AlignCenter)
        self.detail.setFixedHeight(50)
        self.main.addWidget(self.title)
        self.main.addWidget(self.detail)
        self.tools, actions = panel(row=True, gap=8)
        self.skip = button(
            "stop",
            t("Skip speech", "Пропустить озвучку"),
            lambda: self.channel.skip(),
            label=t("  Skip", "  Пропустить"),
            style="neutral",
        )
        self.send = button(
            "send",
            t("Send", "Отправить"),
            lambda: self.channel.send(),
            label=t("  Send", "  Отправить"),
            style="primary",
            color="#102328",
        )
        self.discard = button(
            "close",
            t("Discard phrase", "Удалить фразу"),
            lambda: self.channel.discard(),
            label=t("  Clear", "  Очистить"),
            style="neutral",
        )
        actions.addStretch()
        actions.addWidget(self.skip)
        actions.addWidget(self.discard)
        actions.addWidget(self.send)
        actions.addStretch()
        self.main.addWidget(self.tools)
        self.controls = box(row=True, gap=23 if self.local else 16)
        self.mic = round_control("mic", t("Mute microphone", "Выключить микрофон"), self.mute)
        self.end = round_control("hangup", t("End conversation", "Завершить разговор"), self.close, 60, True)
        self.log = round_control(
            "chats", t("Conversation transcript", "Расшифровка разговора"), self.read_log
        )
        self.log.setEnabled(False)
        self.controls.addStretch()
        if self.screen_card:
            self.eye = round_control("eye", t("Share screen", "Показать экран"), self.screen_card.toggle)
            self.eye.setEnabled(False)
            self.controls.addWidget(self.eye)
            self.screen_card.changed.connect(self.sharing_changed)
        self.controls.addWidget(self.mic)
        self.controls.addWidget(self.end)
        self.reply_button = None
        if not self.local:
            self.reply_button = round_control("replySpeaker", self.reply_action(), self.toggle_replies)
            self.controls.addWidget(self.reply_button)
            self.refresh_reply_button()
        self.controls.addWidget(self.log)
        self.controls.addStretch()
        self.main.addLayout(self.controls)
        self.footer = text(
            t("Local speech   ·   Chat model limits apply", "Локальный голос   ·   Действуют лимиты модели")
            if self.local
            else t("Commands via {}   ·   API billing", "Команды через {}   ·   Оплата по API").format(
                COMMAND_MODELS[self.command_model].title
            ),
            12,
            SOFT,
            wrap=True,
        )
        self.footer.setFixedHeight(31)
        self.footer.setAlignment(Qt.AlignCenter)
        self.main.addWidget(self.footer)
        self.base_footer = self.footer.text()
        self.show_phase("connecting")

    def begin(self):
        if self.closed or self.demo:
            return
        try:
            if self.local:
                self.channel = LocalVoice(self.host, self.key, self, self.lang, self.pack)
                self.channel.draft.connect(self.draft)
            else:
                self.channel = Live(self.host, self.key, self)
                self.channel.set_replies_muted(self.replies_muted)
                if self.screen_card:
                    self.channel.video.connect(self.screen_card.feedback)
                self.channel.ended.connect(lambda: self.show_phase("ended"))
            self.channel.phase.connect(self.show_phase)
            self.channel.meter.connect(self.orb.meter)
            self.channel.caption.connect(self.append)
            self.channel.activity.connect(self.notice)
            self.channel.failed.connect(self.failure)
            if self.local:
                self.channel.start()
            else:
                self.channel.connect(self.store.get("voice.live", "marin"), self.lang, self.command_model)
        except (OSError, ValueError, RuntimeError) as exc:
            self.failure(str(exc))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = QLinearGradient(0, 0, self.width() * 0.43, self.height())
        g.setColorAt(0, QColor("#181f2c"))
        g.setColorAt(0.6, QColor("#0c121f"))
        g.setColorAt(1, QColor("#090d17"))
        p.setBrush(g)
        p.setPen(QPen(QColor("#323b48"), 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 21, 21)
        p.end()

    def sync_character(self):
        walking = self.host.duck.walking
        self.walk_button.setVisible(self.host.duck.visitor is None)
        walk_hint = t("End Duck’s walk", "Завершить прогулку") if walking else t("Let Duck roam", "Отпустить Уточку гулять")
        self.walk_button.setToolTip(walk_hint)
        self.walk_button.setAccessibleName(walk_hint)
        self.walk_button.setIcon(icon("duck", GOLD if walking else TEXT, 16))
        # Retain the voice meter even when the visible performer is Duck.
        show = self.host.duck.on_desktop and not self.host.cube.enabled_mode
        if show and self.duck_picture is None:
            from windows.duck import DuckPicture
            self.duck_picture = DuckPicture(self.host.duck, parent=self)
            self.duck_picture.setMinimumHeight(105)
            self.duck_picture.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.duck_picture.broken.connect(self.sync_character)
            self.main.insertWidget(self.main.indexOf(self.orb) + 1, self.duck_picture, 1)
        if self.duck_picture is not None:
            show = show and not self.duck_picture.dead
            self.duck_picture.setVisible(show)
        self.orb.setVisible(not show)

    def tick(self):
        elapsed = int(time.monotonic() - self.started)
        self.clock.setText(f"{elapsed // 60:02}:{elapsed % 60:02}")

    def show_phase(self, phase):
        if self.closed:
            return
        self.phase = phase
        if phase in ("ended", "error"):
            self.timer.stop()
            if self.screen_card:
                self.screen_card.available = False
                self.screen_card.stop()
        elif phase != "connecting" and not self.started:
            self.started = time.monotonic()
            self.timer.start()
        self.orb.state(phase)
        titles = {
            "listening": t("Listening", "Слушаю"),
            "speaking": t("Speaking", "Говорю"),
            "thinking": t("Working", "Думаю"),
            "paused": t("Mic off", "Микрофон выключен"),
            "connecting": t("Connecting…", "Подключаюсь…"),
            "error": t("Check voice", "Проверьте голос"),
            "ended": t("Conversation ended", "Разговор завершён"),
        }
        self.title.setText(titles.get(phase, ""))
        self.mic.setEnabled(phase not in ("connecting", "ended", "error"))
        self.shrink.setEnabled(phase not in ("ended", "error"))
        if self.reply_button is not None:
            self.reply_button.setEnabled(phase not in ("ended", "error"))
        if self.screen_card:
            self.eye.setEnabled(self.screen_card.allowed())
        self.render()
        self.host.cube.refresh()

    def notice(self, value):
        self.message = value
        self.render()

    def draft(self, value):
        self.pending = value
        if not value:
            self.message = ""
        self.render()
        if self.compact:
            self.host.cube.sync_controls()

    def sharing_changed(self):
        if self.closed:
            return
        screen = self.screen_card
        showing = screen.sharing
        self.eye.setEnabled(screen.allowed())
        self.eye.setIcon(icon("stop" if showing else "eye" if screen.stage == "off" else "close",
                              GOLD if showing else MINT, 22))
        label = (t("Stop sharing", "Остановить показ") if showing else
                 t("Share a window, screen or region", "Показать окно, экран или область")
                 if screen.stage == "off" else t("Cancel sharing", "Отменить показ"))
        self.eye.setAccessibleName(label)
        self.eye.setToolTip(label)
        self.footer.setText(
            t("Video + voice $0.07/min · No system audio\nCommand model charges are separate.",
              "С видео $0,07/мин · Без системного звука\nКоманды и токены изображений оплачиваются отдельно.")
            if showing or screen.stage == "preview" else self.base_footer
        )
        self.host.cube.sync_controls()
        self.render()

    def render(self):
        speaking = self.local and self.phase == "speaking"
        ready = bool(self.pending and self.phase in ("paused", "listening"))
        self.send.setVisible(ready)
        self.discard.setVisible(ready)
        self.skip.setVisible(speaking)
        self.tools.setVisible(ready or speaking)
        if self.compact and self.phase in ("error", "ended"):
            self.restore()
        if self.phase in ("error", "ended"):
            value = self.message or t(
                "Close this window to start again.", "Закройте окно, чтобы начать заново."
            )
        elif self.pending:
            value = self.pending
        elif self.message:
            value = self.message
        elif self.phase == "speaking":
            value = self.latest or t("You can interrupt me.", "Можно перебить меня.")
        elif self.phase == "thinking":
            value = t("Waiting for the chat model…", "Жду ответ модели чата…")
        elif self.phase == "paused":
            value = t("Unmute to continue.", "Чтобы продолжить, включите микрофон.")
        elif self.local and self.phase == "listening" and self.key in self.host.tasks.running:
            value = t(
                "Say “Task status”, “Stop the task”, or give a correction.",
                "Скажите «Статус задачи», «Останови задачу» или уточните задание.",
            )
        elif self.local and self.phase == "listening":
            value = (
                t("I'll send your words after a pause.", "Отправлю реплику после паузы.")
                if not self.channel or self.channel.automatic()
                else t("Press Send when you're ready.", "Когда закончите, нажмите «Отправить».")
            )
        elif self.local:
            value = t("Starting offline recognition…", "Включаю распознавание…")
        else:
            value = self.latest or (
                t("Speak as usual. Replies stay in the transcript.", "Говорите как обычно. Ответы видны в расшифровке.")
                if self.replies_muted else t("Talk naturally. You can interrupt.", "Говорите как обычно. Можно перебивать.")
            )
        card = self.screen_card
        if card and self.phase not in ("error", "ended"):
            if card.stage == "preview":
                value = t("OpenAI gets video. Each command may include up to 8 frames, even just after stopping.",
                          "OpenAI получит видео. До 8 кадров в каждой команде, даже сразу после остановки.")
            elif card.sharing:
                value = (t("Mic off. Video continues.", "Микрофон выключен. Показ продолжается.") if self.muted else
                         t("Stop sharing without ending the call.", "Можно остановить показ и продолжать разговор."))
            elif card.stage == "choosing":
                value = t("Review the local preview before sharing.", "Перед показом проверьте изображение.")
            elif card.notice and not self.message:
                value = card.notice
        self.detail.setToolTip(value[:1800])
        short = " ".join(value.split())
        maximum = 86
        self.detail.setText(
            short
            if len(short) <= maximum
            else ("…" + short[-maximum:] if self.pending or self.replies_muted else short[:maximum] + "…")
        )

    def failure(self, value):
        if self.channel:
            self.channel.close()
        self.message = str(value)
        self.show_phase("error")

    def reply_action(self):
        return (
            t("Unmute replies", "Включить звук ответов")
            if self.replies_muted else t("Mute replies", "Выключить звук ответов")
        )

    def refresh_reply_button(self):
        if self.reply_button is None:
            return
        hint = self.reply_action()
        self.reply_button.setIcon(icon("replySilent" if self.replies_muted else "replySpeaker",
                                       GOLD if self.replies_muted else TEXT, 22))
        self.reply_button.setAccessibleName(hint)
        self.reply_button.setToolTip(hint)
        self.speaker_label.setText(t("Replies muted", "Без звука") if self.replies_muted else self.speaker_name)

    def toggle_replies(self):
        if self.local or self.closed or self.phase in ("error", "ended"):
            return
        quiet = not self.replies_muted
        if self.channel and not self.channel.set_replies_muted(quiet):
            self.host.toast(t("Could not enable the speaker. The call is still muted.",
                              "Не удалось включить динамик. Ответы остаются без звука."), self)
            return
        self.replies_muted = quiet
        self.refresh_reply_button()
        self.render()
        self.host.cube.sync_controls()

    def mute(self):
        if not self.channel:
            return
        self.muted = not self.muted
        self.mic.setIcon(icon("mute" if self.muted else "mic", GOLD if self.muted else TEXT, 22))
        hint = (
            t("Unmute microphone", "Включить микрофон")
            if self.muted
            else t("Mute microphone", "Выключить микрофон")
        )
        self.mic.setToolTip(hint)
        self.mic.setAccessibleName(hint)
        self.channel.mute(self.muted)
        self.host.cube.sync_controls()

    def append(self, role, value, combine=False):
        if combine and self.transcript and self.transcript[-1][0] == role:
            self.transcript[-1] = (role, (self.transcript[-1][1] + value)[-6000:])
        else:
            self.transcript.append((role, value[:6000]))
        while len(self.transcript) > 80 or sum(len(x[1]) for x in self.transcript) > 24000:
            self.transcript.pop(0)
        self.latest = self.transcript[-1][1]
        self.log.setEnabled(True)
        self.render()

    def read_log(self):
        rows = [
            (t("You", "Вы") if role == "me" else "Proto-Mind") + "\n" + value
            for role, value in self.transcript
        ]
        report(
            self, t("Conversation transcript", "Расшифровка разговора"), "\n\n".join(rows), size=(480, 540)
        )

    def settings(self):
        if self.channel:
            self.channel.close()
        self.host.cube.hold()
        self.close()
        self.host.settings(self.host, "voice")

    def collapse(self):
        if self.compact or self.closed or self.phase in ("error", "ended"):
            return
        if self.screen_card and not self.screen_card.sharing:
            self.screen_card.stop()
        self.compact = True
        self.host.cube.fold_voice(self)
        self.hide()

    def restore(self):
        if self.closed:
            return
        self.host.cube.release_voice(self)
        self.compact = False
        self.move(fit_rect(None, QRect(self.pos(), self.size())).topLeft())
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def reject(self):
        # Escape must never hide an open microphone without a visible control.
        if self.phase in ("error", "ended"):
            self.close()
        else:
            self.collapse()

    def nativeEvent(self, kind, message):
        card = getattr(self, "screen_card", None)
        if card and card.watched is not None and kind == "windows_generic_MSG" and message:
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            if interrupts_capture(msg.message, msg.wParam):
                card.stop()
        return super().nativeEvent(kind, message)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.windowHandle() and self.windowHandle().startSystemMove():
                return
            self.drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            self.move(event.globalPosition().toPoint() - self.drag)

    def mouseReleaseEvent(self, event):
        self.drag = None

    def closeEvent(self, event):
        if not self.closed:
            self.closed = True
            if self.screen_card:
                self.screen_card.stop()
            self.timer.stop()
            self.host.cube.release_voice(self)
            if self.channel:
                self.channel.close()
            self.store.set("voice.frame", [self.x(), self.y(), 414, 558])
            if self.host.voice is self:
                self.host.voice = None
            self.host.cube.refresh()
        event.accept()


class Voices:
    def install_voice(self):
        self.quiet_next_live = False
        self.dictation = None
        self.reader = None
        self.voice_samples = {}
        self.sample_owner = None

    def set_quiet_next_live(self, value):
        if self.voice_active():
            return
        self.quiet_next_live = bool(value)
        self.sidebar.voice_indicator(self.quiet_next_live)
        self.cube.sync_controls()

    def reply_sound_action(self, menu):
        from windows.design import action

        if self.voice_active():
            call = self.voice
            if not call.local:
                action(menu, "replySpeaker" if call.replies_muted else "replySilent",
                       call.reply_action(), call.toggle_replies)
        elif self.store.get("voice.mode", "local") == "live":
            action(menu, "replySilent", t("Mute replies for the next call", "Следующий звонок без звука"),
                   lambda: self.set_quiet_next_live(not self.quiet_next_live),
                   checked=self.quiet_next_live)

    def stop_samples(self):
        owner, self.sample_owner = self.sample_owner, None
        if owner and isValid(owner):
            owner.stop_samples()

    def voice_active(self):
        return bool(self.voice and self.voice.phase not in ("error", "ended") and not self.voice.closed)

    def stop_voice(self):
        self.stop_samples()
        self.stop_dictation()
        if self.reader:
            self.reader.stop()
        if self.voice:
            self.voice.close()

    def configure_voice(self, parent):
        self.cube.hold()
        self.settings(parent if parent.isVisible() else self, "voice")

    def voice_for(self, key, parent):
        if hasattr(self, "duck") and self.duck.present:
            self.duck.action("idle", False)
        if self.voice and self.voice_active():
            self.voice.restore()
            return
        self.stop_voice()
        live = self.store.get("voice.mode") == "live"
        if live:
            if not self.store.get("consent") or not self.tasks.vault.has("live"):
                return self.configure_voice(parent)
        else:
            if not PACKS[selected_language(self.store)].available(self.store.profile.root):
                return self.configure_voice(parent)
            if not self.ready(key, parent):
                self.cube.hold()
                return
        self.voice = VoicePanel(self, key)
        if live and self.quiet_next_live:
            self.quiet_next_live = False
            self.sidebar.voice_indicator(False)
        self.voice.show()
        self.voice.raise_()
        QTimer.singleShot(0, self.voice, self.voice.begin)
        self.cube.refresh()

    def mic_feedback(self):
        for p in self.panes:
            active = bool(self.dictation and self.dictation.key == p.chat.key)
            p.chat.mic.setIcon(icon("stop" if active else "mic", GOLD if active else SOFT))
            name = t("Stop dictation", "Завершить диктовку") if active else t("Dictate", "Диктовка")
            p.chat.mic.setToolTip(name)
            p.chat.mic.setAccessibleName(name)

    def dictate(self, key, view):
        self.stop_samples()
        if self.dictation:
            if self.dictation.key == key:
                return self.dictation.flush()
            self.stop_dictation()
        if self.reader:
            self.reader.stop()
        if self.voice_active():
            return self.toast(t("End the voice call first.", "Сначала завершите разговор."), view)
        pack = PACKS[selected_language(self.store)]
        if not pack.available(self.store.profile.root):
            return self.configure_voice(view)
        self.dictation = Dictation(self, key, view, pack)
        self.dictation.start()

    def stop_dictation(self, view=None):
        active = getattr(self, "dictation", None)
        if active and (view is None or active.view is view or active.key == view.key):
            active.stop()

    def read_aloud(self, parent, value):
        self.stop_samples()
        if self.voice_active() or self.dictation:
            return self.toast(
                t("Finish your voice session first.", "Сначала завершите голосовой сеанс."), parent
            )
        if self.reader:
            reading = self.reader.busy
            self.reader.stop()
            self.reader.deleteLater()
            self.reader = None
            if reading:
                return
        lang = selected_language(self.store)
        self.reader = Speaker(self, PACKS[lang], self.store.get(speaker_key(lang), ""))
        self.reader.failed.connect(self.toast)
        if not self.reader.synth:
            return self.configure_voice(parent)
        if hasattr(self, "duck"):
            self.duck.silence()
            self.reader.synth.sayingWord.connect(self.duck.reading_word)
        try:
            self.reader.say(spoken_markdown(value)[:12000])
        except ValueError as exc:
            warn(parent, exc)
