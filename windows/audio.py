"""Bounded PCM streaming for local dictation, playback and GPT Live."""

from __future__ import annotations

import json
import math
import os
import struct
import time
from array import array

from PySide6.QtCore import QLocale, QObject, QProcess, QTimer, Signal
from PySide6.QtMultimedia import (
    QAudioFormat,
    QAudioSink,
    QAudioSource,
    QMediaDevices,
    QtAudio,
)
from PySide6.QtTextToSpeech import QTextToSpeech

from windows.bridge import ROOT, environment, runtime
from windows.language import t


def pcm_format(rate):
    fmt = QAudioFormat()
    fmt.setSampleRate(rate)
    fmt.setSampleFormat(QAudioFormat.Int16)
    fmt.setChannelCount(1)
    return fmt


def usable(device, wanted):
    if device.isNull():
        raise ValueError(t("Connect a microphone and speakers.", "Подключите микрофон и динамики."))
    if device.isFormatSupported(wanted):
        return wanted
    native = device.preferredFormat()
    if native.channelCount() not in (1, 2) or native.sampleRate() < 8000:
        raise ValueError(t("Select a mono or stereo audio device.", "Выберите моно- или стереоустройство."))
    return native


class Convert:
    def __init__(self, src, dst):
        self.src, self.dst = src, dst
        self.spare = b""
        self.convert = None
        self.input_spec = self.spec(src)
        self.output_spec = self.spec(dst)
        if self.input_spec != self.output_spec:
            import av

            self.convert = av.AudioResampler(**self.output_spec)

    @staticmethod
    def spec(fmt):
        code = {
            QAudioFormat.Int16: "s16",
            QAudioFormat.Int32: "s32",
            QAudioFormat.UInt8: "u8",
            QAudioFormat.Float: "flt",
        }.get(fmt.sampleFormat())
        if not code or fmt.channelCount() not in (1, 2):
            raise ValueError(t("Unsupported device format.", "Формат устройства не поддерживается."))
        return dict(
            format=code, layout="mono" if fmt.channelCount() == 1 else "stereo", rate=fmt.sampleRate()
        )

    def feed(self, raw):
        data = self.spare + raw
        count = len(data) // self.src.bytesPerFrame()
        used = count * self.src.bytesPerFrame()
        data, self.spare = data[:used], data[used:]
        if not count or self.convert is None:
            return data
        import av

        frame = av.AudioFrame(
            format=self.input_spec["format"], layout=self.input_spec["layout"], samples=count
        )
        frame.sample_rate = self.src.sampleRate()
        frame.planes[0].update(data)
        return b"".join(
            bytes(f.planes[0])[: f.samples * self.dst.bytesPerFrame()] for f in self.convert.resample(frame)
        )


def level(pcm):
    if len(pcm) < 2:
        return 0.0
    samples = array("h", pcm)[::4]
    return min(1.0, math.sqrt(sum(i * i for i in samples) / len(samples)) / 5500)


class Microphone(QObject):
    audio = Signal(bytes)
    meter = Signal(float)
    failed = Signal(str)

    def __init__(self, parent, rate):
        super().__init__(parent)
        self.rate = rate
        self.source = None
        self.pipe = None
        self.muted = False
        self.last = 0
        self.device_id = None
        self.watch = QTimer(self, interval=1000)
        self.watch.timeout.connect(self.check)
        self.devices = QMediaDevices(self)
        self.devices.audioInputsChanged.connect(self.check)

    def start(self):
        device = QMediaDevices.defaultAudioInput()
        fmt = pcm_format(self.rate)
        native = usable(device, fmt)
        self.converter = Convert(native, fmt)
        self.device_id = bytes(device.id())
        self.source = QAudioSource(device, native, self)
        self.source.setBufferSize(native.bytesForDuration(150000))
        self.source.stateChanged.connect(self.state)
        self.pipe = self.source.start()
        if not self.pipe:
            self.stop()
            raise ValueError(
                t(
                    "Cannot access the microphone. Check Windows privacy settings.",
                    "Микрофон недоступен. Проверьте разрешения в параметрах Windows.",
                )
            )
        self.last = time.monotonic()
        self.pipe.readyRead.connect(self.read)
        self.watch.start()

    def read(self):
        if not self.source or not self.pipe:
            return
        raw = bytes(self.pipe.readAll())
        if not raw:
            return
        self.last = time.monotonic()
        if self.muted:
            return
        try:
            if len(raw) > self.source.format().bytesForDuration(2000000):
                raise ValueError("Input backlog.")
            pcm = self.converter.feed(raw)
        except Exception:
            self.failed.emit(t("Audio capture stalled.", "Не удаётся обработать звук."))
            return
        if pcm:
            self.meter.emit(level(pcm))
            for offset in range(0, len(pcm), self.rate // 10 * 2):
                if self.source and not self.muted:
                    self.audio.emit(pcm[offset : offset + self.rate // 10 * 2])

    def state(self, state):
        if state == QtAudio.StoppedState and self.source:
            QTimer.singleShot(0, self, self.check)

    def check(self):
        if self.source and (
            self.source.state() == QtAudio.StoppedState
            or time.monotonic() - self.last > 6
            or bytes(QMediaDevices.defaultAudioInput().id()) != self.device_id
        ):
            self.failed.emit(
                t(
                    "The microphone changed or stopped. Reconnect when ready.",
                    "Микрофон отключён или изменился. Проверьте его и включите голос заново.",
                )
            )

    def stop(self):
        self.watch.stop()
        source, self.source = self.source, None
        self.pipe = None
        if source:
            source.stop()
            source.deleteLater()


class Playback(QObject):
    meter = Signal(float)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.output = None
        self.pipe = None
        self.backlog = bytearray()
        self.timer = QTimer(self, interval=20)
        self.timer.timeout.connect(self.flush)
        self.audible = False

    def start(self):
        device = QMediaDevices.defaultAudioOutput()
        self.device_id = bytes(device.id())
        fmt = pcm_format(24000)
        native = usable(device, fmt)
        self.converter = Convert(fmt, native)
        self.output = QAudioSink(device, native, self)
        self.output.setBufferSize(native.bytesForDuration(160000))
        self.pipe = self.output.start()
        if not self.pipe:
            self.stop()
            raise ValueError(t("Cannot start playback.", "Не удалось включить воспроизведение."))
        self.timer.start()

    def push(self, pcm):
        if not self.output:
            return
        if not pcm or len(pcm) % 2:
            raise ValueError("Invalid voice audio.")
        self.backlog.extend(self.converter.feed(pcm))
        if len(self.backlog) > self.output.format().bytesForDuration(12_000_000):
            raise ValueError(
                t("Playback cannot keep up with live audio.", "Воспроизведение не успевает за разговором.")
            )
        self.audible = True
        self.meter.emit(level(pcm))
        self.flush()

    def flush(self):
        if not self.output:
            return
        if self.output.state() == QtAudio.StoppedState:
            self.failed.emit(t("Playback stopped.", "Воспроизведение остановилось."))
            return
        if not self.backlog:
            if self.audible and self.output.state() == QtAudio.IdleState:
                self.audible = False
                self.meter.emit(-1.0)
            return
        free = min(self.output.bytesFree(), len(self.backlog))
        if free <= 0:
            return
        sent = self.pipe.write(bytes(self.backlog[:free]))
        if sent < 0:
            return self.failed.emit(t("Audio device unavailable.", "Аудиоустройство недоступно."))
        del self.backlog[:sent]

    def stop(self):
        self.timer.stop()
        self.backlog.clear()
        self.audible = False
        out, self.output = self.output, None
        if out:
            out.reset()
            out.deleteLater()
        self.pipe = None


class Recognition(QObject):
    ready = Signal()
    spoken = Signal(str, bool)
    flushed = Signal()
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.active = False
        self.closed = False
        self.epoch = 1
        self.child = p = QProcess(self)
        p.setWorkingDirectory(str(ROOT))
        env = environment()
        env.insert("OPENBLAS_NUM_THREADS", "1")
        p.setProcessEnvironment(env)
        p.setStandardErrorFile(QProcess.nullDevice())
        p.readyReadStandardOutput.connect(self.read)
        p.errorOccurred.connect(lambda *_: self.failure())
        p.finished.connect(lambda *_: self.failure())

    def start(self, folder):
        self.child.start(
            runtime(), ["-X", "utf8", "-B", "-s", "-u", "-m", "windows.speech_worker", str(folder)]
        )
        QTimer.singleShot(25_000, self, lambda: self.failure() if not self.active else None)

    def failure(self):
        if not self.closed:
            self.stop()
            self.failed.emit(
                t(
                    "Local speech recognition stopped. Check the language pack.",
                    "Распознавание остановилось. Проверьте языковой пакет.",
                )
            )

    def read(self):
        while not self.closed and self.child.canReadLine():
            try:
                item = json.loads(bytes(self.child.readLine()))
                if item.get("ready") and not self.active:
                    self.active = True
                    self.ready.emit()
                elif item.get("epoch") == self.epoch:
                    self.spoken.emit(item["text"], item["final"])
                    if item["flushed"]:
                        self.flushed.emit()
            except (ValueError, KeyError, TypeError):
                self.failure()
                return

    def feed(self, pcm):
        if not self.active:
            return
        if self.child.bytesToWrite() > 96000:
            return self.failure()
        frame = struct.pack("<Ii", self.epoch, len(pcm) if pcm is not None else -1) + (pcm or b"")
        if self.child.write(frame) != len(frame):
            self.failure()

    def reset(self):
        self.epoch += 1
        self.feed(None)

    def stop(self):
        self.active = False
        self.closed = True
        if self.child.state() != QProcess.NotRunning:
            self.child.kill()
            self.child.waitForFinished(350)


def local_speaker(parent, pack):
    if os.name != "nt":
        return None, []
    # Prefer installed Windows voices. No cloud synthesis or external player.
    engines = QTextToSpeech.availableEngines()
    for engine in ["sapi", "winrt", *sorted(set(engines) - {"sapi", "winrt", "mock"})]:
        if engine not in engines:
            continue
        reader = QTextToSpeech(engine, parent)
        locales = sorted(
            (l for l in reader.availableLocales() if l.language() == QLocale(pack.locale).language()),
            key=lambda l: l.name() != pack.locale,
        )
        for locale in locales:
            reader.setLocale(locale)
            choices = reader.availableVoices()
            if choices and reader.state() != QTextToSpeech.Error:
                return reader, choices
        reader.deleteLater()
    return None, []


class Speaker(QObject):
    done = Signal()
    failed = Signal(str)

    def __init__(self, parent, pack, voice):
        super().__init__(parent)
        self.synth, self.choices = local_speaker(self, pack)
        self.busy = False
        if self.synth:
            self.original = self.synth.voice()
            self.choose(voice)
            self.synth.stateChanged.connect(self.changed)

    def choose(self, voice):
        if self.synth:
            selected = next((v for v in self.choices if v.name() == voice), None)
            self.synth.setVoice(selected or self.original)

    def say(self, value):
        if not self.synth:
            raise ValueError(
                t("Add a Windows voice for this language.", "Установите голос Windows для этого языка.")
            )
        self.stop()
        self.busy = True
        self.synth.say(value)
        QTimer.singleShot(800, self, self.check)

    def check(self):
        if self.busy and self.synth and self.synth.state() in (QTextToSpeech.Ready, QTextToSpeech.Error):
            self.changed(self.synth.state())

    def changed(self, state):
        if not self.busy:
            return
        if state in (QTextToSpeech.Ready, QTextToSpeech.Error):
            self.busy = False
            if state == QTextToSpeech.Error:
                self.failed.emit(t("Speech playback failed.", "Не удалось озвучить текст."))
            else:
                self.done.emit()

    def stop(self):
        self.busy = False
        if self.synth:
            self.synth.stop()
