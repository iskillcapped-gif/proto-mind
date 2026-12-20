"""Local microphone -> offline speech recognizer -> selected chat -> Windows voice."""

from __future__ import annotations

import re
import time
from difflib import SequenceMatcher

from PySide6.QtCore import QObject, QTimer, Signal
from shiboken6 import isValid

from windows.agent import task_info
from windows.audio import Microphone, Recognition, Speaker
from windows.language import t


def spoken_markdown(value):
    value = re.sub(r"(?s)(\x60{3}|~~~).*?(?:\1|\Z)", t(" See the code in the chat. ", " Код в чате. "), value)
    value = re.sub(r"!?\[([^\[\]\n]+)]\([^\n)]*\)", r"\1", value)
    value = re.sub(r"https?://\S+", "", value)
    return " ".join(re.sub(r"(?m)^[#>| -]+|[*_\x60|]", " ", value).split()) or t(
        "See the chat.", "Ответ в чате."
    )


STOPS = {
    "stop",
    "pause",
    "wait",
    "hold on",
    "стоп",
    "подожди",
    "погоди",
    "остановись",
    "хватит",
    "пауза",
    "замолчи",
    "зачекай",
    "зупинись",
    "стій",
    "перестань",
}
UNCERTAIN = {"сто", "сотня", "one hundred", "a hundred", "100"}


def normalize(value):
    return " ".join(re.findall(r"[\w']+", value.casefold().replace("ё", "е")))


# Match the entire utterance. A bare "stop" only interrupts speech.
TASK_STATUS = {
    "статус задачи",
    "какой статус задачи",
    "как там задача",
    "что с задачей",
    "статус завдання",
    "який статус завдання",
    "як там завдання",
    "task status",
    "check task status",
    "what is the task status",
    "how is the task going",
}
TASK_STOP = {
    "останови задачу",
    "останови текущую задачу",
    "отмени задачу",
    "останови выполнение задачи",
    "зупини завдання",
    "зупини поточне завдання",
    "скасуй завдання",
    "stop the task",
    "stop task",
    "stop the current task",
    "cancel the task",
    "cancel task",
}


class Echo:
    """A local transcript guard. Never auto-submit an ambiguous interruption."""

    def __init__(self, reply):
        self.reply = normalize(reply)
        self.tokens = self.reply.split()

    def extract(self, phrase, final=False):
        normalized = normalize(phrase)
        if not normalized:
            return ""
        tokens = normalized.split()
        if " " + normalized + " " in " " + self.reply + " ":
            return ""
        # During playback the recognizer can return part of the speaker
        # sentence followed by the user's words. Retain the latter.
        prefix = 0
        for start, word in enumerate(self.tokens):
            if word != tokens[0]:
                continue
            count = 0
            for i, item in enumerate(tokens):
                if i + start >= len(self.tokens) or self.tokens[i + start] != item:
                    break
                count += 1
            prefix = max(prefix, count)
        if prefix >= 2:
            normalized = " ".join(tokens[prefix:])
            tokens = tokens[prefix:]
        if not tokens:
            return ""
        if len(tokens) == 1 and normalized not in STOPS and not final:
            return ""
        if normalized in STOPS or normalized in UNCERTAIN:
            return normalized
        if len(tokens) > 1:
            # Be conservative about speech similar to the synthesized text,
            # especially when a recognizer skipped or substituted one word.
            match = SequenceMatcher(None, self.tokens, tokens, autojunk=False).get_matching_blocks()
            if sum(block.size for block in match) / len(tokens) >= 0.78:
                return ""
        return normalized


class Dictation(QObject):
    def __init__(self, host, key, view, pack):
        super().__init__(host)
        self.host, self.key, self.view = host, key, view
        self.left = self.current = host.store.chat(key).draft
        self.closed = False
        self.flushing = False
        self.mic = Microphone(self, 16000)
        self.asr = Recognition(self)
        self.mic.audio.connect(self.asr.feed)
        self.mic.failed.connect(self.stop)
        self.asr.failed.connect(self.stop)
        self.asr.ready.connect(self.begin)
        self.asr.spoken.connect(self.spoken)
        self.asr.flushed.connect(self.stop)
        self.folder = pack.folder(host.store.profile.root)

    def start(self):
        self.host.mic_feedback()
        self.host.toast(t("Starting dictation…", "Включаю диктовку…"), self.view)
        self.asr.start(self.folder)

    def begin(self):
        if not isValid(self.view) or self.view.key != self.key or not self.view.isVisible():
            return self.stop()
        try:
            self.mic.start()
        except (OSError, RuntimeError, ValueError) as exc:
            return self.stop(str(exc))
        self.host.mic_feedback()
        self.host.toast(
            t(
                "Listening. Press the microphone again to finish.",
                "Слушаю. Чтобы закончить, нажмите на микрофон ещё раз.",
            ),
            self.view,
        )

    def spoken(self, value, final):
        if self.closed:
            return
        stored = self.host.store.chat(self.key).draft
        if not isValid(self.view) or self.view.key != self.key or stored != self.current:
            return self.stop()
        if not value.strip():
            if final:
                self.left = self.current
            return
        self.current = self.left + (" " if self.left and not self.left[-1].isspace() else "") + value.strip()
        if final:
            self.left = self.current
        self.host.store.update(self.key, draft=self.current)
        for p in self.host.panes:
            if p.chat.key == self.key:
                p.chat.refresh(self.key)
        self.host.draft_timer.start()

    def flush(self):
        if self.closed or self.flushing or not self.asr.active:
            return self.stop()
        self.flushing = True
        self.mic.stop()
        self.asr.feed(b"")
        QTimer.singleShot(1800, self, self.stop)

    def stop(self, error=""):
        if self.closed:
            return
        self.closed = True
        self.mic.stop()
        self.asr.stop()
        if self.host.dictation is self:
            self.host.dictation = None
        if not self.host.closing:
            self.host.mic_feedback()
            if error:
                self.host.toast(error)
        self.deleteLater()


class LocalVoice(QObject):
    phase = Signal(str)
    caption = Signal(str, str, bool)
    activity = Signal(str)
    draft = Signal(str)
    meter = Signal(float)
    failed = Signal(str)

    def __init__(self, host, key, parent, language, pack):
        super().__init__(parent)
        self.host, self.key, self.store, self.tasks = host, key, host.store, host.tasks
        self.target = self.binding()
        self.interrupt = self.store.get("voice.interrupt", True)
        self.policy = self.store.get("voice.policy", "standard")
        self.mic = Microphone(self, 16000)
        self.asr = Recognition(self)
        self.pack = pack
        self.speaker = Speaker(self, pack, self.store.get("voice.speaker." + language, ""))
        self.mic.failed.connect(self.abort)
        self.mic.meter.connect(self.level)
        self.mic.audio.connect(self.capture)
        self.asr.spoken.connect(self.heard)
        self.asr.failed.connect(self.abort)
        self.asr.ready.connect(self.begin)
        self.speaker.done.connect(self.reply_done)
        self.speaker.failed.connect(self.abort)
        if getattr(self.speaker, "synth", None) is not None:
            self.speaker.synth.sayingWord.connect(self.spoken_word)
        self.tasks.completed.connect(self.completed)
        self.quiet = QTimer(self, interval=1150, singleShot=True)
        self.quiet.timeout.connect(lambda: self.send(False))
        self.echo = None
        self.echo_until = 0.0
        self.started = 0.0
        self.last_loud = 0.0
        self.closed = False
        self.muted = False
        self.buffer = ""
        self.partial = ""
        self.interrupted = False
        self.turn = ""
        self.language = language
        self.heard_turn = None
        self.waiting_answer = None
        self.state = "connecting"

    def binding(self):
        chat = self.store.chat(self.key)
        if chat.archived:
            raise ValueError(t("This chat is archived.", "Чат в архиве."))
        return chat.model, chat.full, chat.workspace

    def current(self):
        try:
            return (
                not self.closed
                and self.binding() == self.target
                and (not self.target[0].cloud or self.store.get("consent", False))
            )
        except (KeyError, ValueError):
            return False

    @property
    def transcript(self):
        return (self.buffer + " " + self.partial).strip()

    def automatic(self):
        model, full, _ = self.target
        if self.interrupted and normalize(self.transcript) in UNCERTAIN:
            return False
        return self.policy == "auto" or (self.policy == "standard" and not full and model.provider != "api")

    def set_state(self, state):
        if self.closed:
            return
        self.state = state
        self.phase.emit("paused" if self.muted and state == "listening" else state)

    def start(self):
        if not self.speaker.synth:
            raise ValueError(
                t(
                    "Add a Windows voice for the selected language.",
                    "Добавьте голос Windows для выбранного языка.",
                )
            )
        self.asr.start(self.pack.folder(self.store.profile.root))

    def begin(self):
        if self.closed:
            return
        try:
            self.mic.start()
        except (ValueError, RuntimeError, OSError) as exc:
            return self.abort(str(exc))
        self.set_state("listening")

    def mute(self, value):
        if self.closed:
            return
        self.muted = self.mic.muted = value
        self.quiet.stop()
        self.asr.reset()
        if self.partial:
            self.buffer = self.transcript
            self.partial = ""
        self.set_state(self.state)

    def spoken_word(self, _word, _sentence, _start, length):
        # Word boundaries approximate mouth opening when the local TTS engine has no PCM tap.
        if not self.closed and self.state == "speaking":
            self.meter.emit(min(1.0, 0.25 + max(0, length)*0.08))

    def level(self, amplitude):
        if amplitude >= 0.05:
            self.last_loud = time.monotonic()
        if self.state == "listening":
            self.meter.emit(amplitude)

    def capture(self, pcm):
        if (
            not self.closed
            and not self.muted
            and (self.state == "listening" or self.state == "speaking" and self.interrupt)
        ):
            self.asr.feed(pcm)

    def heard(self, raw, final):
        if self.muted or self.closed or self.state not in ("listening", "speaking"):
            return
        if not self.current():
            return self.abort(
                t(
                    "Chat settings changed. Restart voice.",
                    "Параметры чата изменились. Включите голос заново.",
                )
            )
        value = raw.strip()
        now = time.monotonic()
        if self.echo and now > self.echo_until and self.state != "speaking" and not self.interrupted:
            self.echo = None
        if self.echo:
            value = self.echo.extract(value, final)
            if not value:
                if self.interrupted and final:
                    self.partial = ""
                    self.interrupted = False
                    self.draft.emit(self.transcript)
                return
            if self.state == "speaking":
                if not self.interrupt or now - self.last_loud > 2.2:
                    return
                self.speaker.stop()
                self.interrupted = True
                self.set_state("listening")
                self.echo_until = now + 1.6
        if value or final:
            self.quiet.stop()
            if value and not self.transcript:
                self.heard_turn = self.current_turn()
            self.partial = value
            if final:
                self.buffer = self.transcript
                self.partial = ""
                if self.interrupted:
                    self.echo = None
            if final and self.interrupted and normalize(self.buffer) in STOPS:
                return self.discard()
            self.draft.emit(self.transcript)
            if final and self.buffer:
                if self.automatic():
                    self.quiet.start()
                else:
                    self.activity.emit(t("Review, then press Send", "Проверьте текст и нажмите «Отправить»"))

    def clear(self):
        self.quiet.stop()
        self.heard_turn = None
        self.buffer = self.partial = ""
        self.interrupted = False
        self.asr.reset()
        self.activity.emit("")
        self.draft.emit("")

    def discard(self):
        self.clear()
        self.resume()

    def current_turn(self):
        run = self.tasks.running.get(self.key)
        return run.turn if run else None

    def local(self, en, ru, uk):
        return {"ru": ru, "uk": uk}.get(self.language, en)

    def status_line(self):
        if self.current_turn():
            return self.local("The task is running.", "Задача выполняется.", "Завдання виконується.")
        status = task_info(self.store, self.tasks, self.key)["status"]
        if status == "complete":
            return self.local("The reply is in the chat.", "Ответ уже в чате.", "Відповідь уже в чаті.")
        if status == "new":
            return self.local(
                "No task is running in this chat.",
                "Активных задач в этом чате нет.",
                "У цьому чаті немає активних завдань.",
            )
        return self.local(
            "Check the result in the chat.", "Проверьте результат в чате.", "Перевірте результат у чаті."
        )

    def send(self, explicit=True):
        if self.closed or self.state != "listening" or not self.transcript:
            return
        if not explicit and (self.muted or not self.automatic() or self.partial):
            return
        message = self.transcript
        self.quiet.stop()
        if self.interrupted and normalize(message) in STOPS:
            return self.discard()
        if not self.current():
            return self.abort(
                t(
                    "Chat settings changed. No message sent.",
                    "Параметры чата изменились. Ничего не отправлено.",
                )
            )
        if message.startswith("/"):
            self.activity.emit(
                t(
                    "Check the task in the chat. Voice message not sent.",
                    "Проверьте задачу в чате. Реплика не отправлена.",
                )
            )
            return
        heard_turn = self.heard_turn
        self.caption.emit("me", message, False)
        self.clear()
        self.echo = None
        try:
            command = normalize(message)
            if command in TASK_STATUS:
                return self.say(self.status_line())
            if self.current_turn() != heard_turn:
                return self.say(
                    self.local(
                        "The task changed. Your message wasn't sent.",
                        "Задача сменилась. Реплика не отправлена.",
                        "Завдання змінилося. Репліку не надіслано.",
                    )
                )
            if (not heard_turn and getattr(self.host, "automations", None)
                    and self.host.automations.propose(self.key, message, voice=True)):
                return self.say(self.local(
                    "Review the schedule in Automations. It starts only after saving.",
                    "Проверь расписание в автоматизациях. Оно включится после сохранения.",
                    "Перевір розклад в автоматизаціях. Він увімкнеться після збереження."))
            if command in TASK_STOP:
                if not heard_turn:
                    return self.say(
                        self.local(
                            "There is no active task to stop.",
                            "Сейчас нечего останавливать.",
                            "Зараз немає що зупиняти.",
                        )
                    )
                self.turn = ""
                self.tasks.stop(self.key)
                return self.say(
                    self.local(
                        "Cancellation requested.",
                        "Запросил остановку задачи.",
                        "Надіслано запит на зупинку завдання.",
                    )
                )
            if heard_turn:
                try:
                    self.tasks.steer(self.key, message, preserve=True)
                except ValueError:
                    return self.say(
                        self.local(
                            "This task can't take a correction right now. Your message wasn't sent.",
                            "Задача пока не принимает уточнения. Реплика не отправлена.",
                            "Завдання поки не приймає уточнень. Репліку не надіслано.",
                        )
                    )
                return self.say(
                    self.local("Correction queued.", "Уточнение в очереди.", "Уточнення в черзі.")
                )
            self.turn = self.tasks.start(self.key, message, preserve=True)
            if self.key not in self.tasks.running:
                self.completed(self.key, self.turn, "failed")
            else:
                self.set_state("listening")
        except (ValueError, RuntimeError, OSError) as exc:
            self.abort(str(exc))

    def completed(self, key, turn, status):
        if self.closed or not self.turn or turn != self.turn or key != self.key:
            return
        self.turn = ""
        rows = self.store.messages(key)
        answer = next(
            (r["text"] for r in reversed(rows) if r["turn"] == turn and r["role"] == "assistant"), ""
        )
        if status != "complete" or not answer or not self.current():
            return self.abort(
                t("Check the chat. No request was repeated.", "Проверьте ответ в чате. Запрос не повторялся.")
            )
        if self.transcript or self.state == "speaking":
            self.waiting_answer = answer
            return
        self.say(answer)

    def say(self, answer):
        self.caption.emit("pm", answer[:6000], False)
        spoken = spoken_markdown(answer)
        if len(spoken) > 1500:
            spoken = spoken[:1440].rsplit(" ", 1)[0] + t(
                ". The full response is in the chat.", ". Полный ответ в чате."
            )
        self.asr.reset()
        self.echo = Echo(spoken)
        self.last_loud = 0
        self.started = time.monotonic()
        self.set_state("speaking")
        try:
            self.speaker.say(spoken)
        except (ValueError, RuntimeError, OSError) as exc:
            self.abort(str(exc))

    def skip(self):
        if self.state == "speaking":
            self.speaker.stop()
            self.reply_done()

    def reply_done(self):
        if self.closed or self.state != "speaking":
            return
        self.asr.reset()
        self.echo_until = time.monotonic() + 1.7
        self.resume()

    def resume(self):
        if self.waiting_answer and self.current():
            answer, self.waiting_answer = self.waiting_answer, None
            self.say(answer)
        else:
            self.set_state("listening")

    def abort(self, reason):
        if self.closed:
            return
        self.close()
        self.failed.emit(reason)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.quiet.stop()
        self.mic.stop()
        self.speaker.stop()
        self.asr.stop()
