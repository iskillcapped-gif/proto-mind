"""Real pipes, fake agent. No external services, keys or persistent agent sessions."""
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from proto_mind.acp_agents import AgentError, arguments, catalog, checked, dispatch, inspect_program
from proto_mind.native_acp import ACPTransport
from proto_mind.native_bridge import NativeBackend


SERVER = r'''
import json,sys,os,time
mode=sys.argv[1]
def send(**fields): print(json.dumps({"jsonrpc":"2.0",**fields}),flush=True)
def answer(result): send(id=req["id"],result=result)
def read(): return json.loads(input())
def update(kind,text,session="a"):
    send(method="session/update",params={"sessionId":session,"update":{"sessionUpdate":kind,"content":{"type":"text","text":text}}})
assert "OPENAI_API_KEY" not in os.environ
assert "ANTHROPIC_API_KEY" not in os.environ
assert "PM_TEST_SECRET" not in os.environ
assert "pm-acp-" in os.getcwd()
req=read()
assert req["method"]=="initialize" and req["params"]["clientCapabilities"]["terminal"]==False
if mode=="silent": time.sleep(60)
if mode=="junk": print("BROKEN hidden-server-value",flush=True);sys.exit()
answer({"protocolVersion":1,"agentInfo":{"name":"Synthetic"},"authMethods":[{"id":"cursor_login"}]})
req=read()
if mode.startswith("cursor"):
    assert req["method"]=="authenticate" and req["params"]=={"methodId":"cursor_login"}
    assert os.environ["NO_OPEN_BROWSER"]=="1"
    if mode=="cursor-out":
        send(id=req["id"],error={"code":-32602,"message":"sign in through Terminal"})
        sys.exit()
    answer({})
    req=read()
assert req["method"]=="session/new" and req["params"]["mcpServers"]==[]
if mode=="auth":
    send(id=req["id"],error={"code":-32000,"message":"internal-hidden-value"})
    sys.exit()
opts=[{"id":"which","category":"model","type":"select","currentValue":"a","options":[
        {"group":"Example","options":[{"value":"b","name":"Model B"},{"value":"a","name":"Model A"}]}]},
      {"id":"reason","category":"thought_level","type":"select","currentValue":"low",
       "options":[{"value":"high","name":"High"},{"value":"low","name":"Low"}]}]
if mode=="legacy":
    answer({"sessionId":"a","models":{"currentModelId":"a","availableModels":[{"modelId":"b","name":"Older"}]}})
else: answer({"sessionId":"a","configOptions":opts})
for line in sys.stdin:
    req=json.loads(line)
    if req["method"]=="session/set_config_option":
        assert req["params"]["sessionId"]=="a"
        for row in opts:
            if req["params"]["configId"]==row["id"]:row["currentValue"]=req["params"]["value"]
        answer({"configOptions":opts})
    elif req["method"]=="session/set_model":
        assert req["params"]["modelId"]=="b"
        answer({})
    elif req["method"]=="session/prompt":
        assert "user-input" in req["params"]["prompt"][0]["text"]
        if mode=="broken":sys.exit()
        if mode=="wait":
            update("agent_message_chunk","started")
            nxt=read()
            assert nxt["method"]=="session/cancel" and nxt["params"]["sessionId"]=="a"
            sys.exit()
        assert mode=="legacy" or [v["currentValue"] for v in opts]==["b","high"]
        send(id="tool",method="session/request_permission",params={"sessionId":"a","toolCall":{"title":"forbidden"}})
        assert read()["result"]["outcome"]["outcome"]=="cancelled"
        send(id=40,method="fs/read_text_file",params={"sessionId":"a","path":"x"})
        assert read()["error"]["code"]==-32601
        update("agent_thought_chunk","private-never-forward")
        update("agent_message_chunk","wrong-session","b")
        update("agent_message_chunk","Text ")
        update("agent_message_chunk","OK")
        answer({"stopReason":"max_tokens" if mode=="limits" else "end_turn"})
'''


class ACPTests(unittest.TestCase):
    def setUp(self):
        self.program = inspect_program("stdio", str(Path(sys.executable).resolve()))
        self.mode = "default"
        self.calls = []
        popen = subprocess.Popen

        def launch(argv, **kwargs):
            self.calls.append(argv)
            self.assertEqual(argv, [self.program["path"], *self.program["args"]])
            return popen([sys.executable, "-u", "-c", SERVER, self.mode], **kwargs)

        # Keep Windows' real taskkill cleanup independent of the fixture program.
        scope = SimpleNamespace(**vars(subprocess))
        scope.Popen = launch
        self.guard = patch("proto_mind.native_acp.subprocess", scope)
        self.guard.start()
        self.addCleanup(self.guard.stop)
        env = patch.dict(os.environ, {"OPENAI_API_KEY": "fixture", "ANTHROPIC_API_KEY": "fixture", "PM_TEST_SECRET": "fixture"})
        env.start()
        self.addCleanup(env.stop)

    def test_no_implicit_start_or_shell(self):
        self.assertTrue({"cursor", "hermes", "grok", "antigravity", "copilot", "opencode"} <= {
            x["agent"] for x in catalog()})
        self.assertEqual(arguments("hermes", "hermes-acp.exe"), [])
        self.assertEqual(arguments("grok", "grok"), ["--no-auto-update", "agent", "stdio"])
        for value in (dict(self.program, args=["--other"]), dict(self.program, digest="0"*64)):
            with self.assertRaisesRegex(AgentError, "changed"):
                checked(value)
        for name in ("agent", "./agent", "//share/agent", "C:\\temp\\agent.cmd"):
            with self.assertRaises(AgentError):
                inspect_program("cursor", name)
        self.assertEqual(self.calls, [])

    def test_catalog_and_prompt(self):
        probe = dispatch({"op": "probe", "program": self.program})
        self.assertEqual(probe["metadata"]["server"], "Synthetic")
        self.assertEqual(probe["metadata"]["models"][0], {"id": "b", "name": "Model B"})
        self.assertEqual(probe["metadata"]["effort"], "low")
        stream = []
        connection = ACPTransport(self.program, "high")
        self.assertEqual(connection.answer("b", "", [], "user-input", stream.append), "Text OK")
        self.assertEqual(stream, ["Text ", "OK"])
        self.assertTrue(connection.denied)
        self.assertEqual(len(self.calls), 2)

    def test_cursor_existing_cli_login_only(self):
        self.program = inspect_program("cursor", str(Path(sys.executable).resolve()))
        self.mode = "cursor-in"
        self.assertEqual(ACPTransport(self.program).probe()["server"], "Synthetic")
        self.mode = "cursor-out"
        with self.assertRaisesRegex(AgentError, "login"):
            ACPTransport(self.program).probe()
        self.assertEqual(len(self.calls), 2)

    def test_legacy(self):
        self.mode = "legacy"
        self.assertEqual(ACPTransport(self.program).answer("b", "", [], "user-input", lambda _: None), "Text OK")

    def test_model_no_fallback_and_errors_no_echo(self):
        for mode, error in (("default", "selection"), ("auth", "login"), ("junk", "protocol"), ("silent", "timeout")):
            self.mode = mode
            with self.assertRaises(AgentError) as caught:
                ACPTransport(self.program, startup=0.4 if mode == "silent" else 10).answer("unknown", "", [], "user-input", lambda _: None)
            self.assertEqual(str(caught.exception), "ACP: " + error)

    def test_no_retry_or_partial_success(self):
        for mode, error in (("broken", "closed"), ("limits", "incomplete")):
            self.mode = mode
            with self.assertRaisesRegex(AgentError, error):
                ACPTransport(self.program, "high").answer("b", "", [], "user-input", lambda _: None)
        self.assertEqual(len(self.calls), 2)

    def test_interrupt(self):
        self.mode = "wait"
        conn = ACPTransport(self.program, "high")
        started = threading.Event()
        outcome = []

        def request():
            try:
                conn.answer("b", "", [], "user-input", lambda _: started.set())
            except AgentError as exc:
                outcome.append(exc.code)
        worker = threading.Thread(target=request)
        worker.start()
        self.assertTrue(started.wait(8))
        conn.cancel()
        worker.join(timeout=6)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcome, ["cancelled"])
        self.assertEqual(conn.process.returncode, 0)

    def test_native_turn_and_journal(self):
        with tempfile.TemporaryDirectory() as top:
            backend = NativeBackend(Path(top)/"core", Path(top)/"state")
            try:
                params = dict(conversation_id=str(uuid4()), run_id=str(uuid4()), provider="acp", model="b",
                              reasoning_effort="high", access_mode="chat", acp_program=self.program, text="user-input")
                for change in ({"cloud_consent": False}, {"cloud_consent": True, "access_mode": "full_access"},
                               {"cloud_consent": True, "api_workspace_tools": True}):
                    with self.assertRaises(ValueError):
                        backend.process({**params, **change}, lambda _: None, str(uuid4()))
                self.assertFalse(self.calls)
                events = []
                params["cloud_consent"] = True
                reply = backend.process(params, events.append, str(uuid4()))
                self.assertTrue(reply["text"].startswith("Proto-Mind: Text OK"))
                self.assertEqual(reply["work_session"]["provider"], "acp")
                self.assertNotIn("private-never-forward", json.dumps([events, reply]))
                self.assertNotIn(self.program["digest"], json.dumps(reply))
                self.assertEqual(len(self.calls), 1)
            finally:
                backend.close()
