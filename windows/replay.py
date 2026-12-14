"""An optional, operator-approved after video of one test app in a repair checkout."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

from windows.win32 import checked, dpi, pixels, windows


def record(options, stop, ready):
    import av

    target = options["identity"]
    folder = options["checkout"]
    if not target or not checked(target).in_checkout(folder):
        raise ValueError("Invalid test window.")
    started = None
    count = 0
    with Path(options["path"]).open("xb") as output, av.open(output, "w", format="matroska") as movie:
        stream = movie.add_stream("mpeg4", rate=12)
        stream.codec_context.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 2
        previous = -1
        while not stop.is_set():
            now = time.monotonic()
            if started and now - started >= 30:
                break
            rect, raw = pixels(target)
            width, height = rect[2] - rect[0], rect[3] - rect[1]
            if count == 0:
                scale = min(1, 1280 / width, 900 / height)
                stream.codec_context.width = max(2, int(width * scale) // 2 * 2)
                stream.codec_context.height = max(2, int(height * scale) // 2 * 2)
                stream.codec_context.bit_rate = 2_800_000
                started = time.monotonic()
            frame = av.VideoFrame(width, height, "bgra")
            line = frame.planes[0].line_size
            if line != width * 4:
                stride = width * 4
                raw = b"".join(raw[i : i + stride] + bytes(line - stride) for i in range(0, len(raw), stride))
            frame.planes[0].update(raw)
            pic = frame.reformat(
                width=stream.codec_context.width, height=stream.codec_context.height, format="yuv420p"
            )
            pts = max(previous + 1, round((time.monotonic() - started) * 12))
            if pts >= 360:
                break
            pic.pts = previous = pts
            for part in stream.encode(pic):
                movie.mux(part)
            count += 1
            if count == 1:
                ready()
            stop.wait(max(0, started + (pts + 1) / 12 - time.monotonic()))
        if not count:
            raise ValueError("Window unavailable.")
        for part in stream.encode():
            movie.mux(part)
    return count


if __name__ == "__main__":
    try:
        dpi()
        request = json.loads(sys.stdin.buffer.readline(65536))
        event = threading.Event()

        def read_stop():
            # Use the unbuffered file descriptor so interpreter teardown never
            # waits on the child reader's buffered stdin lock.
            try:
                os.read(sys.stdin.fileno(), 1)
            finally:
                event.set()

        threading.Thread(target=read_stop, daemon=True).start()
        record(request, event, lambda: print("recording", flush=True))
    except Exception:
        sys.exit(1)
    sys.exit(0)


from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtWidgets import QWidget

from windows.bridge import ROOT, environment, runtime
from windows.design import GOLD, box, button, text
from windows.language import t


class Recording(QWidget):
    def __init__(self, host, call, window):
        super().__init__(None, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowCloseButtonHint)
        self.host = host
        self.origin = call
        self.turn = call.run.turn
        self.waiting = None
        self.ready = False
        self.closed = False
        self.saving = False
        self.cancelled = False
        self.result = None
        self.setWindowTitle(t("Recording test app", "Запись тестового окна"))
        row = box(self, row=True, margin=9, gap=10)
        row.addWidget(text("●  REC   ·   " + window.app[:32], 14, GOLD, True))
        row.addWidget(
            button("stop", t("Stop", "Стоп"), self.stop, label=t(" Stop", " Стоп"), style="neutral")
        )
        folder = host.store.profile.root / "Replays"
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
            raise ValueError("Invalid recording folder.")
        self.path = folder / (str(uuid4()) + ".mkv")
        options = dict(identity=window.identity, checkout=call.chat.workspace, path=str(self.path))
        self.process = p = QProcess(self)
        p.setWorkingDirectory(str(ROOT))
        p.setProcessEnvironment(environment())
        p.setStandardErrorFile(QProcess.nullDevice())
        p.readyReadStandardOutput.connect(self.started)
        p.errorOccurred.connect(lambda err: self.finished(1) if err == QProcess.FailedToStart else None)
        p.finished.connect(self.finished)
        host.recordings[call.run.turn] = self
        self.show()
        p.start(runtime(), ["-X", "utf8", "-B", "-s", "-u", "-m", "windows.replay"])
        p.write((json.dumps(options) + "\n").encode())
        QTimer.singleShot(9000, self, lambda: self.cancel() if not self.ready else None)
        QTimer.singleShot(31000, self, self.stop)

    def started(self):
        if self.closed or self.ready or not self.process.canReadLine():
            return
        if not self.origin.valid() or self.saving:
            return self.cancel()
        if bytes(self.process.readLine()).strip() == b"recording":
            self.ready = True
            self.origin.finish(dict(state="recording", maximum_seconds=30, silent=True))

    def stop(self):
        if self.closed or self.saving:
            return
        self.saving = True
        self.process.closeWriteChannel()
        QTimer.singleShot(3000, self, lambda: self.process.kill() if not self.closed else None)

    def cancel(self):
        self.cancelled = True
        self.stop()
        if self.closed:
            self.deleteLater()

    def closeEvent(self, event):
        self.stop()
        event.ignore()

    def finished(self, code, *_):
        if self.closed:
            return
        self.closed = True
        self.hide()
        try:
            saved = not code and self.ready and self.path.is_file() and self.path.stat().st_size > 256
        except OSError:
            saved = False
        if saved and not self.host.closing:
            self.result = dict(
                state="saved",
                path=str(self.path),
                silent=True,
                notice="Check the video before relying on it.",
            )
            self.host.store.set("replay." + self.origin.key, str(self.path))
        elif not saved:
            self.path.unlink(missing_ok=True)
        if not self.ready:
            self.origin.finish(error="No usable video from that window.")
        if self.waiting:
            self.report(self.waiting)
        elif self.cancelled:
            self.deleteLater()

    def report(self, call):
        if self.waiting and self.waiting is not call:
            raise ValueError("Recording is already stopping.")
        if not self.closed:
            self.waiting = call
            self.stop()
            return
        self.host.recordings.pop(self.turn, None)
        call.finish(
            self.result, error="" if self.result else "There is no complete recording. Check before retrying."
        )
        self.deleteLater()


def capture_replay(host, call, args):
    active = host.recordings.get(call.run.turn)
    action = args["action"]
    if action == "stop":
        if not active:
            raise ValueError("No recording in this turn.")
        return active.report(call)
    if not call.chat.workspace or os.name != "nt":
        raise ValueError("Requires a local Windows test app.")
    candidates = {w.hwnd: w for w in windows() if w.in_checkout(call.chat.workspace)}
    if action == "list":
        return dict(
            windows=[
                dict(window_id=w.hwnd, app=w.app, title=w.title[:180]) for w in list(candidates.values())[:50]
            ]
        )
    target = candidates.get(args.get("window_id"))
    if action != "start" or target is None or host.recordings:
        raise ValueError("List eligible test windows or finish the existing recording first.")

    def start():
        current = checked(target.identity)
        if host.recordings or not current.in_checkout(call.chat.workspace):
            raise ValueError("Window changed.")
        Recording(host, call, current)

    call.confirm(
        t("Record this test window?", "Записать тестовое окно?"),
        target.title
        + "\n"
        + target.image
        + "\n\n"
        + t("Silent video, up to 30 seconds.", "Без звука, до 30 секунд."),
        start,
    )
