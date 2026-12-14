import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from proto_mind.native_bridge import NativeBackend
from proto_mind.native_desk import _relative_artifact
from proto_mind.native_file_changes import indexed_preview, turn_comparisons
from proto_mind.native_review import CONFIRM_REVIEW
from proto_mind.native_workspace import WorkspaceReader
from windows.comparison import fragments
from windows.journal import reference


class ReviewTests(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.top = Path(d.name).resolve()
        self.project = self.top / "Студия"
        self.project.mkdir()
        self.key = str(uuid4())
        self.backend = NativeBackend(self.top / "core", self.top / "state")
        self.addCleanup(self.backend.close)

    def call(self, method, **params):
        payload = dict(conversation_id=self.key, workspace_root=str(self.project))
        return self.backend.dispatch(method, dict(payload, **params), lambda _: None, str(uuid4()))

    def test_project_evidence(self):
        reader = WorkspaceReader(str(self.project))
        path = self.project / "資料" / "Файл.txt"
        self.assertEqual(_relative_artifact(str(path), reader), "資料/Файл.txt")
        with self.assertRaises(ValueError):
            _relative_artifact(str(self.top / "другая" / "Файл.txt"), reader)

    def test_comparisons(self):
        name = str(self.project / "view.py")
        receipt = dict(
            workspace_root=str(self.project),
            items=[dict(kind="fileChange", status="completed", file_changes=[{"path": name}])],
        )
        diff = "diff --git a/view.py b/view.py\n--- a/view.py\n+++ b/view.py\n@@ -1 +1 @@\n-red\n+green\n"
        receipt["file_comparisons"] = turn_comparisons(diff, receipt, lambda x, n: x[:n])
        self.assertEqual(fragments(receipt, name), [("@@ -1 +1 @@\n-red\n+green\n", False)])
        self.assertFalse(fragments(receipt, "other/view.py"))
        item = receipt["items"][0]
        item.update(
            indexed_preview(
                [dict(path="first", diff="+первый"), dict(path="second", diff="+второй")], lambda x, n: x[:n]
            )
        )
        self.assertEqual(fragments(receipt, "second"), [("+второй", False)])
        item["diff_parts"][1]["offset"] += 2
        self.assertFalse(fragments(receipt, "second"))

    def test_review_validate_save_continue_exact_task(self):
        turn = str(uuid4())
        self.call("process", text="Proposal", provider="mock", run_id=turn, criteria=["Use euros"])
        work = self.call("work_session_lookup", run_id=turn)["run"]
        self.assertEqual(work["success_criteria"]["items"][0]["text"], "Use euros")
        identity = reference(work)
        details = self.call("artifact_list", run=identity)
        self.assertEqual(details["run_id"], turn)
        feedback = dict(decision="accepted", checks=["not_checked"], note="")
        self.assertFalse(self.call("review_preview", run=identity, review=feedback)["ready"])
        feedback.update(decision="needs_work", note="Add the amounts in euros")
        check = self.call("review_preview", run=identity, review=feedback)
        self.assertTrue(check["ready"])
        saved = self.call(
            "review_save",
            run=identity,
            review=feedback,
            confirmation=CONFIRM_REVIEW,
            preview_fingerprint=check["preview_fingerprint"],
        )
        self.assertTrue(saved["no_execution"])
        self.assertNotEqual(identity, reference(saved["run"]))
        with self.assertRaises((ValueError, RuntimeError)):
            self.call("work_session_continuation", continuation=identity)
        ref = reference(saved["run"])
        plan = self.call("work_session_continuation", continuation=ref)
        self.assertFalse(plan["automatic_resume"])
        self.call("process", text="Add euros", provider="mock", continuation=ref, run_id=str(uuid4()))
        with self.assertRaises((ValueError, RuntimeError)):
            self.call("work_session_continuation", continuation=ref)
