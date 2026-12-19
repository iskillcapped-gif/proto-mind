"""Bounded read-only recall from manual notes and scoped project experience."""
from proto_mind.platform_files import absolute_local
from copy import deepcopy
import hashlib
from uuid import UUID

from proto_mind.decision_history import annotate
from proto_mind.project_archive import HISTORY, PAST, past_rows, rank_history
from proto_mind.project_connections import connect_ranked
from proto_mind.native_private_records import digest
from proto_mind.native_desk import injection_state
from proto_mind.native_private_records import HASH, snapshot_hash
from proto_mind.native_project_memory import NativeProjectMemory
from proto_mind.native_workspace_key import same_workspace
from proto_mind.project_recall_terms import content_terms as tokens
from proto_mind.project_recall_search import ALGORITHM, HYBRID, rank_notes
from proto_mind.semantic_recall import for_turn as hybrid_rank
from proto_mind.project_learning import MAX_RECALL_COUNT, ProjectLearning
from proto_mind.recall_vectors import table
from proto_mind.learning_candidates import PROVIDERS


SCHEMA = "proto_mind.native_project_recall.v1"
SUPPORTED_ALGORITHMS = {"local_content_token_overlap_v1", "local_content_terms_v2", ALGORITHM, HYBRID}
MAX_NOTES = 3
MAX_CHARACTERS = 6000
FIELDS = {"schema", "conversation_id", "workspace", "goal_sha256", "access_mode", "state", "algorithm",
          "source_snapshot_hash", "total_count", "active_count", "matching_count", "selected_ids", "characters",
          "omitted_count", "reason", "read_only", "model_call_performed", "permission_granted", "automatic_learning"}
HISTORY_BOUNDARY = ("Project notes from earlier provider history are historical, not current project memory. "
                    "Only project notes attached to THIS turn are a current selection. If none are attached, do not invent a recall, "
                    "claim a historical note was checked, or treat it as current authority.\n")


def validate_project_recall(value, *, notes=None, record=None):
    if (not isinstance(value, dict) or set(value) != FIELDS or value["schema"] != SCHEMA
            or not isinstance(value["algorithm"], str) or value["algorithm"] not in SUPPORTED_ALGORITHMS
            or not isinstance(value["state"], str) or value["state"] not in {"selected", "no_match", "empty", "unavailable"}
            or not isinstance(value["conversation_id"], str) or str(UUID(value["conversation_id"])) != value["conversation_id"]
            or not isinstance(value["access_mode"], str) or value["access_mode"] not in {"chat", "full_access", "project"}
            or not isinstance(value["goal_sha256"], str) or not HASH.fullmatch(value["goal_sha256"])
            or any(type(value[key]) is not int or not 0 <= value[key] <= (MAX_RECALL_COUNT if value["algorithm"] == HYBRID else 200)
                   for key in ("total_count", "active_count", "matching_count", "omitted_count"))
            or type(value["characters"]) is not int or not 0 <= value["characters"] <= MAX_CHARACTERS
            or not isinstance(value["selected_ids"], list) or len(value["selected_ids"]) > MAX_NOTES
            or any(not isinstance(item, str) or not HASH.fullmatch(item) for item in value["selected_ids"])
            or len(set(value["selected_ids"])) != len(value["selected_ids"])
            or not isinstance(value["reason"], str) or not 1 <= len(value["reason"]) <= 400
            or any(ord(char) < 32 for char in value["reason"])
            or value["read_only"] is not True
            or any(value[key] is not False for key in ("model_call_performed", "permission_granted", "automatic_learning"))):
        raise ValueError("Automatic project recall metadata does not verify.")
    workspace = value["workspace"]
    if workspace is not None and (not isinstance(workspace, dict) or set(workspace) != {"path", "device", "inode"}
            or not isinstance(workspace["path"], str) or not absolute_local(workspace["path"]) or len(workspace["path"]) > 4096
            or any(type(workspace[key]) is not int or workspace[key] < 0 for key in ("device", "inode"))):
        raise ValueError("Automatic recall requires an exact workspace identity.")
    count = len(value["selected_ids"])
    if (not count <= value["matching_count"] <= value["active_count"] <= value["total_count"]
            or value["omitted_count"] != value["matching_count"] - count
            or bool(count) != (value["state"] == "selected") or bool(value["characters"]) != bool(count)
            or value["state"] == "empty" and value["active_count"] != 0
            or value["state"] == "no_match" and (not value["active_count"] or value["matching_count"])
            or value["state"] == "unavailable" and (value["source_snapshot_hash"] is not None or value["total_count"])
            or value["state"] != "unavailable" and (workspace is None and value["algorithm"] != HYBRID or not isinstance(value["source_snapshot_hash"], str)
                                                        or not HASH.fullmatch(value["source_snapshot_hash"]))):
        raise ValueError("Inconsistent automatic recall state/counts.")
    if notes is not None and ([row["id"] for row in notes] != value["selected_ids"]
            or any(not same_workspace(row["workspace"], workspace) for row in notes)
            or sum(row["characters"] for row in notes) > value["characters"]):
        raise ValueError("Recalled note provenance differs from the selection.")
    if record is not None and (value["conversation_id"] != record.get("conversation_id")
            or workspace != record.get("workspace") or value["access_mode"] != record.get("access_mode")
            or value["goal_sha256"] != record.get("input_sha256") or record.get("provider") not in (PROVIDERS if value["algorithm"] == HYBRID else {"codex", "claude"})):
        raise ValueError("Recall belongs to another task, project or provider.")


class ProjectRecall:
    def __init__(self, root, state_dir, *, conversation, workspace, text, mode, algorithm=ALGORITHM, skills=True,
                 profile="", archive=None, sessions=None, policy=None):
        if not isinstance(algorithm, str) or algorithm not in {"local_content_terms_v2", ALGORITHM, HYBRID}:
            raise ValueError("Unsupported project recall algorithm.")
        self.root, self.workspace = root, deepcopy(workspace)
        self.memory = NativeProjectMemory(root, state_dir, conversation, workspace) if workspace is not None else None
        self.learning = ProjectLearning(root, state_dir, conversation, workspace, profile=profile,
                                        archive=archive) if algorithm == HYBRID else None
        self.include_history = bool(workspace and HISTORY.search(text) and policy and policy.get("capture")
                                    and policy["source"] == "direct")
        self.sessions = sessions if self.include_history and policy.get("archive") else None
        self.notes = []
        self.report = {"schema": SCHEMA, "conversation_id": str(UUID(conversation)), "workspace": deepcopy(workspace),
                       "goal_sha256": hashlib.sha256(text.encode()).hexdigest(), "access_mode": mode,
                       "state": "unavailable", "algorithm": algorithm, "source_snapshot_hash": None,
                       "total_count": 0, "active_count": 0, "matching_count": 0, "selected_ids": [], "characters": 0,
                       "omitted_count": 0, "reason": "Select a project folder to recall its explicitly saved notes.",
                       "read_only": True, "model_call_performed": False, "permission_granted": False, "automatic_learning": False}
        if self.memory is None and not self.learning:
            return
        if injection_state(root)["enabled"] is not False:
            self.report["reason"] = "Project recall is unavailable while disabled Context Injection cannot be verified. Settings were not changed."
            return
        if self.learning:
            try:
                self.learning.read()
            except (OSError, ValueError):
                self.report["reason"] = "The local memory or project identity needs review. No notes were attached."
                return
            records = list(self.learning.rows.values())
            active = [row for row in self.learning.active(skills) if row["temporal"] != "exception"]
            ranked = hybrid_rank(active, text)
            snapshot, snippets = self._archive_snapshot()
            if self.include_history:
                prior = [row for row in records if (row["state"] == "superseded"
                         or row["state"] == "active" and row["temporal"] == "exception")
                         and (skills or row["body"]["kind"] != "procedure")] if PAST.search(text) else []
                records.extend(snippets)
                active.extend(prior + snippets)
                evidence = rank_history(prior + snippets, text, decisions=records)[:2]
                # A specific historical question reserves space for past evidence.
                ranked = ranked[:1] + evidence + ranked[1:]
            ranked = connect_ranked(text, ranked, active)
            ranked = [annotate(row, historical=row["state"] != "active") for row in ranked]
            self._finish(records, active, ranked, {}, snapshot)
            return
        all_records, records, replaced, issues = self.memory._read()
        if issues:
            self.report["reason"] = "Project-note storage or replacement history needs inspection. Ordinary turn without recalled notes; no repair."
            return
        self.memory._check_workspace()
        active = [row for row in records if row["id"] not in replaced]
        if algorithm == ALGORITHM:
            ranked = rank_notes(active, text)
        else:
            # Legacy clients cannot read v3 receipts while their app is still open.
            query = tokens(text)
            matches = [(len(query & tokens(row["body"]["content"])), row["saved_at"], row["id"], row)
                       for row in active]
            ranked = [row for overlap, _, _, row in sorted(matches, reverse=True) if overlap]
        self._finish(records, active, ranked, replaced, snapshot_hash(all_records))

    def _archive_snapshot(self):
        book = self.learning
        if self.sessions is None:
            return book.selection_hash, []
        rows = past_rows(book, self.sessions)[:MAX_RECALL_COUNT - len(book.rows)]
        return digest([book.selection_hash, [(r["id"], r["record_hash"]) for r in rows]]), rows

    def _finish(self, records, active, ranked, replaced, snapshot):
        workspace, algorithm = self.workspace, self.report["algorithm"]
        characters = 0
        for row in ranked:
            size = len(row["body"]["content"]) + len(row["body"]["basis"])
            if len(self.notes) < MAX_NOTES and characters + size <= MAX_CHARACTERS:
                note = NativeProjectMemory._item(row, replaced)
                if self.learning and note.get("supersedes_id"):
                    old = self.learning.rows.get(note["supersedes_id"])
                    if not old or old["state"] != "superseded":
                        note["supersedes_id"] = ""
                self.notes.append({**note, "workspace": deepcopy(workspace)})
                characters += size
        state = "selected" if self.notes else "no_match" if active else "empty"
        self.report.update(state=state, source_snapshot_hash=snapshot, total_count=len(records), active_count=len(active),
                           matching_count=len(ranked), selected_ids=[row["id"] for row in self.notes], characters=characters,
                           omitted_count=len(ranked) - len(self.notes), reason={
                               "selected": ("Current notes matched content terms and explicit file, service or environment qualifiers. Redundant single-word matches were omitted; local lexical selection, not factual verification."
                                            if algorithm == ALGORITHM else "Current notes matched normalized content words, including supported RU/UK/EN term aliases. Local lexical selection, not independent factual verification."),
                               "no_match": "No informative content-term match, including supported word forms and aliases. No note was added.",
                               "empty": "No active notes for this exact project. No store was initialized or old memory migrated.",
                           }[state])
        if self.learning:
            self.report["reason"] = ("Local vectors and content terms" if table() else "Local content terms only (vector table unavailable)") + (
                f" · {len(self.notes)} active matches selected. Check applicability against current evidence.")
        self.revalidate()
        validate_project_recall(self.report)

    def revalidate(self):
        if self.report["state"] == "unavailable":
            return
        if self.learning:
            self.learning.read()
            if self._archive_snapshot()[0] != self.report["source_snapshot_hash"]:
                raise ValueError("Project experience changed before sending. Reopen the preview.")
            return
        all_records, _, _, issues = self.memory._read()
        if (issues or snapshot_hash(all_records) != self.report["source_snapshot_hash"]
                or injection_state(self.root)["enabled"] is not False):
            raise ValueError("Project notes or settings changed during recall. Main task not started; no replacement or automatic retry.")
        self.memory._check_workspace()
        if self.notes and self.memory.selected([{key: row[key] for key in ("id", "record_hash")} for row in self.notes]) != self.notes:
            raise ValueError("Selected project notes changed before execution. No automatic retry.")
