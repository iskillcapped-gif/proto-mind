"""One private JSON lines process per live chat. UI operations never wait on a pipe."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from windows.language import t
from windows.storage import Profile, encode

ROOT = Path(__file__).resolve().parent.parent
MAX_FRAME = 32 * 1024 * 1024
ALLOWED_ENV = {
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TERMINAL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "HOME",
    "USERPROFILE",
    "USER",
    "USERNAME",
    "LOGNAME",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMDATA",
    "TMPDIR",
    "TEMP",
    "TMP",
    "HOMEDRIVE",
    "HOMEPATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "PROGRAMW6432",
    "SYSTEMDRIVE",
    "SHELL",
}


def runtime():
    exe = Path(sys.executable)
    return str(exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe)


def environment():
    env = QProcessEnvironment()
    for key, value in os.environ.items():
        if key.upper() in ALLOWED_ENV:
            env.insert(key, value)
    env.insert("PYTHONUTF8", "1")
    env.insert("PYTHONDONTWRITEBYTECODE", "1")
    codex = ROOT / "codex" / "bin" / "codex.exe"
    if codex.is_file():
        env.insert("PROTO_MIND_CODEX_EXECUTABLE", str(codex))
    return env


class Bridge(QObject):
    # QVariantMap coerces nested Python ints to signed qint64. Windows volume
    # and file IDs in project receipts can be larger. Keep the decoded frame.
    progress = Signal(object)
    closed = Signal()
    error = Signal(str)

    def __init__(self, profile: Profile, account="", parent=None):
        super().__init__(parent)
        self.profile, self.account = profile, account
        self.pending = {}
        self.data = bytearray()
        self.shutting = False
        self.process = QProcess(self)
        p = self.process
        p.setProgram(runtime())
        args = [
            "-X",
            "utf8",
            "-B",
            "-s",
            "-u",
            "-m",
            "proto_mind.native_bridge",
            "--code-root",
            str(ROOT),
            "--project-root",
            str(profile.core),
            "--state-dir",
            str(profile.state),
        ]
        if account:
            args.extend(["--codex-account", account])
        p.setArguments(args)
        p.setWorkingDirectory(str(ROOT))
        p.setProcessEnvironment(environment())
        p.setStandardErrorFile(QProcess.nullDevice())
        p.readyReadStandardOutput.connect(self._read)
        p.finished.connect(self._finished)
        p.errorOccurred.connect(self._io_error)

    def request(self, method, params, callback, *, key=None):
        if self.shutting:
            raise RuntimeError("The private connection is closing.")
        key = key or str(uuid4())
        if key in self.pending:
            raise RuntimeError("Request is already pending.")
        line = (encode(dict(id=key, method=method, params=params)) + "\n").encode()
        if len(line) > 4 * 1024 * 1024:
            raise ValueError("Input is too large for the PM bridge.")
        # QProcess.start can synchronously signal FailedToStart on Windows.
        # Register the receipt before starting; never write after a synchronous failure.
        self.pending[key] = callback
        if self.process.state() == QProcess.NotRunning:
            self.data.clear()
            self.process.start()
        if self.shutting:
            return key
        if self.process.write(line) != len(line):
            self._lost()
        return key

    def _read(self):
        self.data.extend(bytes(self.process.readAllStandardOutput()))
        while self.data:
            end = self.data.find(b"\n")
            if end == -1 and len(self.data) < MAX_FRAME:
                return
            try:
                if end < 0 or end > MAX_FRAME:
                    raise ValueError()
                event = json.loads(self.data[:end])
                if not isinstance(event, dict):
                    raise ValueError()
                if "event" in event:
                    if not isinstance(event["event"], str) or not isinstance(event.get("request_id", ""), str):
                        raise ValueError()
                elif (not isinstance(event.get("id"), str) or
                      ("result" not in event and event.get("error") is None) or
                      (event.get("error") is not None and not isinstance(event["error"], dict))):
                    raise ValueError()
            except (ValueError, RecursionError):
                self.data.clear()
                self._lost()
                return
            del self.data[: end + 1]
            if "event" in event:
                if event.get("request_id") in self.pending:
                    self.progress.emit(event)
                continue
            cb = self.pending.pop(event.get("id"), None)
            if cb:
                cb(event.get("result"), event.get("error"))

    def _io_error(self, error):
        if error == QProcess.FailedToStart:
            self._lost(not_started=True)
        elif error in {QProcess.ReadError, QProcess.WriteError}:
            self._lost()

    def _lost(self, *, not_started=False):
        callbacks, self.pending = self.pending, {}
        self.shutting = True
        if self.process.state() != QProcess.NotRunning:
            self.process.closeWriteChannel()
        message = (
            t(
                "Could not start the local PM service. Nothing was sent.",
                "Не удалось запустить локальную службу PM. Запрос не отправлен.",
            )
            if not_started
            else t(
                "The PM connection closed. Check the task before retrying.",
                "Соединение с PM прервалось. Проверьте результат перед повтором.",
            )
        )
        for cb in callbacks.values():
            cb(None, {"message": message, "unknown": not not_started})

    def _finished(self):
        self._read()
        self._lost()
        self.closed.emit()

    def close(self):
        self.shutting = True
        self.process.closeWriteChannel()

    def dispose(self):
        self.close()
        if self.process.state() == QProcess.NotRunning:
            self.deleteLater()
        else:
            self.closed.connect(self.deleteLater)

    def shutdown(self):
        self.close()
        if self.process.state() != QProcess.NotRunning and not self.process.waitForFinished(1800):
            self.process.kill()
            self.process.waitForFinished(800)
