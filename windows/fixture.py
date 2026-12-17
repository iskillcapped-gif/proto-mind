"""Small loopback-only acceptance page for the automated desktop test."""

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/slow.txt":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(64 * 65_536))
            self.end_headers()
            try:
                for _ in range(64):
                    self.wfile.write(b"s" * 65_536)
                    time.sleep(.08)
            except OSError:
                pass  # The browser test cancels this transfer.
            return
        if self.path in ("/attachment.md", "/file.md"):
            body = b"# Local download"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            if self.path.startswith("/attachment"):
                self.send_header("Content-Disposition", "attachment; filename=review.md")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = b"""<!doctype html><meta charset="UTF-8"><title>Northstar Studio</title>
        <style>body{margin:26px;background:#dbefe8;color:#1a4742;font:14px 'Segoe UI',sans-serif}
        h1{font-size:27px;letter-spacing:-1px}input,button{padding:8px;border:1px solid #90afab;
        border-radius:8px;background:#eff9f6}button{background:#14443c;color:#fff}</style>
        <small>NORTHSTAR &nbsp; / &nbsp; DEMO</small><h1>Project brief</h1>
        <p>Prepare a proposal for an independent design studio.</p>
        <input placeholder="Project name"><button onclick="if(document.querySelector('input').value==='Northstar')document.title='Got it'">Review</button>
        <input type="password" placeholder="Ignored credential">"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        replies = [json.loads(x["content"]) for x in request["messages"] if x["role"] == "tool"]
        try:
            step = self.server.plan(replies, self.server.origin)
        except Exception as exc:
            step = "Failure: " + str(exc)
        if isinstance(step, str):
            delta = dict(content=step)
            finish = "stop"
        else:
            name, args = step
            delta = dict(
                tool_calls=[
                    dict(
                        index=0,
                        id="local-" + str(len(replies)),
                        type="function",
                        function=dict(name="pm_" + name, arguments=json.dumps(args)),
                    )
                ]
            )
            finish = "tool_calls"
        packet = dict(choices=[dict(index=0, delta=delta, finish_reason=finish)])
        raw = ("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def browser_plan(replies, url):
    """The local server sees the same tool replies as a provider. No API call leaves the PC."""
    if len(replies) > 30:
        return "Browser test timeout"
    if not replies:
        return "list_projects", {}
    last = replies[-1]
    assert "previewTarget" not in last and "marker" not in last
    if last.get("performed"):
        if sum(bool(r.get("performed")) for r in replies) == 2:
            # Exercise an immediate reinspection of the clicked control.
            return "browser_inspect", dict(browser_id=replies[1]["browser_id"])
        time.sleep(0.25)  # Keep the fill visible before issuing a different action.
    if "error" in last:
        return "Failure: " + last["error"]
    if len(replies) == 1:
        assert any(p["name"] == "Northstar Studio" for p in last["projects"])
        return "browser_open", dict(url=url)
    tab = replies[1]["browser_id"]
    if "elements" in last:
        assert not any(e["kind"] == "password" for e in last["elements"])
        if last["title"] == "Got it":
            time.sleep(0.35)  # Allow the click + inspect to paint before completion.
            return "browser_screenshot", dict(browser_id=tab)
        actions = sum(bool(r.get("performed")) for r in replies)
        if actions >= 2:
            return "Browser action did not update the page"
        label = "Review" if actions else "Project name"
        button = next(e for e in last["elements"] if e["label"] == label)
        return "browser_action", dict(
            browser_id=tab,
            snapshot_id=last["snapshot_id"],
            element_id=button["element_id"],
            action="click" if actions else "fill",
            text="" if actions else "Northstar",
        )
    if "url" in last and "browser_id" not in last and "status" not in last:
        return "Browser verified"
    time.sleep(0.15)
    return "browser_inspect", dict(browser_id=tab)


@contextmanager
def page(plan=browser_plan):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.origin = f"http://127.0.0.1:{server.server_port}/"
        server.plan = plan
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            t.join(2)


def replay_fixture(pump, folder):
    """Record this synthetic widget via the same handle-specific Windows path."""
    from pathlib import Path

    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QLabel

    from windows.bridge import ROOT, environment, runtime
    from windows.media import decode
    from windows.win32 import identify

    test = QLabel("Test window – UTC")
    test.setWindowTitle("Proto-Mind isolated recording test")
    test.setStyleSheet("background:#3dab97;color:#071212;font-size:20px")
    test.resize(371, 222)
    test.show()
    pump()
    info = identify(int(test.winId()))
    assert info and info.title == test.windowTitle()
    assert not info.in_checkout(folder)
    path = folder / "recording.mkv"
    root = Path(info.image).parent
    child = QProcess()
    child.setWorkingDirectory(str(ROOT))
    child.setProcessEnvironment(environment())
    child.start(runtime(), ["-X", "utf8", "-B", "-s", "-u", "-m", "windows.replay"])
    child.write(
        (json.dumps(dict(identity=info.identity, path=str(path), checkout=str(root))) + "\n").encode()
    )
    pump(15, lambda: child.canReadLine() or child.state() == QProcess.NotRunning)
    assert bytes(child.readLine()).strip() == b"recording", "Recording fixture failed to start"
    test.setText("Updated")
    pump(0.55)
    child.closeWriteChannel()
    pump(10, lambda: child.state() == QProcess.NotRunning)
    assert child.exitCode() == 0 and path.stat().st_size > 256
    test.close()
    meta = decode(path)
    assert meta["video"] and not meta["audio"] and meta["duration"] > 0
    import base64

    from PySide6.QtGui import QImage

    first = decode(
        path, "select", start=0, end=meta["duration"], audio=False, fingerprint=meta["fingerprint"]
    )["frames"][0]
    pic = QImage.fromData(base64.b64decode(first["jpeg"]))
    assert pic.pixelColor(pic.width() // 2, pic.height() * 3 // 4).green() > 110, "Fixture video is blank"


def input_fixture(pump):
    """Windows CI only. The only writable target is this ephemeral local test field."""
    import os
    from types import SimpleNamespace as Bag

    from PySide6.QtCore import QObject, Qt
    from PySide6.QtWidgets import QLineEdit

    from windows.computer import ScreenController
    from windows.win32 import api, identify

    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    field = QLineEdit("replace this")
    field.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
    field.setWindowTitle("Synthetic test field")
    field.setStyleSheet("background:#3dab97;color:#071212;font-size:20px")
    field.resize(401, 120)
    field.move(250, 178)
    field.show()
    field.activateWindow()
    field.setFocus()
    pump()
    info = identify(int(field.winId()))
    assert info.pid == os.getpid() and info.title == "Synthetic test field"
    run = Bag(chat=Bag(id="check"), turn="check-turn", stopping=False, screen=True, preview=None)
    host = QObject()
    host.store = {"screen_tools": True}
    previews = []
    def watch(owner, item):
        assert owner is run
        run.preview = item
        if item is not None:
            previews.append((item.action, item.marker))

    host.tasks = Bag(running=dict(check=run), show_preview=watch)
    host.closing = False
    output = []

    def finish(data=None, error=""):
        output.append(error or data)

    call = Bag(valid=lambda: True, run=run, finish=finish)
    ctl = ScreenController(host)
    try:
        ctl.allow(call, info)
        pump(12, lambda: bool(output))
        shot = output.pop()
        assert isinstance(shot, dict), str(shot)[:180]
        assert shot["image_url"].startswith("data:image/jpeg") and shot["focused"], (
            "Test window has no input focus"
        )
        assert not shot["view_only"] and not shot["zoom"]
        assert run.preview.source == "screen" and not run.preview.image.isNull()
        assert ctl.bar.registered, "Stop key unavailable"
        assert api()[0].GetForegroundWindow() == info.hwnd
        try:
            ScreenController(host).allow(call, info)
        except ValueError as error:
            assert "screen is already" in str(error)
        else:
            raise AssertionError("Missing screen interlock")
        ctl.route(call, "pm_screen_zoom", dict(region=[0, 0, 120, 60]))
        pump(12, lambda: bool(output))
        zoom = output.pop()
        assert zoom["zoom"] and zoom["width"] == 120
        assert ctl.driver.frame.width == shot["width"]
        assert run.preview.region[2:] == (120, 60)
        ctl.begin(call)
        ctl.grab()
        pump(12, lambda: bool(output))
        assert output.pop()["focused"]
        phrase = "Studio · Київ"
        steps = [
            dict(action="click", x=173, y=61),
            dict(action="key", text="ctrl+a"),
            dict(action="type", text=phrase),
        ]
        ctl.route(call, "pm_computer_batch", dict(steps=steps, capture=True))
        pump(12, lambda: bool(output))
        result = output.pop()
        assert isinstance(result, dict), str(result)[:180]
        assert len(result["steps"]) == 3 and field.text() == phrase, repr(field.text())
        assert any(a == "click" and pos is not None for a, pos in previews), previews
        assert ("type", None) in previews and run.preview.image.width() == result["width"]
        ctl.route(call, "pm_computer_action", dict(action="hold_key", text="left", amount=5))
        assert ctl.driver.keys
        ctl.stop()
        assert run.preview is None
        assert not run.screen and not ctl.driver.keys and not ctl.mutex and not ctl.bar.isVisible()
        assert not ctl.bar.registered
        print(
            "Checked SendInput, foreground, zoom, capture, Unicode, exclusive lock and revocation", flush=True
        )
    finally:
        ctl.shutdown()
        field.close()


def user_capture_fixture(pump, folder):
    """Exercise the same capture path as the Record button, never a monitor."""
    import os

    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    from uuid import uuid4

    from PySide6.QtCore import Qt
    from PySide6.QtMultimedia import QWindowCapture
    from PySide6.QtWidgets import QLabel

    from windows.media import decode
    from windows.recording import Capture

    name = "Proto-Mind capture fixture " + str(uuid4())
    panel = QLabel("Northstar Studio")
    panel.setWindowTitle(name)
    panel.setStyleSheet("background:#3dab97;color:#071212;font-size:20px")
    panel.setAlignment(Qt.AlignCenter)
    panel.resize(480, 240)
    panel.show()
    panel.move(100, 90)
    pump(0.4)
    target = next((w for w in QWindowCapture.capturableWindows() if w.description() == name), None)
    assert target is not None, "Cannot enumerate the Windows test target"
    output = folder / "user-capture.mkv"
    view = Capture(None, target=target, filename=output, seconds=2)
    result = []
    view.recorded.connect(result.append)
    view.show()
    view.move(650, 300)
    view.click()
    for i in range(120):
        if result or view.error:
            break
        panel.setText("Northstar  •  " + str(i))
        pump(0.1)
    panel.close()
    assert result, view.error or view.status.text()
    facts = decode(output)
    assert facts["video"] and not facts["audio"] and facts["duration"] > 0
    import base64

    from PySide6.QtGui import QImage

    frame = decode(
        output, "select", start=0, end=facts["duration"], audio=False, fingerprint=facts["fingerprint"]
    )["frames"][0]
    shot = QImage.fromData(base64.b64decode(frame["jpeg"]))
    color = shot.pixelColor(shot.width() // 2, shot.height() * 3 // 4)
    assert color.green() > 100 and color.green() > color.red() + 35, "Windows capture is not the test field"
    print("Record window button: verified decoded video frames", flush=True)


def make_video(file, frames=24, fps=10, audio=False):
    """Small synthetic test movie for the packaged desktop and decoder tests."""
    import av

    with av.open(str(file), "w", format="avi") as dest:
        stream = dest.add_stream("mpeg4", rate=fps)
        stream.codec_context.width = 320
        stream.codec_context.height = 180
        stream.codec_context.pix_fmt = "yuv420p"
        sound = dest.add_stream("pcm_s16le", rate=16000) if audio else None
        if sound:
            sound.layout = "mono"
        for i in range(frames):
            pic = av.VideoFrame(320, 180, "rgb24")
            stride = pic.planes[0].line_size
            line = bytes((200, i * 10 % 256, 90)) * 320
            pic.planes[0].update((line + bytes(stride - len(line))) * 180)
            pic.pts = i
            for part in stream.encode(pic):
                dest.mux(part)
            if sound:
                samples = 16000 // fps
                chunk = av.AudioFrame(format="s16", layout="mono", samples=samples)
                chunk.planes[0].update(bytes(samples * 2))
                chunk.sample_rate = 16000
                chunk.pts = i * samples
                for part in sound.encode(chunk):
                    dest.mux(part)
        if sound:
            for part in sound.encode():
                dest.mux(part)
        for part in stream.encode():
            dest.mux(part)
