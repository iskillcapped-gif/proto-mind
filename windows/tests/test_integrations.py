import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from proto_mind.native_bridge import NativeBackend
from proto_mind.native_mcp import MCPClient
from proto_mind.native_workspace import WorkspaceReader
from windows.files import page_numbers
from windows.providers import normalized, quota_hint
from windows.storage import Profile, Store


class WindowsWorkflows(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory(prefix="pm integration ")
        self.addCleanup(d.cleanup)
        self.testroot = Path(d.name).resolve()
        self.project = self.testroot / "Проект"
        self.project.mkdir()
        self.profile = Profile(self.testroot / "Данные")
        self.profile.prepare()
        self.backend = NativeBackend(self.profile.core, self.profile.state)
        self.addCleanup(self.backend.close)
        self.key = str(uuid4())

    def call(self, method, **kw):
        return self.backend.dispatch(method, kw, lambda e: None, str(uuid4()))

    def test_memory_review_revision_and_archive(self):
        common = dict(workspace_root=str(self.project), conversation_id=self.key)

        def op(op, **kw):
            return self.call("project_memory_" + op, **common, **kw)

        def save(content, old=""):
            note = dict(kind="project_fact", content=content, basis="Тест", supersedes_id=old)
            preview = op("preview", note=note)
            if not old:
                self.assertEqual(op("list")["items"], [])
            return op(
                "save",
                note=note,
                confirmation_token=preview["confirmation_token"],
                preview_fingerprint=preview["preview_fingerprint"],
                acknowledge_operator_note=True,
            )["item"]

        first = save("Срок 1 мая")
        second = save("Срок 10 мая", first["id"])
        self.assertEqual([it["id"] for it in op("list")["items"]], [second["id"]])
        self.assertEqual(len(op("list", include_history=True)["items"]), 2)
        for action in ("archive", "restore"):
            fields = dict(record_id=second["id"], record_hash=second["record_hash"], action=action)
            preview = op("state_preview", **fields)
            op(
                "state_save",
                **fields,
                confirmation_token=preview["confirmation_token"],
                preview_fingerprint=preview["preview_fingerprint"],
                acknowledge_memory_change=True,
            )
            self.assertEqual(op("list")["active_count"], 0 if action == "archive" else 1)
        other = self.testroot / "Other"
        other.mkdir()
        self.assertEqual(
            self.call("project_memory_list", conversation_id=self.key, workspace_root=str(other))["items"], []
        )

    @unittest.skipUnless(shutil.which("git"), "Git")
    def test_local_repair_review(self):
        def git(*args):
            return subprocess.run(
                [
                    shutil.which("git"),
                    "-C",
                    str(self.project),
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=" + os.devnull,
                    *args,
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

        git("init")
        original = self.project / "start.txt"
        original.write_bytes(b"Original\n")
        git("add", "start.txt")
        git("-c", "user.email=qa@example.invalid", "-c", "user.name=PM QA", "commit", "-m", "Test baseline")
        result = self.call("workspace_worktree", workspace_root=str(self.project))
        checkout = Path(result["path"])
        self.assertTrue(checkout.is_dir())
        store = Store(self.profile)
        try:
            self.assertTrue(store.project(checkout))
        finally:
            store.close()
        (checkout / "start.txt").write_bytes(b"Changed\n")
        params = dict(
            workspace_root=str(checkout), source_project=str(self.project), base_commit=result["base_commit"]
        )
        preview = self.call("show_me_preview", **params)
        self.assertTrue(preview["ready"])
        self.assertIn("+Changed", preview["patch"])
        self.assertEqual(original.read_bytes(), b"Original\n")
        (checkout / "start.txt").write_bytes(b"Different\n")
        with self.assertRaises(ValueError):
            self.call("show_me_apply", **params, reviewed_digest=preview["digest"])
        preview = self.call("show_me_preview", **params)
        self.assertTrue(self.call("show_me_apply", **params, reviewed_digest=preview["digest"])["applied"])
        self.assertEqual(original.read_text(), "Different\n")
        # Voluntary local edits become the baseline, never part of the agent's patch.
        local = self.call("show_me_sources", workspace_root=str(self.project))
        selected = {x["path"]: x["stamp"] for x in local["files"]}
        self.assertEqual(set(selected), {"start.txt"})
        copy = self.call(
            "show_me_worktree",
            workspace_root=str(self.project),
            local_sources=selected,
            base_commit=local["base"],
        )
        second = Path(copy["path"])
        self.assertEqual((second / "start.txt").read_text(), "Different\n")
        (second / "start.txt").write_bytes(b"Different\nMore\n")
        (second / "Extra.py").write_bytes(b"print('Hello')\n")
        args = dict(
            workspace_root=str(second),
            source_project=str(self.project),
            local_sources=selected,
            base_commit=local["base"],
        )
        diff = self.call("show_me_preview", **args)
        self.assertTrue(diff["ready"])
        self.assertNotIn("+Different", diff["patch"])
        self.assertIn("+More", diff["patch"])
        original.write_bytes(b"Unrelated\n")
        with self.assertRaises(ValueError):
            self.call("show_me_apply", reviewed_digest=diff["digest"], **args)
        self.assertFalse((self.project / "Extra.py").exists())
        original.write_bytes(b"Different\n")
        self.assertTrue(self.call("show_me_apply", reviewed_digest=diff["digest"], **args)["applied"])
        self.assertEqual(original.read_text(), "Different\nMore\n")
        self.assertEqual((self.project / "Extra.py").read_text(), "print('Hello')\n")

    def test_file_revalidated_after_preview(self):
        path = self.project / "report.txt"
        path.write_text("Old")
        ws = WorkspaceReader(str(self.project))
        row = ws.read_file("report.txt")
        self.assertEqual(ws.context_files([row])[0]["content"], "Old")
        path.write_text("Updated")
        with self.assertRaises(ValueError):
            ws.context_files([row])

    def test_private_mcp_conversation(self):
        worker = self.project / "service.py"
        worker.write_text("""import sys,json
for line in sys.stdin:
    msg=json.loads(line)
    if "id" not in msg:continue
    value={"protocolVersion":"2025-06-18"} if msg["method"]=="initialize" else {"tools":[]}
    print(json.dumps(dict(id=msg["id"],jsonrpc="2.0",result=value)),flush=True)
""")
        with MCPClient(
            dict(
                transport="stdio",
                command=sys.executable,
                arguments=["-B", str(worker)],
                endpoint="",
                secret="",
            )
        ) as client:
            self.assertEqual(client.request("tools/list", {}), {"tools": []})

    def test_inputs(self):
        self.assertEqual(page_numbers("1, 3-5, 2", 7), [1, 2, 3, 4, 5])
        for n in ("1-9", "0", "1,2,", "3-1", "4,13", "3-4-5", ""):
            with self.assertRaises(ValueError):
                page_numbers(n, 12)
        rows = [
            dict(window_minutes=300, remaining_percent=98),
            dict(window_minutes=10080, remaining_percent=48),
        ]
        self.assertIn("98%", quota_hint(dict(buckets=[dict(id="codex", windows=rows)]), "codex"))
        self.assertNotIn("98%", quota_hint(dict(windows=rows[1:]), "claude"))
        self.assertNotIn("0%", quota_hint({}, "claude"))
        self.assertEqual(
            normalized(
                "codex", dict(models=[dict(id="one", name="One", reasoning_efforts=[dict(id="persistent")])])
            ),
            [("one", "One", ["persistent"])],
        )
        self.assertEqual(
            normalized("claude", dict(models=[dict(id="claude-v", title="Claude V", efforts=["high"])]))[0][
                -1
            ],
            ["high"],
        )
