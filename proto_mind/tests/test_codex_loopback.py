"""Opt in with PM_CODEX_LOOPBACK=1. Uses installed CLI, empty homes, no subscription."""

from contextlib import ExitStack
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from proto_mind import native_codex as codex
from proto_mind.native_agent import PROJECT_CONFIRMATION
from proto_mind.native_bridge import NativeBackend, ProtoMindConfig
from proto_mind.tests.codex_transport import command_for, Endpoint, LoopbackRPC


@unittest.skipUnless(os.getenv("PM_CODEX_LOOPBACK") == "1" and shutil.which("codex"), "local CLI opt-in")
class CodexLoopback(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.server.calls, self.server.commands, self.server.pause = [], {}, False
        self.server.ready, self.server.proceed = threading.Event(), threading.Event()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        stack.callback(self.server.server_close)
        stack.callback(self.server.shutdown)
        self.folder = self.root / "work"
        self.folder.mkdir()
        self.project = self.root / "app"
        stack.enter_context(
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.project / "proto_mind/data"),
            )
        )
        stack.enter_context(patch.object(codex, "find_codex_executable", return_value=shutil.which("codex")))
        stack.enter_context(
            patch.object(codex, "codex_process_command", side_effect=command_for(self.root, self.server))
        )
        self.bridge = NativeBackend(
            self.project,
            self.root / "state",
            subscription_factory=lambda state: codex.CodexSubscription(state, transport_factory=LoopbackRPC),
        )
        stack.callback(self.bridge.close)
        self.chat = str(uuid4())
        self.events = []

    def process(self, text, **kwargs):
        self.run_id = str(uuid4())
        result = self.bridge.process(
            dict(
                {
                    "text": text,
                    "conversation_id": self.chat,
                    "run_id": self.run_id,
                    "cloud_consent": True,
                    "provider": "codex",
                    "model": "gpt-6.2-sol",
                    "reasoning_effort": "low",
                    "workspace_root": str(self.folder),
                },
                **kwargs,
            ),
            self.events.append,
            self.run_id,
        )
        return result["work_session"]

    def ref(self, mode="chat"):
        return dict(conversation_id=self.chat, run_id=self.run_id, mode=mode, workspace_root=str(self.folder))

    def manage(self, action, p, **extra):
        return self.bridge.dispatch(
            "codex_manage", dict(p, action=action, **extra), self.events.append, str(uuid4())
        )

    def test_fork_recover_goals_compact_and_external(self):
        first = self.process("A")
        source = self.ref()
        self.assertTrue(first["codex_turn"])
        self.assertEqual(first["codex_context"]["used"], 12011)
        self.process("B")
        restored = self.manage("recover", source)
        self.assertEqual(restored["text"], "Reply 1")
        self.assertEqual(restored["usage"], first["codex_context"])
        self.assertEqual(self.manage("branch", source)["status"], "completed")
        self.assertEqual(len(self.server.calls), 2)
        child = self.process("C", conversation_id=str(uuid4()), branch_from=source)
        self.assertNotEqual(child["codex_turn"]["binding"], first["codex_turn"]["binding"])
        messages = json.dumps(self.server.calls[-1]["input"])
        self.assertIn("Reply 1", messages)
        self.assertNotIn("Reply 2", messages)
        self.assertEqual(
            self.manage("goal_set", source, objective="Test", budget=15000)["goal"]["state"], "paused"
        )
        self.assertEqual(self.manage("goal_get", source)["goal"]["objective"], "Test")
        self.assertIsNone(self.manage("goal_clear", source)["goal"])
        self.assertEqual(len(self.server.calls), 3)
        self.assertEqual(self.manage("compact", source, cloud_consent=True)["status"], "compacted")
        self.process("Delegated", external_source="Claude")
        self.assertIn("function_call_output", json.dumps(self.server.calls[-1]["input"]))

    def test_review(self):
        subprocess.run(["git", "init", "-q", str(self.folder)], check=True)
        (self.folder / "test.txt").write_text("sample")
        result = self.manage(
            "review", {"workspace_root": str(self.folder)}, cloud_consent=True, model="gpt-6.2-sol"
        )
        self.assertEqual(result["status"], "reviewed")
        self.assertTrue(result["text"])

    def project_grant(self):
        return self.bridge.dispatch(
            "agent_access",
            {
                "mode": "project",
                "cloud_consent": True,
                "workspace_root": str(self.folder),
                "confirmation": PROJECT_CONFIRMATION,
                "conversation_id": self.chat,
            },
            self.events.append,
            "enable",
        )["token"]

    def live(self, action, **values):
        target = next(event for event in reversed(self.events) if event["event"] == "steering_ready")
        return self.bridge.dispatch(
            "codex_live",
            dict(
                request_id=self.run_id,
                conversation_id=self.chat,
                token=target["token"],
                action_id=str(uuid4()),
                cloud_consent=True,
                action=action,
                **values,
            ),
            self.events.append,
            "check",
        )

    def test_approval_decline_and_allow_once(self):
        from concurrent.futures import ThreadPoolExecutor
        import time

        token = self.project_grant()
        for index, allow in enumerate([False, True, False]):
            self.events.clear()
            test_file = self.folder / f"sample-{index}.txt"
            self.server.commands[len(self.server.calls) + 1] = dict(
                cmd=f"printf 'test' > {test_file.name}",
                sandbox_permissions="require_escalated",
                justification="Local approval test",
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                active = pool.submit(
                    self.process,
                    f"Approve {index}",
                    access_mode="project",
                    access_token=token,
                    agent_contract_version=2,
                    auto_skills=True,
                    local_skill_selection=True,
                    auto_project_recall=True,
                    project_recall_algorithm="local_content_terms_v3",
                    memory_suggestions=True,
                )
                try:
                    end = time.monotonic() + 10
                    while not active.done() and time.monotonic() < end:
                        request = next((e for e in self.events if e["event"] == "codex_approval"), None)
                        if request:
                            self.assertIn(test_file.name, request["details"])
                            self.assertFalse(test_file.exists())
                            with self.assertRaises(ValueError):
                                self.live("approval", challenge=str(uuid4()), allow=True)
                            self.assertEqual(
                                self.live("approval", challenge=request["challenge"], allow=allow)["status"],
                                "delivered",
                            )
                            with self.assertRaises(ValueError):
                                self.live("approval", challenge=request["challenge"], allow=True)
                            break
                        time.sleep(0.02)
                    else:
                        active.result(timeout=0.5)
                        self.fail("Expected a one-time approval")
                    self.assertEqual(active.result(timeout=10)["access_mode"], "project")
                finally:
                    if not active.done():
                        self.bridge.subscription.cancelled.set()
            self.assertEqual(test_file.exists(), allow)

    def test_background_terminal(self):
        from concurrent.futures import ThreadPoolExecutor

        token = self.project_grant()
        self.server.commands[1] = dict(cmd="sleep 5", yield_time_ms=100)
        self.server.pause = 2
        with ThreadPoolExecutor(max_workers=1) as pool:
            active = pool.submit(
                self.process, "Temporary terminal", access_mode="project", access_token=token
            )
            try:
                if not self.server.ready.wait(6):
                    active.result(timeout=1)
                    self.fail("Expected an active terminal")
                result = self.live("terminals")
                self.assertGreater(len(result["rows"]), 0)
                self.assertEqual(result["rows"][0]["command"], "sleep")
                if os.sys.platform == "darwin":
                    process = next(row for row in result["processes"] if row["command"] == "sleep")
                    self.assertGreater(process["pid"], 0)
                    self.assertGreaterEqual(process["cpu"], 0)
                    self.assertGreater(process["rss_kb"], 0)
            finally:
                self.server.proceed.set()
            active.result(timeout=12)

    def test_project_switch_question(self):
        grant = self.bridge.dispatch(
            "agent_access",
            {
                "mode": "project",
                "cloud_consent": True,
                "workspace_root": str(self.folder),
                "confirmation": PROJECT_CONFIRMATION,
                "conversation_id": self.chat,
            },
            self.events.append,
            "enable",
        )
        self.server.pause = True
        self.server.commands[1] = "printf 'ok' > sample.txt"
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            active = pool.submit(
                self.process, "Do a test", access_mode="project", access_token=grant["token"]
            )
            try:
                if not self.server.ready.wait(5):
                    active.result(timeout=1)
                    self.fail("Expected a live turn")
                token = next(event["token"] for event in self.events if event["event"] == "steering_ready")

                def live(action, **extra):
                    return self.bridge.dispatch(
                        "codex_live",
                        dict(
                            request_id=self.run_id,
                            conversation_id=self.chat,
                            token=token,
                            action_id=str(uuid4()),
                            cloud_consent=True,
                            action=action,
                            **extra,
                        ),
                        self.events.append,
                        "check",
                    )

                self.assertEqual(live("switch", model="gpt-6.3-astra", effort="high")["status"], "applied")
                self.assertIn("rows", live("terminals"))
                self.assertIn("Reply", live("ask", text="Where are we?")["text"])
            finally:
                self.server.proceed.set()
            self.assertEqual(active.result(timeout=15)["access_mode"], "project")
        self.assertEqual((self.folder / "sample.txt").read_text(), "ok")
        self.assertEqual(self.server.calls[-1]["model"], "gpt-6.3-astra")
        self.assertEqual(self.server.calls[-1]["reasoning"]["effort"], "high")
        self.process("Next", access_mode="project", access_token=grant["token"])
        self.assertEqual(self.server.calls[-1]["model"], "gpt-6.2-sol")
        self.assertEqual(self.manage("recover", self.ref("project"))["status"], "recovered")

    def test_fork_project_checkout_and_parent_isolation(self):
        from proto_mind.native_worktrees import git

        git(self.folder, "init", "-q")
        tracked = self.folder / "README.md"
        tracked.write_text("committed")
        git(self.folder, "add", "README.md")
        git(
            self.folder,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-m",
            "Fixture",
        )
        tracked.write_text("unsaved in git")
        parent = self.chat
        token = self.project_grant()
        self.process("Start here", access_mode="project", access_token=token)
        first = self.ref("project")
        self.process("Leave this behind", access_mode="project", access_token=token)
        checkout = self.bridge.dispatch(
            "workspace_worktree", {"workspace_root": str(self.folder)}, self.events.append, "tree"
        )
        other = Path(checkout["path"])
        self.assertEqual((other / "README.md").read_text(), "committed")
        self.assertTrue(checkout["source_has_uncommitted_changes"])
        self.chat = str(uuid4())
        grant = self.bridge.dispatch(
            "agent_access",
            {
                "mode": "project",
                "cloud_consent": True,
                "workspace_root": str(other),
                "confirmation": PROJECT_CONFIRMATION,
                "conversation_id": self.chat,
            },
            self.events.append,
            "enable",
        )
        self.server.commands[3] = "printf 'branch only' > result.md"
        child = self.process(
            "Try another solution",
            workspace_root=str(other),
            branch_from=first,
            access_mode="project",
            access_token=grant["token"],
        )
        self.assertEqual(child["access_mode"], "project")
        self.assertEqual((other / "result.md").read_text(), "branch only")
        self.assertEqual(tracked.read_text(), "unsaved in git")
        self.assertFalse((self.folder / "result.md").exists())
        payload = json.dumps(self.server.calls[2]["input"])
        self.assertIn("Reply 1", payload)
        self.assertNotIn("Reply 2", payload)
        branch_ref = dict(self.ref("project"), workspace_root=str(other))
        self.manage("goal_set", branch_ref, objective="Compare both designs", budget=50000)
        self.process(
            "Summarize",
            workspace_root=str(other),
            access_mode="project",
            access_token=grant["token"],
            session_goal="Compare both designs",
            session_goal_run_id=branch_ref["run_id"],
        )
        self.assertIn("Compare both designs", json.dumps(self.server.calls[-1]["input"]))
        self.chat = parent
        self.process("Continue original", access_mode="project", access_token=token)
        original = json.dumps(self.server.calls[-1]["input"])
        self.assertIn("Reply 2", original)
        self.assertNotIn("Try another solution", original)
        self.assertNotIn("Compare both designs", original)

    def test_out_of_scope_recovery_and_queue_owner(self):
        self.process("A")
        ref = self.ref()
        with self.assertRaises(ValueError):
            self.manage("recover", {**ref, "mode": "project"})
        with self.assertRaises(ValueError):
            self.manage("recover", {**ref, "workspace_root": str(self.project)})
        with self.assertRaises(ValueError):
            self.manage("compact", ref)
        with self.assertRaises(ValueError):
            self.process("Hold this", expected_codex_account="invalid")
        with patch.object(
            LoopbackRPC,
            "request",
            return_value={"account": {"type": "chatgpt", "email": "other@example.invalid"}},
        ):
            with self.assertRaises(ValueError):
                self.manage("recover", ref)
            with self.assertRaises(ValueError):
                self.manage("branch", ref)
            with self.assertRaises(ValueError):
                self.process(
                    "Stop", session_goal="Use the original account", session_goal_run_id=ref["run_id"]
                )
        self.assertEqual(len(self.server.calls), 1)

    @patch.object(codex, "discover_computer_use", return_value={"available": False})
    def test_delegation_in_full_access_without_desktop(self, _):
        from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION

        grant = self.bridge.dispatch(
            "agent_access",
            {
                "mode": "full_access",
                "cloud_consent": True,
                "workspace_root": str(self.folder),
                "confirmation": FULL_ACCESS_CONFIRMATION,
                "conversation_id": self.chat,
            },
            self.events.append,
            "enable",
        )
        result = self.process(
            "Review the draft",
            external_source="Claude",
            access_mode="full_access",
            workspace_tools_version=1,
            agent_contract_version=3,
            access_token=grant["token"],
        )
        self.assertEqual(result["display_status"], "completed")
        messages = self.server.calls[-1]["input"]
        self.assertTrue(
            any(entry["type"] == "function_call_output" and "Claude" in str(entry) for entry in messages)
        )
        self.assertFalse(
            any(entry.get("role") == "user" and "Review the draft" in str(entry) for entry in messages)
        )
