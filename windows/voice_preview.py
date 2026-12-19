"""Audition without starting a conversation, capturing a mic or sharing a task."""

from __future__ import annotations

import base64
import io
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QAbstractSocket, QNetworkAccessManager, QNetworkRequest
from PySide6.QtWebSockets import QWebSocket

from windows.audio import Playback, level
from windows.language import t
from windows.live import LIVE_URL, MAX_EVENT, VOICES, event

SILENCE = dict(type="session.input_audio.append", audio=base64.b64encode(bytes(2400)).decode("ascii"))
MAX_FILE = 1_000_000


def public_examples():
    """Fixed links from the OpenAI launch and training pages. No user URLs."""
    path = Path(__file__).resolve().parents[1] / "proto_mind" / "voice_samples.json"
    found = {}
    try:
        for name, url in json.loads(path.read_text(encoding="utf-8")).items():
            ref = urlsplit(url)
            if name not in VOICES or ref.scheme != "https" or ref.query or ref.fragment:
                continue
            if (
                ref.netloc == "assets.ctfassets.net"
                and ref.path.startswith("/kftzwdyauwt9/")
                and f"-{name}-" in ref.path.split("/")[-1]
                and ref.path.endswith(".wav")
            ) or (
                ref.netloc == "developers.openai.com"
                and ref.path == f"/audio/training/gpt-live/customization/{name}-preview.mp3"
            ):
                found[name] = url
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
    return found


def preview_request(voice, language):
    if voice not in VOICES:
        raise ValueError("Unknown voice")
    phrase = {
        "ru": "Привет! Я на связи. С чего начнём?",
        "uk": "Привіт! Я на зв’язку. З чого почнемо?",
        "en": "Hi, I'm here. Where should we start?",
    }[language]
    prompt = f"Begin speaking immediately. Read this once, exactly as written, without an introduction. Then stay silent. <say>{phrase}</say>"
    return event(
        "session.start",
        session=dict(
            model="gpt-live-1.2",
            store=False,
            input=[dict(type="message", role="developer", content=[dict(type="input_text", text=prompt)])],
            audio=dict(format=dict(type="audio/pcm", rate=24000), output=dict(voice=voice)),
        ),
    )


def decode_example(data):
    """Limit the decoder to a local, bounded MP3/WAV memory stream."""
    import av

    if not 0 < len(data) < MAX_FILE:
        raise ValueError()
    fmt = "wav" if data[:4] == b"RIFF" else "mp3"
    output = bytearray()
    with av.open(io.BytesIO(data), format=fmt, options={"protocol_whitelist": "pipe"}) as source:
        convert = av.AudioResampler(format="s16", layout="mono", rate=24000)
        for frame in source.decode(audio=0):
            for piece in convert.resample(frame):
                output.extend(bytes(piece.planes[0])[: piece.samples * 2])
                if len(output) > 11 * 48000:
                    raise ValueError("Sample is too long")
    if len(output) < 4800:
        raise ValueError("Sample is too short")
    return bytes(output)


class LivePreview(QObject):
    changed = Signal()
    failed = Signal(str)

    def __init__(self, parent, host):
        super().__init__(parent)
        self.host = host
        self.public = public_examples()
        self.playback = Playback(self)
        self.playback.failed.connect(self.fail)
        self.playback.meter.connect(lambda x: self.stop() if x < 0 else None)
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.tick)
        self.active = None
        self.network = None
        self.fetch = None
        self.ws = None
        self.ready = False
        self.buffer = bytearray()
        self.sound = 0
        self.packet = 0.0

    def billable(self, voice, lang):
        return voice not in self.public and (voice, lang) not in self.host.voice_samples

    def play(self, voice, lang, *, confirmed=False):
        self.stop()
        if self.host.voice_active() or self.host.dictation:
            self.failed.emit(
                t("Finish recording or end the call first.", "Сначала завершите запись или разговор.")
            )
            return
        if self.billable(voice, lang) and not confirmed:
            return
        self.active = (voice, lang)
        self.deadline = time.monotonic() + 10
        self.timer.start()
        self.changed.emit()
        try:
            if self.active in self.host.voice_samples:
                self.listen(self.host.voice_samples[self.active])
            elif voice in self.public:
                # This branch has no credentials and no automatic API fallback.
                self.network = QNetworkAccessManager(self)
                request = QNetworkRequest(QUrl(self.public[voice]))
                request.setAttribute(
                    QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy
                )
                self.fetch = reply = self.network.get(request)
                reply.setReadBufferSize(MAX_FILE)
                reply.finished.connect(lambda: self.downloaded(reply))
            elif confirmed:
                if not self.host.store.get("consent", False):
                    raise ValueError()
                token = self.host.tasks.vault.read("live")
                if not token or any(not 32 < ord(c) < 127 for c in token):
                    raise ValueError()
                start = preview_request(voice, lang)
                self.ws = ws = QWebSocket()
                ws.setParent(self)
                ws.setMaxAllowedIncomingMessageSize(MAX_EVENT)
                ws.setMaxAllowedIncomingFrameSize(MAX_EVENT)
                ws.connected.connect(lambda: self.send(start) if self.ws is ws else None)
                ws.textMessageReceived.connect(lambda raw: self.receive(ws, raw))
                ws.binaryMessageReceived.connect(lambda raw: self.receive(ws, bytes(raw)))
                ws.disconnected.connect(lambda: self.fail() if self.ws is ws else None)
                ws.errorOccurred.connect(lambda *_: self.fail() if self.ws is ws else None)
                request = QNetworkRequest(QUrl(LIVE_URL))
                request.setRawHeader(b"Authorization", ("Bearer " + token).encode("ascii"))
                ws.open(request)
        except (OSError, RuntimeError, ValueError, KeyError):
            self.fail()

    def downloaded(self, reply):
        if self.fetch is not reply:
            return
        try:
            if reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200:
                raise ValueError()
            if not str(reply.header(QNetworkRequest.ContentTypeHeader)).startswith("audio/"):
                raise ValueError()
            data = bytes(reply.readAll())
            self.fetch = None
            self.listen(decode_example(data))
        except (ValueError, RuntimeError, OSError, IndexError):
            self.fail()

    def send(self, packet):
        if not self.host.store.get("consent", False) or self.host.voice_active() or self.host.dictation:
            return self.stop()
        if not self.ws or self.ws.bytesToWrite() > 256_000 or self.ws.sendTextMessage(json.dumps(packet)) < 0:
            self.fail()

    def receive(self, ws, raw):
        if self.ws is not ws:
            return
        try:
            data = json.loads(raw)
            if data["type"] == "session.started":
                self.ready = True
            elif data["type"] == "session.output_audio.delta" and self.ready:
                pcm = base64.b64decode(data["delta"], validate=True)
                if not pcm or len(pcm) % 2:
                    raise ValueError()
                audible = level(pcm) > 0.012
                if self.sound or audible:
                    self.buffer.extend(pcm[: 240_000 - len(self.buffer)])
                    self.packet = time.monotonic()
                    if audible:
                        self.sound = len(self.buffer)
                    if len(self.buffer) >= 240_000 or len(self.buffer) - self.sound >= 26_400:
                        self.finish()
            elif data["type"] == "session.closed":
                self.finish()
            elif data["type"] == "error":
                self.fail()
        except (KeyError, TypeError, ValueError, RecursionError):
            self.fail()

    def tick(self):
        if not self.active:
            return
        if (
            self.host.voice_active()
            or self.host.dictation
            or (self.ws and not self.host.store.get("consent", False))
        ):
            return self.stop()
        if time.monotonic() > self.deadline:
            return self.finish() if self.ws else self.fail()
        if self.ws and self.ready:
            if self.sound and time.monotonic() - self.packet > 0.85:
                return self.finish()
            self.send(SILENCE)

    def finish(self):
        if self.sound < 4800:
            return self.fail()
        pcm = bytes(self.buffer)
        self.host.voice_samples[self.active] = pcm
        self.listen(pcm)

    def listen(self, pcm):
        self.cleanup()
        try:
            self.playback.start()
            self.deadline = time.monotonic() + 15
            self.playback.push(pcm)
            self.changed.emit()
        except (ValueError, RuntimeError, OSError):
            self.fail()

    def cleanup(self):
        if self.ws:
            ws, self.ws = self.ws, None
            if ws.state() == QAbstractSocket.ConnectedState:
                ws.sendTextMessage('{"type":"session.close"}')
                ws.close()
            else:
                ws.abort()
            ws.deleteLater()
        if self.network:
            reply, self.fetch = self.fetch, None
            if reply:
                reply.abort()
            self.network.deleteLater()
            self.network = None
        self.ready = False
        self.buffer.clear()
        self.sound = 0
        self.packet = 0.0

    def fail(self, *_):
        self.stop()
        self.failed.emit(
            t(
                "Could not play the example. No automatic retry was made.",
                "Пример не воспроизведён. Автоматического повтора не было.",
            )
        )

    def stop(self):
        self.timer.stop()
        self.cleanup()
        self.playback.stop()
        self.active = None
        self.changed.emit()
