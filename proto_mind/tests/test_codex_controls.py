"""Task controls must stay bound to their originating request, even during UI changes."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from proto_mind.native_codex import CodexConnectionError, model_options
from proto_mind.native_codex_controls import CodexControls, context_usage, delegation, digest, terminal_rows
from proto_mind.native_codex_features import capabilities
from proto_mind.native_file_tools import search, update
from proto_mind.native_steering import LiveSteering
from proto_mind.native_task_metrics import tree
from proto_mind.native_work_sessions import _validate_codex_metadata
from proto_mind.native_workspace import WorkspaceReader


class CodexControlsTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.channel = LiveSteering("req", str(uuid4()), self.events.append)
        self.session = SimpleNamespace(record={"id": str(uuid4())}, observe=Mock())
        self.rpc = SimpleNamespace(capabilities={"switch", "ask", "terminals"}, request=Mock())
        self.controls = CodexControls(
            self.channel, SimpleNamespace(account_key=digest("owner")), self.session, "project"
        )
        self.controls.models = model_options(
            [
                dict(
                    model="next",
                    defaultReasoningEffort="high",
                    supportedReasoningEfforts=[{"reasoningEffort": "high"}],
                )
            ]
        )
        self.controls.bind(("thread", "turn"), self.rpc)
        self.addCleanup(self.controls.close)
        self.params = dict(
            request_id="req",
            conversation_id=self.channel.conversation_id,
            token=self.channel.target[0],
            cloud_consent=True,
            action_id=str(uuid4()),
            action="switch",
            model="next",
            effort="high",
        )

    def test_windows_project_and_review_require_ready_sandbox(self):
        from proto_mind import native_codex as codex

        with TemporaryDirectory() as root, patch.object(codex.sys, "platform", "win32"):
            home = Path(root)
            for mode in ("review", "project"):
                arguments = codex.codex_process_command("codex.exe", home, home, **{mode: True})
                self.assertIn("features.prefer_mxc=true", arguments)
                self.assertIn('windows.sandbox="unelevated"', arguments)
                with self.assertRaises(CodexConnectionError):
                    codex.codex_process_command("other.cmd", home, home, **{mode: True})
            (home / "config.toml").write_text('[windows]\nsandbox="elevated"')
            self.assertNotIn(
                'windows.sandbox="unelevated"',
                codex.codex_process_command("codex.exe", home, home, project=True),
            )
            for result in ({}, {"status": "notConfigured"}, {"status": "disabled"}):
                rpc = SimpleNamespace(request=Mock(return_value=result))
                with self.assertRaises(CodexConnectionError):
                    codex.CodexRPC._check_windows_sandbox(rpc)
            rpc = SimpleNamespace(request=Mock(return_value={"status": "ready"}))
            codex.CodexRPC._check_windows_sandbox(rpc)
            rpc.request.assert_called_once_with("windowsSandbox/readiness", timeout=15)

    def test_maintenance_failure_always_releases_busy_and_resets_owner(self):
        from proto_mind.native_codex_actions import _exclusive

        backend = SimpleNamespace(
            busy=threading.Lock(),
            closing=threading.Event(),
            subscription_state={},
            _subscription_factory=Mock(side_effect=OSError("unavailable")),
        )
        for fail_at_connect in (True, False):
            if not fail_at_connect:
                backend._subscription_factory = Mock(
                    return_value=SimpleNamespace(
                        prepare_turn=Mock(), close=Mock(side_effect=OSError("interrupted"))
                    )
                )
            with self.assertRaises(OSError):
                with _exclusive(backend, "req"):
                    self.assertTrue(backend.busy.locked())
            self.assertFalse(backend.busy.locked())
            self.assertIsNone(backend.active_maintenance)

    def test_missing_field_or_companion_method_disables_control(self):
        def schema(methods):
            return dict(
                oneOf=[
                    dict(properties=dict(method={"enum": [m]}, params={"$ref": "#/definitions/" + str(i)}))
                    for i, m in enumerate(methods)
                ],
                definitions={
                    str(i): {"properties": dict.fromkeys(keys)} for i, keys in enumerate(methods.values())
                },
            )

        methods = {
            "thread/fork": ("lastTurnId", "excludeTurns"),
            "thread/turns/list": ("itemsView",),
            "turn/settings/update": ("turnId", "model"),
            "thread/sample": ("expectedTurnId",),
        }
        self.assertEqual(capabilities(schema(methods)), set())
        methods["thread/items/list"] = ("turnId",)
        methods["turn/settings/update"] += ("effort",)
        self.assertEqual(capabilities(schema(methods)), {"branch", "history", "switch"})
        del methods["thread/fork"]
        self.assertNotIn("branch", capabilities(schema(methods)))

    def test_no_switch_on_stale_identity_or_invalid_catalog(self):
        for values in (
            dict(request_id="other"),
            dict(token="other"),
            dict(conversation_id=str(uuid4())),
            dict(model="unlisted"),
            dict(effort="low"),
            dict(cloud_consent=False),
        ):
            with self.subTest(values=values), self.assertRaises((ValueError, CodexConnectionError)):
                self.controls.action({**self.params, "action_id": str(uuid4()), **values})
        self.controls.has_images = True
        with self.assertRaises(CodexConnectionError):
            self.controls.action(self.params)
        self.rpc.request.assert_not_called()

    def test_no_switch_to_vision_only_during_video_with_sound(self):
        self.controls.has_images = self.controls.has_audio = True
        self.controls.models[0]["input_modalities"] = ["text", "image"]
        with self.assertRaisesRegex(CodexConnectionError, "audio"):
            self.controls.action(self.params)
        self.rpc.request.assert_not_called()

    def test_temporary_switch_no_duplicate_on_success_or_uncertainty(self):
        self.rpc.request.return_value = dict(status="applied")
        self.assertEqual(self.controls.action(self.params)["status"], "applied")
        self.rpc.request.assert_called_once_with(
            "turn/settings/update",
            dict(threadId="thread", turnId="turn", model="next", effort="high"),
            timeout=12,
        )
        with self.assertRaises(ValueError):
            self.controls.action(self.params)
        self.rpc.request.side_effect = TimeoutError
        other = {**self.params, "action_id": str(uuid4())}
        with self.assertRaises(TimeoutError):
            self.controls.action(other)
        with self.assertRaises(ValueError):
            self.controls.action(other)
        self.assertEqual(self.rpc.request.call_count, 2)
        self.channel.stop()
        with self.assertRaises(ValueError):
            self.controls.action({**other, "action_id": str(uuid4())})

    def test_declined_switch_and_cross_turn_question(self):
        self.rpc.request.return_value = {"status": "notActive"}
        with self.assertRaises(CodexConnectionError):
            self.controls.action(self.params)
        self.assertIsNone(self.controls.switched)
        self.rpc.request.return_value = {"sourceTurnId": "other", "text": "wrong answer"}
        with self.assertRaises(CodexConnectionError):
            self.controls.action(dict(self.params, action="ask", text="Why?", action_id=str(uuid4())))
        self.assertEqual(self.rpc.request.call_args.args[1]["expectedTurnId"], "turn")

    def test_context_latest_separate_from_spending(self):
        self.assertIsNone(context_usage({"last": {"totalTokens": True}}))
        self.assertIsNone(context_usage({"total": {"totalTokens": 500000}}))
        event = dict(threadId="thread", turnId="other")

        def usage(used, total):
            self.controls.observe(
                "thread/tokenUsage/updated",
                dict(
                    event,
                    tokenUsage={
                        "last": dict(totalTokens=used),
                        "total": dict(totalTokens=total),
                        "modelContextWindow": 112000,
                    },
                ),
            )

        usage(60000, 500000)
        self.assertIsNone(self.controls.usage)
        event["turnId"] = "turn"
        usage(60000, 500000)
        usage(62000, 562000)
        usage(62000, 562000)
        self.assertEqual(
            self.controls.usage, {"used": 62000, "window": 112000, "remaining": 50, "turn_tokens": 122000}
        )
        self.assertEqual(sum(e["event"] == "codex_context" for e in self.events), 2)
        self.controls.bind(None, self.rpc)
        usage(80000, 642000)
        self.assertEqual(self.controls.usage["used"], 62000)

    def test_receipt_no_foreign_identifiers_or_extra_fields(self):
        receipt = self.session.observe.call_args.args[0]["receipt"]
        data = {"provider": "codex", "codex_turn": receipt, "codex_context": dict(used=0)}
        _validate_codex_metadata(data)
        _validate_codex_metadata({"provider": "claude"})
        for changed in [
            dict(provider="claude"),
            dict(codex_turn=dict(receipt, account="name")),
            dict(codex_turn=dict(receipt, turn="bad id")),
            dict(codex_turn=dict(receipt, raw="hidden")),
            dict(codex_context=dict(used=-1)),
            dict(codex_context=dict(used=True)),
            dict(codex_context=dict(used=101, window=200, remaining=120)),
        ]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                _validate_codex_metadata({**data, **changed})

    def test_approval_releases_when_interrupted_and_fails_closed(self):
        message = dict(
            method="item/commandExecution/requestApproval",
            params=dict(itemId="cmd", threadId="thread", turnId="turn", command="echo ok"),
        )
        cancelled = threading.Event()
        for override in ({"turnId": "other"}, {"availableDecisions": ["decline"]}, {"command": "x" * 21000}):
            self.assertEqual(
                self.controls.approve(dict(message, params={**message["params"], **override}), cancelled, {}),
                "decline",
            )
        visible = threading.Event()
        self.channel.emit = lambda e: visible.set() if e["event"] == "codex_approval" else None
        out = []
        waiting = threading.Thread(target=lambda: out.append(self.controls.approve(message, cancelled, {})))
        waiting.start()
        try:
            self.assertTrue(visible.wait(2))
            with self.assertRaises(ValueError):
                self.controls.action(dict(self.params, action="approval", challenge="old", allow=True))
        finally:
            self.controls.close()
            waiting.join(2)
        self.assertEqual(out, ["decline"])

    def test_process_stats_separate_from_commands(self):
        result = terminal_rows(
            {
                "data": [
                    dict(processId="99", command="/bin/zsh -c PRIVATE"),
                    dict(osPid=7, command="/bin/sh", cpuPercent=12, rssKb=904),
                ]
            }
        )
        self.assertEqual(result["rows"][0], {"command": "zsh"})
        self.assertEqual(result["rows"][1], {"command": "sh", "pid": 7, "cpu": 12, "rss_kb": 904})
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(tree(1, {1: 3, 2: 1, 3: 2, 4: 5, 5: 4}), {1, 2, 3})
        self.assertEqual(len(tree(1, {i: 1 for i in range(2, 200)})), 64)

    def test_delegation_is_not_a_user_message(self):
        value = delegation("Claude", "inspect this")
        self.assertEqual(value["input"], [])
        self.assertEqual(
            json.loads(value["toolOutput"]["output"]), {"source": "Claude", "message": "inspect this"}
        )
        with self.assertRaises(ValueError):
            delegation("Claude", "inspect this", (object(),))


class ProjectFilesTests(unittest.TestCase):
    def test_recursive_fuzzy_and_compare_with_protection(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            folder = root / "docs"
            folder.mkdir()
            for name in ["LaunchPlan.md", "LaunchProcess.md", ".LaunchPlan.md"]:
                (folder / name).write_text("One\n")
            (root / "LP.md").write_text("Short")
            (root / "private").mkdir()
            (root / "private" / "LaunchPrivate.md").write_text("Hidden")
            (root / "LaunchPointer.md").symlink_to(folder / "LaunchPlan.md")
            reader = WorkspaceReader(str(root), protected_roots=(root / "private",))
            result = search(reader, "", "lp")
            self.assertEqual(
                [row["path"] for row in result["entries"]],
                ["LP.md", "docs/LaunchPlan.md", "docs/LaunchProcess.md"],
            )
            self.assertTrue(result["read_only"])
            before = reader.read_file("docs/LaunchPlan.md")
            self.assertEqual(update(reader, before), {"changed": False})
            (folder / "LaunchPlan.md").write_text("Two\n")
            diff = update(reader, before)
            self.assertIn("-One\n+Two", diff["patch"])
            self.assertFalse(diff["partial"])
            self.assertNotEqual(diff["file"]["sha256"], before["sha256"])
            (folder / "LaunchPlan.md").unlink()
            (folder / "LaunchPlan.md").symlink_to(root / "private" / "LaunchPrivate.md")
            with self.assertRaises(ValueError):
                update(reader, before)
            for param in ["", "x" * 161, "\0"]:
                with self.assertRaises(ValueError):
                    search(reader, "", param)
