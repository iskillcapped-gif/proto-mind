"""Native Show Me integration: real bridge, synthetic subscription and temporary Git project."""
from pathlib import Path
import json
import time
import subprocess
import sys
import tempfile

root = Path(sys.argv[sys.argv.index("--project-root") + 1]).resolve()
state = Path(sys.argv[sys.argv.index("--state-dir") + 1]).resolve()
if (root.parent != state.parent or root.name != "clip-bridge" or state.name != "clip-state"
        or Path(tempfile.gettempdir()).resolve() not in root.parents):
    raise RuntimeError("Only for a temporary native-checks profile.")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from proto_mind import native_bridge, native_codex
from proto_mind.tests.test_native_agent import AgentRPC
from proto_mind.config import ProtoMindConfig


class ClipRPC(AgentRPC):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.model_data[0]["inputModalities"] = ["image", "audio", "text"]

    def request(self, method, params=None, **kwargs):
        if method == "turn/start":
            self.reset_events()
            assert any(i["type"] == "image" for i in params["input"])
            if self.full_access:
                directory = Path(self.workspace).resolve()
                assert state.parent / "ProtoMindWorktrees" in directory.parents
                (directory / "show-me.txt").write_text("repaired\n")
                self.media_events = self.simulate_media(directory)
        return super().request(method, params, **kwargs)

    def _send(self, value):
        self.media_reply = value

    def next_event(self, timeout):
        if getattr(self, "media_events", None):
            event = next(self.media_events, None)
            if event is not None:
                return event
            self.media_events = None
        return super().next_event(timeout)

    def tool(self, identifier, name, **arguments):
        context = {"threadId": self.thread_id, "turnId": "turn"}
        item = {"id": identifier, "type": "dynamicToolCall", "tool": name, "arguments": arguments}
        yield {"method": "item/started", "params": dict(**context, item=item)}
        yield {"method": "proto_mind/workspace_call", "params": {
            "id": identifier, "params": dict(**context, tool=name, arguments=arguments)}}
        assert self.media_reply["id"] == identifier
        reply = self.media_reply["result"]
        assert reply["success"], reply["contentItems"][0]["text"]
        yield {"method": "item/completed", "params": dict(**context, item=dict(**item, success=True))}
        return reply["contentItems"]

    def simulate_media(self, directory):
        frame = yield from self.tool("detail", "pm_clip_frame", ms=500)
        assert frame[-1]["type"] == "inputImage" and frame[-1]["imageUrl"].startswith("data:image/jpeg;base64,")
        (state / "frame-verified").touch()
        if not (state / "capture-fixture-only").exists():
            return
        output = directory / ".build"
        output.mkdir()
        executable = output / "ShowMeSample"
        source = Path(__file__).parent / "Fixtures/ShowMeWindow.swift"
        subprocess.run(["/usr/bin/swiftc", str(source), "-o", str(executable)],
                       check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=20)
        window = subprocess.Popen([str(executable)], cwd=directory,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        try:
            for i in range(12):
                time.sleep(.25)
                listing = yield from self.tool(f"windows-{i}", "pm_record_replay", action="list", window_id=None)
                windows = json.loads(listing[0]["text"])
                if windows:
                    break
            assert len(windows) == 1
            yield from self.tool("start", "pm_record_replay", action="start", window_id=windows[0]["window_id"])
            time.sleep(1.9)
            result = yield from self.tool("stop", "pm_record_replay", action="stop")
            assert json.loads(result[0]["text"])["recorded"] is True
        finally:
            if window.poll() is None:
                window.terminate()
                window.wait(timeout=4)


class ClipBackend(native_bridge.NativeBackend):
    def dispatch(self, method, params, emit, request_id):
        if method == "show_me_capabilities" and (state / "simulate-old-bridge").exists():
            return {"version": 0}
        return super().dispatch(method, params, emit, request_id)


project = root.parent / "clip-project"
if not (project / ".git").exists():
    project.mkdir(exist_ok=True)
    subprocess.run(["/usr/bin/git", "init", "-q", str(project)], check=True)
    (project / "show-me.txt").write_text("initial\n")
    (project / ".gitignore").write_text(".build/\n")
    for command in (["add", "show-me.txt", ".gitignore"], ["-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "baseline"]):
        subprocess.run(["/usr/bin/git", "-C", str(project), "-c", "core.hooksPath=/dev/null", *command], check=True)
native_codex.find_codex_executable = lambda: "/no-real-codex"
native_codex.discover_computer_use = lambda: {}
ProtoMindConfig.from_env = staticmethod(lambda *a, **kw: ProtoMindConfig(data_dir=root / "proto_mind/data"))
backend = ClipBackend(root, state, subscription_factory=lambda state: native_codex.CodexSubscription(state, transport_factory=ClipRPC))
native_bridge.serve(backend, sys.stdin, sys.stdout)
