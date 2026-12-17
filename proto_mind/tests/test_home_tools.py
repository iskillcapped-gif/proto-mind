"""Offline home-chat checks through the actual bridge, provider turn loop and journal."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from proto_mind import native_codex as codex
from proto_mind.native_bridge import NativeBackend
from proto_mind.native_workspace_tools import CATALOG, HOME_CATALOG, WorkspaceTools, validate_arguments
from proto_mind.tests.test_native import FakeRPC


class HomeRPC(FakeRPC):
    def __init__(self, executable, home, workspace):
        super().__init__(executable, home, workspace)
        self.replies = []
        attrs = {"threadId": self.thread_id, "turnId": "turn"}
        call = dict(attrs, tool="pm_overview", arguments={}, callId="call")
        self.events[:0] = [
            {"method": "item/started", "params": dict(attrs, item=dict(call, id="call", type="dynamicToolCall", status="inProgress"))},
            {"method": "proto_mind/workspace_call", "params": {"id": 123, "params": call}},
            {"method": "item/completed", "params": dict(attrs, item=dict(call, id="call", type="dynamicToolCall", status="completed"))},
        ]

    def _send(self, message):
        self.replies.append(message)


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ids = dict(conversation_id=str(uuid4()), run_id=str(uuid4()))
        self.bridge = NativeBackend(self.root/"core", self.root/"state",
            subscription_factory=lambda path: codex.CodexSubscription(path, transport_factory=HomeRPC))
        self.addCleanup(self.bridge.close)
        self.params = dict(self.ids, provider="codex", text="Summarize my current tasks", cloud_consent=True,
                           access_mode="chat", workspace_tools_version=1, pm_control=True)
        self.calls = []

    def answer(self, event):
        if event["event"] != "workspace_tool":
            return
        self.calls.append(event)
        self.bridge.workspace_tools.resolve(dict(
            request_id=event["request_id"], call_id=event["call_id"],
            success=True, result={"name": "Private synthetic response"}, error=""))

    def test_codex_coordinator_respects_chat_policy_and_has_own_binding(self):
        with patch.object(codex.shutil, "which", return_value="/not-executed/codex"):
            result = self.bridge.process(self.params, self.answer, "live-test")
        rpc = self.bridge.subscription.rpc
        start, = [p for method, p in rpc.calls if method == "thread/start"]
        self.assertEqual(start["sandbox"], "read-only")
        self.assertIn("pm_overview", start["developerInstructions"])
        self.assertEqual(HOME_CATALOG.keys(), {tool["name"] for tool in start["dynamicTools"]})
        self.assertEqual([item["name"] for item in self.calls], ["pm_overview"])
        self.assertTrue(rpc.replies[0]["result"]["success"])
        self.assertNotIn("Private synthetic", json.dumps(result))
        self.assertIn("Hello operator", result["text"])
        self.assertIsNone(rpc.workspace_tools)
        link = self.bridge.subscription.threads.binding(self.ids["conversation_id"], None, mode="chat")
        self.assertEqual(link["instruction_contract_hash"], codex.current_instruction_contracts(control=True)["chat"])
        self.assertNotEqual(link["instruction_contract_hash"], codex.current_instruction_contracts()["chat"])

    def test_api_hidden_escalation_rejected_and_result_delivered(self):
        params = dict(self.params, provider="api", model="local-test",
                      api_connection={"format":"responses","key":"fixture","endpoint":"http://127.0.0.1:1/v1"})
        captures = []

        def exchange(transport, payload, responses, on_delta):
            captures.append(payload)
            if len(captures) == 1:
                return "", [], [{"id":"a","name":"pm_computer_action","arguments":"{}"},
                                {"id":"b","name":"pm_overview","arguments":"{}"}]
            return "Completed check", [], []

        with patch("proto_mind.native_api_tools.exchange", side_effect=exchange):
            result = self.bridge.process(params, self.answer, "test-request")
        self.assertEqual(len(captures), 2)
        self.assertEqual({row["name"] for row in captures[0]["tools"]}, HOME_CATALOG.keys())
        self.assertEqual(captures[0]["instructions"].count("Home catalog:"), 1)
        self.assertIn("Private synthetic", json.dumps(captures[1]["input"]))
        self.assertNotIn("Private synthetic", json.dumps(result))
        self.assertEqual([item["name"] for item in self.calls], ["pm_overview"])

    def test_reject_unscoped_requests(self):
        for change in ({"provider":"mock"}, {"workspace_root":str(self.root)}, {"external_source":"another"},
                       {"delegated_input":True}, {"branch_from":{"ref":{}}},
                       {"pm_control":"true"}, {"pm_control":1}, {"workspace_tools_version":0}, {"cloud_consent":False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.bridge.process(dict(self.params, **change), self.answer, "never")
        self.assertFalse(self.calls)
        self.assertIsNone(self.bridge.subscription.rpc)

    def test_codex_replayed_call_is_not_a_second_assignment(self):
        channel = WorkspaceTools("turn", "chat", lambda _: None, control=True, restricted=True)
        self.addCleanup(channel.cancel)
        channel.set_active(("thread-1", "turn-1"))
        command = dict(threadId="thread-1", turnId="turn-1", tool="pm_create_task",
                       arguments=dict(title="First", project_path=None))
        with patch.object(channel, "call", return_value={"id": "first"}) as send:
            self.assertFalse(channel.codex_call(command)["success"])
            self.assertTrue(channel.codex_call(dict(command, callId="t1"))["success"])
            self.assertFalse(channel.codex_call(dict(command, callId="t1"))["success"])
            send.assert_called_once()

    def test_separate_catalogs(self):
        channel = WorkspaceTools("turn", "chat", lambda _: None, control=True, restricted=True)
        self.addCleanup(channel.cancel)
        self.assertNotIn("pm_overview", CATALOG)
        for key in ("pm_screen_capture","pm_document_read","pm_call_service","pm_browser_action"):
            self.assertNotIn(key, channel.catalog)
        for name, args in [("pm_side_window", {"number":True, "visible":True}),
                           ("pm_side_window", {"number":3, "visible":True}),
                           ("pm_manage_task", {"action":"delete"}),
                           ("pm_overview", {"provider":"attempt"})]:
            with self.assertRaises(ValueError):
                validate_arguments(name, args, channel.catalog)
