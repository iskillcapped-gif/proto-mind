"""HTTP fixture for the installed CLI. Used by the Python and Swift integration suites only."""

import http.server
import json
from pathlib import Path
import tempfile
import threading
import time

from proto_mind import native_codex as codex


class Endpoint(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/responses":
            return self.send_error(404)
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
        calls = self.server.calls
        calls.append(payload)
        num = len(calls)
        if num > 40:
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def out(kind, **data):
            blob = json.dumps(dict(type=kind, **data))
            self.wfile.write(f"event: {kind}\ndata: {blob}\n\n".encode())
            self.wfile.flush()

        rid = f"resp_{num}"
        out("response.created", response=dict(id=rid, status="in_progress"))
        if self.server.pause is True or self.server.pause == num:
            self.server.pause = False
            self.server.ready.set()
            self.server.proceed.wait(10)
        item = dict(
            type="message",
            id=f"msg_{num}",
            role="assistant",
            phase="final_answer",
            content=[dict(type="output_text", text=f"Reply {num}")],
        )
        if num in self.server.commands:
            command = self.server.commands[num]
            args = command if isinstance(command, dict) else {"cmd": command}
            item = dict(
                type="function_call",
                id=f"fc_{num}",
                name="exec_command",
                call_id=f"call_{num}",
                arguments=json.dumps(args),
            )
        out("response.output_item.added", item=item, output_index=0)
        out("response.output_item.done", item=item, output_index=0)
        out(
            "response.completed",
            response=dict(
                id=rid,
                status="completed",
                output=[item],
                usage=dict(input_tokens=12000 + num, output_tokens=10, total_tokens=12010 + num),
            ),
        )


def catalog():
    models = []
    for i, name in enumerate(("gpt-6.2-sol", "gpt-6.3-astra")):
        models.append(
            dict(
                slug=name,
                display_name=name,
                description="Test",
                priority=i,
                default_reasoning_level="low",
                supported_reasoning_levels=[dict(effort=v, description=v) for v in ("low", "high")],
                shell_type="shell_command",
                visibility="list",
                supported_in_api=True,
                base_instructions="Use only the local test fixture.",
                supports_reasoning_summaries=True,
                support_verbosity=True,
                default_reasoning_summary="none",
                supports_reasoning_effort_updates=True,
                supports_parallel_tool_calls=True,
                context_window=272000,
                experimental_supported_tools=[],
                input_modalities=["text", "image"],
                truncation_policy=dict(mode="tokens", limit=10000),
            )
        )
    return {"models": models}


class LoopbackRPC(codex.CodexRPC):
    def request(self, method, params=None, **kwargs):
        if method == "account/read":
            return {"account": {"type": "chatgpt", "email": "fixture@example.invalid"}}
        return super().request(method, params, **kwargs)


def command_for(root, server):
    original = codex.codex_process_command

    def local_command(executable, home, workspace, **kwargs):
        if root not in home.resolve().parents or root not in workspace.resolve().parents:
            raise RuntimeError("Refusing to use a non-test Codex directory.")
        catalog_path = home / "lab.json"
        catalog_path.write_text(json.dumps(catalog()))
        (home / "config.toml").write_text(f"""
model="gpt-6.2-sol"
model_catalog_json={json.dumps(str(catalog_path))}
check_for_update_on_startup=false
[model_providers.lab]
name="Local test"
wire_api="responses"
base_url="http://127.0.0.1:{server.server_port}/v1"
request_max_retries=0
stream_max_retries=0
""")
        args = original(executable, home, workspace, **kwargs)
        args[args.index('model_provider="openai"')] = 'model_provider="lab"'
        return args

    return local_command


class FixtureSubscription(codex.CodexSubscription):
    """Only loaded in a temporary native test bridge. Local replies, no user profile."""

    server = None

    def __init__(self, state, **kwargs):
        root = Path(state).resolve().parent
        if root.name == "pm" and Path(state).name == "state":
            root = root.parent
        if (
            root.parent != Path(tempfile.gettempdir()).resolve()
            or not root.name.startswith("proto-native-checks-")
            or Path(state).name not in ("controls-state", "state")
            or (Path(state) / "codex-profile" / "auth.json").exists()
        ):
            raise RuntimeError("Expected a blank temporary test profile.")
        if type(self).server is None:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
            server.calls, server.commands, server.pause = [], {}, False
            server.ready, server.proceed = threading.Event(), threading.Event()
            if not (root / "ready").exists():
                server.commands[1] = "printf 'expected' > probe.txt"
                server.pause = True

                def resume():
                    if server.ready.wait(30):
                        (root / "ready").touch()
                        for _ in range(450):
                            if (root / "proceed").exists():
                                break
                            time.sleep(0.02)
                        server.proceed.set()

                threading.Thread(target=resume, daemon=True).start()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            type(self).server = server
            codex.codex_process_command = command_for(root, server)
        super().__init__(state, transport_factory=LoopbackRPC, **kwargs)
