"""Windows owner of the private WebRTC pipe. Never pass a credential to the media peer."""
from __future__ import annotations

from copy import deepcopy
import base64
import json
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from windows.bridge import runtime
from windows.language import t
from windows.storage import encode


ENDPOINT = "https://api.openai.com/v1/live/sessions"
PEER = Path(__file__).resolve().parents[1] / "proto_mind/live_rtc.py"
MAX_PIPE = 2_300_000


def create_body(initial, sdp):
    if (not isinstance(sdp, str) or len(sdp.encode()) > 65_536 or not sdp.startswith("v=0")
            or not all(v in sdp for v in ("\nm=audio ", "\nm=video ", "H264/90000", "\nm=application "))):
        raise ValueError("Incomplete SDP")
    session = deepcopy(initial["session"])
    if session["model"] != "gpt-live-1.2" or session["store"] is not False:
        raise ValueError("Invalid session")
    session["audio"].pop("format", None)
    return dict(session=session, transport=dict(type="webrtc", sdp=sdp))


class LiveRTC(QObject):
    packet = Signal(str)
    video = Signal(dict)
    failure = Signal(str)

    def __init__(self):
        # Finish the usage handshake even if the voice panel has closed.
        super().__init__(QCoreApplication.instance())
        self.network = QNetworkAccessManager(self)
        self.peer = QProcess(self)
        self.peer.setStandardErrorFile(QProcess.nullDevice())
        env = QProcessEnvironment()
        inherited = QProcessEnvironment.systemEnvironment()
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "PATH"):
            if inherited.contains(key):
                env.insert(key, inherited.value(key))
        self.peer.setProcessEnvironment(env)
        self.peer.setWorkingDirectory(str(PEER.parents[1]))
        self.peer.readyReadStandardOutput.connect(self.read)
        self.peer.errorOccurred.connect(self.failed)
        self.peer.finished.connect(self.exited)
        self.setup = self.reply = self.session = self.token = None
        self.done = self.closing = self.running = False
        self.buffer = bytearray()
        self.final_usage = None
        QCoreApplication.instance().aboutToQuit.connect(self.abort)

    def begin(self, token, initial):
        if self.done or self.setup is not None or self.peer.state() != QProcess.NotRunning:
            return
        self.setup = token, initial
        # The installed GUI runs pythonw.exe. Use the bundled pipe-capable
        # python.exe as the bridge does, even if there is no system Python.
        self.peer.start(runtime(), ["-I", "-B", "-u", str(PEER)])

    def read(self):
        if self.done:
            return
        self.buffer.extend(bytes(self.peer.readAllStandardOutput()))
        try:
            while not self.done and (end := self.buffer.find(b"\n")) >= 0:
                if end > MAX_PIPE:
                    raise ValueError()
                line = bytes(self.buffer[:end])
                del self.buffer[:end+1]
                self.receive(json.loads(line))
            if len(self.buffer) > MAX_PIPE:
                raise ValueError()
        except (KeyError, TypeError, AttributeError, ValueError, RuntimeError, RecursionError):
            self.failed()

    def receive(self, message):
        op = message["op"]
        if op == "offer":
            if not self.setup or self.closing:
                raise ValueError()
            token, initial = self.setup
            self.setup = None
            body = create_body(initial, message["sdp"])
            request = QNetworkRequest(QUrl(ENDPOINT))
            request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
            request.setRawHeader(b"Authorization", ("Bearer " + token).encode("ascii"))
            request.setRawHeader(b"Content-Type", b"application/json")
            request.setTransferTimeout(25_000)
            self.reply = self.network.post(request, encode(body).encode())
            self.reply.finished.connect(self.answered)
        elif op == "event":
            event = message["event"]
            if event["type"] == "session.started":
                if self.running or not self.session or self.session != event["session"]["id"]:
                    raise ValueError()
                self.running = True
            if event["type"] == "session.closed":
                self.final_usage = event.get("usage")
                self.running = False
                self.packet.emit(encode(event))
                self.abort()
            elif not self.closing:
                self.packet.emit(encode(event))
        elif op == "audio" and self.running and not self.closing:
            self.packet.emit(encode(dict(type="session.output_audio.delta", delta=message["data"])))
        elif op in ("video", "sharing", "unavailable") and not self.closing:
            self.video.emit(message)

    def answered(self):
        reply, self.reply = self.reply, None
        if reply is None or self.done:
            return
        reply.deleteLater()
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        try:
            if status != 201 or reply.bytesAvailable() > 256_000:
                raise ValueError()
            data = json.loads(bytes(reply.readAll()))
            answer = data["transport"]
            sdp, session = answer["sdp"], data["session"]["id"]
            if (answer["type"] != "webrtc" or not isinstance(session, str) or not session
                    or not sdp.startswith("v=0") or "\nm=audio " not in sdp or "\nm=application " not in sdp):
                raise ValueError()
            self.session = session
            self.write(op="answer", sdp=sdp)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            self.failed(status=status)

    def write(self, **cmd):
        if self.done or self.closing:
            return
        data = encode(cmd).encode() + b"\n"
        if self.peer.bytesToWrite() + len(data) >= MAX_PIPE or self.peer.write(data) != len(data):
            self.failed()

    def signal(self, event):
        if not self.running or self.closing:
            return
        kind = event["type"]
        if kind == "session.input_audio.append":
            self.write(op="mic", data=event["audio"])
        elif kind in ("session.input_audio.mute", "session.input_audio.unmute"):
            self.write(op="mute", value=kind.endswith(".mute"))
        elif kind != "session.start":
            self.write(op="signal", event=event)

    def authorize(self, token):
        self.token = token
        if self.running:
            self.write(op="start" if token else "stop", id=token)

    def frame(self, data, token):
        if (self.running and not self.done and not self.closing and self.token == token and token
                and self.peer.bytesToWrite() < 64_000 and len(data) <= 1_500_000):
            self.write(op="frame", id=token, data=base64.b64encode(data).decode("ascii"))

    def close(self):
        if self.done or self.closing:
            return
        if not self.running:
            self.abort()
            return
        self.token = None
        self.signal({"type": "session.close"})
        self.closing = True
        QTimer.singleShot(15_000, self, self.abort)

    def exited(self, *_):
        if not self.done:
            self.read()
            self.failed()

    def failed(self, *_, status=None):
        if self.done:
            return
        quiet = self.closing
        self.abort()
        if quiet:
            return
        if status and status != 201:
            reason = t("GPT Live rejected the call (HTTP {}). Check API access and balance. No retry.",
                       "GPT Live отклонил звонок (HTTP {}). Проверьте доступ API и баланс. Повтора не было.").format(status)
        else:
            reason = t("WebRTC disconnected. For your next call try Audio only in Voice settings. No retry.",
                       "Связь WebRTC прервалась. Для следующего звонка выберите «Только звук». Повтора не было.")
        self.failure.emit(reason)

    def abort(self):
        if self.done:
            return
        self.done = True
        self.token = self.setup = self.session = None
        self.buffer.clear()
        if self.reply is not None:
            pending, self.reply = self.reply, None
            pending.abort()
            pending.deleteLater()
        if self.peer.state() != QProcess.NotRunning:
            self.peer.kill()
            self.peer.waitForFinished(500)
        self.deleteLater()
