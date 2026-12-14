"""Verify the bundled SDK transport, never send a prompt to a model."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import claude_agent_sdk as sdk

from proto_mind.native_claude import environment, executable, profile_directory
from proto_mind.native_claude_transcripts import pin_resume_point


async def signed_out(binary, profile):
    # Use the shipped CLI, but no API key or user profile, and no query().
    options = sdk.ClaudeAgentOptions(
        cli_path=str(binary),
        cwd=str(profile),
        tools=[],
        permission_mode="dontAsk",
        setting_sources=[],
        strict_mcp_config=True,
        extra_args={"no-session-persistence": None},
    )
    async with sdk.ClaudeSDKClient(options=options) as client:
        assert isinstance(await client.get_server_info(), dict)
    print("Signed out Claude SDK startup and shutdown verified")


class Offline:
    """Only the network end is replaced. Use the pinned SDK's options and message classes."""

    def __init__(self, options):
        assert options.permission_mode == "dontAsk" and not options.tools
        self.updates = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def query(self, messages):
        async for m in messages:
            if m.get("uuid"):
                await self.updates.put(m)
            else:
                assert "Задание" in m["message"]["content"][0]["text"]

    async def receive_messages(self):
        session = str(uuid4())
        for index in range(2):
            update = await asyncio.wait_for(self.updates.get(), timeout=8)
            body = update["message"]["content"]
            assert body[0]["text"] == "Уточнение " + str(index) + "а" * 65536
            yield sdk.UserMessage(content=body, uuid=update["uuid"])
        yield sdk.StreamEvent(
            uuid=str(uuid4()),
            session_id=session,
            event={
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "Ответ получен 🦋"},
            },
        )
        yield sdk.ResultMessage("success", 20, 10, False, 1, session, result="Ответ получен 🦋")


def exercise(profile):
    cmd = [sys.executable, "-X", "utf8", "-B", "-S", "-u", str(Path(__file__).resolve()), "--synthetic"]

    def line(data):
        return (json.dumps(data, ensure_ascii=False) + "\n").encode()

    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        p.stdin.write(
            line(
                dict(
                    workspace=str(profile),
                    model="test",
                    cli=str(executable()),
                    tools=[],
                    history=[],
                    prompt="Задание",
                    instructions="",
                    full_access=False,
                    images=[],
                    effort="",
                )
            )
        )
        p.stdin.flush()
        first = json.loads(p.stdout.readline())
        assert first["event"] == "steering_ready", first
        ids = [str(uuid4()) for _ in range(2)]
        body = b"".join(
            line(
                dict(
                    event="update",
                    id=i,
                    content=[dict(type="text", text="Уточнение " + str(n) + "а" * 65536)],
                )
            )
            for n, i in enumerate(ids)
        )
        p.stdin.write(body[:25])
        p.stdin.flush()
        p.stdin.write(body[25:])
        p.stdin.flush()
        # Leave stdin open. The child must exit when the answer is complete.
        events = [json.loads(raw) for raw in p.stdout]
        assert p.wait(5) == 0
        assert [r["id"] for r in events if r["event"] == "update_ack" and r["status"] == "accepted"] == ids, (
            events
        )
        assert [r["id"] for r in events if r["event"] == "update_delivered"] == ids, events
        assert events[-1]["success"] and events[-1]["text"] == "Ответ получен 🦋", events
    print("Two synthetic Unicode Claude corrections and completion verified")


if __name__ == "__main__":
    if "--synthetic" in sys.argv:
        from proto_mind.native_claude_worker import main

        sdk.ClaudeSDKClient = Offline
        main()
    else:
        with tempfile.TemporaryDirectory(prefix="PM Claude Проверка ") as tmp:
            state = Path(tmp)
            profile = profile_directory(state, create=True)
            if os.name == "nt":
                env = environment(state)
                env.update(USERPROFILE=tmp, HOME=tmp, APPDATA=tmp, LOCALAPPDATA=tmp)
                os.environ.clear()
                os.environ.update(env)
                asyncio.run(asyncio.wait_for(signed_out(executable(), profile), 40))
            exercise(profile)
            session, leaf = str(uuid4()), str(uuid4())
            p = profile / "projects" / "test" / (session + ".jsonl")
            p.parent.mkdir(parents=True)
            p.write_bytes((json.dumps(dict(type="assistant", uuid=leaf)) + "\n").encode())
            assert pin_resume_point(profile, session, leaf)
            assert json.loads(p.read_bytes().splitlines()[-1])["leafUuid"] == leaf
            print("Claude local transcript resume point verified")
