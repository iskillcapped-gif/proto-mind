"""Disposable media, fake paid transports and real isolated Git checkouts."""
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

from proto_mind import native_bridge, native_codex
from proto_mind.config import ProtoMindConfig
from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION, AgentRun
from proto_mind.native_agent_contract import build_agent_contract, validate_agent_contract
from proto_mind.native_show_me import ShowMe
from proto_mind.native_workspace_tools import WorkspaceTools, validate_arguments
from proto_mind.native_worktrees import git
from proto_mind.tests.test_native_agent import AgentRPC


class ShowMeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pm-clip-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "state"
        self.packets = self.state / "ShowMePackets"
        self.packets.mkdir(parents=True)
        self.task = str(uuid4())
        self.rpcs = []

        def transport(*args, **kwargs):
            rpc = AgentRPC(*args, **kwargs)
            rpc.model_data[0]["inputModalities"] = ["text", "image", "audio"]
            if rpc.full_access and getattr(self, "exercise_tools", False):
                media_rows = []
                for tool in ("pm_clip_frame", "pm_record_replay"):
                    for phase in ("started", "completed"):
                        media_rows.append({"method": "item/" + phase, "params": {
                            "threadId": rpc.thread_id, "turnId": "turn",
                            "item": {"id": "unit-" + tool, "type": "dynamicToolCall", "tool": tool,
                                     "arguments": {"private": "DO_NOT_LOG"}, "success": True}}})
                rpc.events[:0] = media_rows
            self.rpcs.append(rpc)
            return rpc

        self.backend = native_bridge.NativeBackend(
            self.root / "pm", self.state,
            subscription_factory=lambda state: native_codex.CodexSubscription(state, transport_factory=transport))
        self.addCleanup(self.backend.close)
        for p in (patch.object(native_codex, "find_codex_executable", return_value="/test/codex"),
                  patch.object(native_codex, "discover_computer_use", return_value={}),
                  patch.object(ProtoMindConfig, "from_env", return_value=ProtoMindConfig(data_dir=self.root / "pm/proto_mind/data"))):
            p.start()
            self.addCleanup(p.stop)
        stream = io.BytesIO()
        with wave.open(stream, "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", ""))
            audio.writeframes(bytes(32000))
        self.payload = dict(version=1, conversation=self.task, mode="chat", start=111000, end=112000, replay=False,
                            frames=[{"ms": 111250, "jpeg": base64.b64encode(b"\xff\xd8\xfftest\xff\xd9").decode()}],
                            audio=base64.b64encode(stream.getvalue()).decode())

    def invoke(self, method, **args):
        return self.backend.dispatch(method, args, lambda _: None, str(uuid4()))

    def packet(self, **args):
        encoded = json.dumps({**self.payload, **args}).encode()
        item = str(uuid4())
        (self.packets / (item + ".json")).write_bytes(encoded)
        return dict(id=item, sha256=hashlib.sha256(encoded).hexdigest())

    def read(self, ref):
        return ShowMe.read(self.state, ref, conversation=self.task, mode="chat")

    def send(self, ref, **args):
        return self.invoke("process", **{"conversation_id": self.task, "text": "Show Me · explain this",
                                       "show_me": ref, "cloud_consent": True, "provider": "codex", **args})

    def checkout(self):
        source = self.root / "my project"
        source.mkdir()
        git(source, "init", "-q")
        for name in ("app.txt", "other.txt", "retired.txt"):
            (source / name).write_text("before\n")
        git(source, "add", ".")
        git(source, "-c", "user.name=Test", "-c", "user.email=pm@example.invalid", "commit", "-qm", "baseline")
        (source / "other.txt").write_text("owner's draft")
        work = self.invoke("workspace_worktree", workspace_root=str(source))
        self.review = dict(source_project=str(source), workspace_root=work["path"], base_commit=work["base_commit"])
        return source, Path(work["path"])

    def test_scoped_packet(self):
        packet = self.packet()
        self.assertEqual(self.read(packet).frames[0]["ms"], 111250)
        for bad in (dict(audio="invalid"), dict(start=-1), dict(end=292000), dict(frames=[] ,audio=None),
                    dict(conversation=str(uuid4())), dict(mode="full_access"), dict(replay=True),
                    dict(frames=self.payload["frames"]*2), dict(end=111250), dict(audio="YWJj")):
            with self.subTest(field=list(bad)), self.assertRaises(ValueError):
                self.read(self.packet(**bad))
        for bad in (dict(id="../../outside"), dict(sha256="a"*64), dict(id=12)):
            with self.assertRaises(ValueError):
                self.read({**packet, **bad})
        original = self.packets / (packet["id"] + ".json")
        other = self.root / "another"
        original.rename(other)
        original.symlink_to(other)
        with self.assertRaises(ValueError):
            self.read(packet)

    def test_chat_uses_selected_subscription_and_times_not_paths(self):
        packet = self.packet()
        result = self.send(packet)
        self.assertEqual(result["show_me"], packet)
        calls = dict(self.rpcs[-1].calls)
        self.assertEqual(calls["thread/start"]["sandbox"], "read-only")
        self.assertNotIn("dynamicTools", calls["thread/start"])
        items = calls["turn/start"]["input"]
        self.assertEqual([i["type"] for i in items], ["text", "text", "audio", "text", "image"])
        self.assertEqual(items[-2]["text"], "111.250 s")
        self.assertTrue(items[2]["url"].startswith("data:audio/wav;base64,"))
        self.assertNotIn(str(self.packets), json.dumps(items))
        self.assertNotIn("base64,", json.dumps(result))

    def test_no_fallback_or_unannounced_tools(self):
        self.assertEqual(self.invoke("show_me_capabilities")["version"], 1)
        packet = self.packet()
        for provider in ("api", "mock", "claude", "ollama"):
            with self.assertRaises(ValueError):
                self.send(packet, provider=provider)
        with self.assertRaises(ValueError):
            self.send(packet, cloud_consent=False)
        rpc = self.backend.subscription.connect()
        rpc.model_data[0]["inputModalities"] = ["image"]
        with self.assertRaisesRegex(ValueError, "audio"):
            self.send(packet)
        self.assertNotIn("turn/start", dict(rpc.calls))
        with self.assertRaises(ValueError):
            validate_arguments("pm_clip_frame", {"ms": 111200})
        catalog = WorkspaceTools("r", self.task, lambda _: None, media=self.read(packet)).catalog
        self.assertNotIn("pm_record_replay", catalog)
        self.assertEqual(validate_arguments("pm_clip_frame", {"ms": 111200}, catalog)["ms"], 111200)

    def test_repair_requires_the_actual_worktree_and_a_grant(self):
        root, copy = self.checkout()
        self.exercise_tools = True
        ref = self.packet(mode="full_access", replay=True)
        for target in (root, copy):
            workspace = str(target)
            grant = self.invoke("agent_access", conversation_id=self.task, mode="full_access",
                                cloud_consent=True, workspace_root=workspace, confirmation=FULL_ACCESS_CONFIRMATION)
            args = dict(workspace_root=workspace, access_mode="full_access", agent_contract_version=3, workspace_tools_version=1)
            with self.assertRaises(ValueError):
                self.send(ref, **args)
            if target == root:
                with self.assertRaisesRegex(ValueError, "isolated"):
                    self.send(ref, **args, access_token=grant["token"])
            else:
                with self.assertRaisesRegex(ValueError, "workspace tools contract"):
                    self.send(ref, workspace_root=workspace, access_mode="full_access",
                              agent_contract_version=2, access_token=grant["token"])
                answer = self.send(ref, **args, access_token=grant["token"])
                calls = dict(self.rpcs[-1].calls)
                self.assertEqual(answer["show_me"], ref)
                self.assertNotIn("DO_NOT_LOG", json.dumps(answer))
                self.assertEqual(calls["thread/start"]["cwd"], workspace)
                self.assertIn("pm_record_replay", [tool["name"] for tool in calls["thread/start"]["dynamicTools"]])
                self.assertEqual(calls["turn/start"]["input"][-1]["type"], "image")
                self.assertNotIn("base64,", json.dumps(answer))

    def test_only_declared_media_tools_can_be_recorded(self):
        def contract(*tools):
            return build_agent_contract(self.root, model="test", reasoning_effort="", computer_use=False,
                                        version=3, media_tools=tools)
        self.assertNotIn("media", contract()["tools"]["workspace"])
        run = AgentRun(self.root, lambda _: None)
        run.attach_contract(contract("pm_clip_frame"))
        for tool in ("pm_record_replay", "pm_unrecognized"):
            with self.assertRaisesRegex(native_codex.CodexConnectionError, "Unknown workspace"):
                run.record({"id": "bad", "type": "dynamicToolCall", "tool": tool}, False)
        run.record({"id": "ok", "type": "dynamicToolCall", "tool": "pm_clip_frame", "arguments": "DO_NOT_LOG"}, True)
        self.assertNotIn("DO_NOT_LOG", json.dumps(run.items))
        invalid = contract()
        invalid["tools"]["workspace"]["media"] = ["pm_unrecognized"]
        with self.assertRaises(ValueError):
            validate_agent_contract(invalid)

    def test_preview_apply_and_check_preserve_other_edits(self):
        root, copy = self.checkout()
        (copy / "app.txt").write_text("after\n")
        (copy / "new file.swift").write_text("hello\n")
        (copy / "retired.txt").unlink()
        result = self.invoke("show_me_preview", **self.review)
        self.assertTrue(result["ready"])
        self.assertEqual(set(result["files"]), {"app.txt", "new file.swift", "retired.txt"})
        self.assertEqual((root / "app.txt").read_text(), "before\n")
        self.assertFalse((root / "new file.swift").exists())
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **self.review, reviewed_digest="0"*64)
        self.assertTrue(self.invoke("show_me_apply", **self.review, reviewed_digest=result["digest"])["applied"])
        self.assertEqual((root / "app.txt").read_text(), "after\n")
        self.assertEqual((root / "other.txt").read_text(), "owner's draft")
        self.assertFalse((root / "retired.txt").exists())
        self.assertEqual((root / "new file.swift").read_text(), "hello\n")
        self.assertEqual(git(root, "diff", "--cached"), "")
        self.assertEqual(git(copy, "diff", "--cached"), "")
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **self.review, reviewed_digest=result["digest"])

    def test_stale_preview_and_conflicts_never_apply(self):
        root, copy = self.checkout()
        (copy / "app.txt").write_text("first")
        result = self.invoke("show_me_preview", **self.review)
        (copy / "app.txt").write_text("second")
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **self.review, reviewed_digest=result["digest"])
        (root / "app.txt").write_text("manual")
        result = self.invoke("show_me_preview", **self.review)
        self.assertFalse(result["ready"])
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **self.review, reviewed_digest=result["digest"])
        self.assertEqual((root / "app.txt").read_text(), "manual")
        (copy / "spoof").symlink_to(root / "app.txt")
        with self.assertRaises(ValueError):
            self.invoke("show_me_preview", **self.review)

    def test_only_reviewed_source_can_receive_patch(self):
        root, copy = self.checkout()
        (copy / "app.txt").write_text("repaired\n")
        preview = self.invoke("show_me_preview", **self.review)
        for other in (copy, self.root, root / "other.txt"):
            with self.assertRaises(ValueError):
                self.invoke("show_me_apply", **{**self.review, "source_project": str(other)},
                            reviewed_digest=preview["digest"])
        git(root, "update-index", "--assume-unchanged", "app.txt")
        (root / "app.txt").write_text("owner draft\nbefore\n")
        self.assertFalse(self.invoke("show_me_preview", **self.review)["ready"])
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **self.review, reviewed_digest=preview["digest"])
        self.assertEqual((root / "app.txt").read_text(), "owner draft\nbefore\n")

    def test_repair_from_linked_project_stays_in_that_project(self):
        root, linked = self.checkout()
        work = self.invoke("workspace_worktree", workspace_root=str(linked))
        copy = Path(work["path"])
        (copy / "app.txt").write_text("only in linked project\n")
        args = dict(workspace_root=str(copy), base_commit=work["base_commit"], source_project=str(linked))
        patch = self.invoke("show_me_preview", **args)
        self.assertTrue(patch["ready"])
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **{**args, "source_project": str(root)}, reviewed_digest=patch["digest"])
        self.invoke("show_me_apply", **args, reviewed_digest=patch["digest"])
        self.assertEqual((root / "app.txt").read_text(), "before\n")
        self.assertEqual((linked / "app.txt").read_text(), "only in linked project\n")

    def test_review_refuses_binary_private_and_misleading_paths(self):
        root, copy = self.checkout()
        for name, body in ((".env.local", b"demo"), ("auth.json", b"{}"), ("x.png", b"\x00binary"),
                           ("hidden\u202esh.txt", b"text")):
            with self.subTest(name=name):
                (copy / name).write_bytes(body)
                with self.assertRaises(ValueError):
                    self.invoke("show_me_preview", **self.review)
                self.assertFalse((root / name).exists())
                (copy / name).unlink()

    def test_explicit_local_selection_is_the_base_not_a_proposed_edit(self):
        source, _ = self.checkout()
        (source / "app.txt").write_text("edited and staged\n")
        git(source, "add", "app.txt")
        (source / "app.txt").write_text("newer local draft\n")
        (source / "retired.txt").unlink()
        (source / "new code").mkdir()
        (source / "new code/test.py").write_text("print(123)\n")
        (source / ".credentials.swift").write_text("private")
        (source / "notes.txt").write_text("not part of this review")
        (source / "example.py").symlink_to(source / "app.txt")
        (source / "binary.swift").write_bytes(b"\0test")
        (source / "auth.json").write_text("{}")
        (source / "unselected.swift").write_text("sensitive")
        catalog = self.invoke("show_me_sources", workspace_root=str(source))
        self.assertEqual(catalog["skipped"], 5)
        chosen = {f["path"]: f["stamp"] for f in catalog["files"] if f["path"] != "unselected.swift"}
        self.assertEqual(set(chosen), {"app.txt", "other.txt", "retired.txt", "new code/test.py"})
        request = dict(workspace_root=str(source), local_sources=chosen, base_commit=catalog["base"])
        for name in ("auth.json", "example.py", "missing.swift"):
            with self.assertRaises(ValueError):
                self.invoke("show_me_worktree", **{**request, "local_sources": {name: "removed"}})
        clone = self.invoke("show_me_worktree", **request)
        folder = Path(clone["path"])
        self.assertEqual((folder / "app.txt").read_text(), "newer local draft\n")
        for path in ("unselected.swift", "notes.txt", "retired.txt", "example.py"):
            self.assertFalse((folder / path).exists())
        review = dict(**request, source_project=str(source))
        review["workspace_root"] = str(folder)
        self.assertEqual(self.invoke("show_me_preview", **review)["files"], [])
        (folder / "app.txt").write_text("newer local draft\nverified\n")
        (folder / "new code/test.py").write_text("print(456)\n")
        (folder / "retired.txt").write_text("restored\n")
        (folder / "extra.swift").write_text("import SwiftUI\n")
        preview = self.invoke("show_me_preview", **review)
        self.assertTrue(preview["ready"])
        self.assertEqual(set(preview["files"]), {"app.txt", "new code/test.py", "retired.txt", "extra.swift"})
        self.assertNotIn("owner's draft", preview["patch"])
        self.assertNotIn("-before", preview["patch"])
        self.assertTrue(self.invoke("show_me_apply", **review, reviewed_digest=preview["digest"])["applied"])
        self.assertEqual((source / "app.txt").read_text(), "newer local draft\nverified\n")
        self.assertEqual(git(source, "show", ":app.txt"), "edited and staged")
        self.assertEqual((source / "new code/test.py").read_text(), "print(456)\n")
        self.assertEqual((source / "retired.txt").read_text(), "restored\n")
        self.assertEqual((source / "other.txt").read_text(), "owner's draft")

    def test_selected_edits_rechecked_before_checkout_and_apply(self):
        source, _ = self.checkout()
        catalog = self.invoke("show_me_sources", workspace_root=str(source))
        chosen = {f["path"]: f["stamp"] for f in catalog["files"]}
        args = dict(workspace_root=str(source), local_sources=chosen, base_commit=catalog["base"])
        folder = Path(self.invoke("show_me_worktree", **args)["path"])
        (folder / "other.txt").unlink()
        review = {**args, "workspace_root": str(folder), "source_project": str(source)}
        result = self.invoke("show_me_preview", **review)
        self.assertTrue(result["ready"])
        (source / "other.txt").write_text("keep this edit")
        with self.assertRaises(ValueError):
            self.invoke("show_me_worktree", **args)
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **review, reviewed_digest=result["digest"])
        self.assertEqual((source / "other.txt").read_text(), "keep this edit")
