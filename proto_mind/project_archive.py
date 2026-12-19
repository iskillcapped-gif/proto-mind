"""Read only the conversations permitted by the owner of the open history.

A client passes receipt identifiers, never an export or a path to its database.
Even a valid receipt is not authorization to disclose an unreviewed suggestion.
"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import re
from threading import Lock
from uuid import UUID

from proto_mind.decision_history import decision, is_temporary, source
from proto_mind.learning_candidates import DOUBT, UNSAFE_SOURCE, candidate_key, permitted
from proto_mind.native_private_records import HASH, digest
from proto_mind.native_workspace_key import same_workspace
from proto_mind.semantic_recall import WEAK, concepts, ranked

ROSTER_LIMIT = 4096
SEARCH_LIMIT = 256
SNIPPET_LIMIT = 360
HISTORY = re.compile(
    r"(?i)\b(?:почему|зачем|из-за чего|напомни|вспомни|обсуждали|договаривались|раньше|прежн\w* решени\w*|"
    r"в (?:прошл\w*|друг\w*|стар\w*) (?:чат\w*|диалог\w*)|истори\w* решени\w*|причин\w* решени\w*|"
    r"разов\w* исключени\w*|чому|навіщо|нагадай|згадай|раніше|обговорювали|"
    r"why|recall|remind me|previously|earlier|what did we (?:choose|decide|discuss)|decision history|"
    r"(?:previous|past|other) (?:chats?|conversations?)|one[- ]off exception|reason (?:for|behind))\b")
PAST = re.compile(r"(?i)\b(?:раньше|прежн\w*|стар\w*|истори\w*|замен\w*|исключени\w*|разово|раніше|винят\w*|"
                  r"used to|before|previous\w*|original\w*|old|history|exception|one[- ]off)\b")
# The archive is not a second chance to ingest a prompt, a paste, or an
# assistant's claim. Keep only short, declarative first-party explanations.
EXPLANATION = re.compile(
    r"(?i)\b(?:потому что|поскольку|так как|из-за|ради|чтобы|причина|важно|нужно|ограничени\w*|"
    r"нельзя|попросил\w*|требу\w*|договорили\w*|выбрал\w*|решил\w*|цель|"
    r"тому що|оскільки|через те|щоб|обрали|потрібн\w*|вирішили|"
    r"because|so that|due to|reason|asked for|requires?|requested|goal|needed|agreed|chose|decided)\b")


def profile_key(account):
    return digest(["pm.local.archive.v1", account]) if account else ""


@dataclass(frozen=True)
class MemoryArchive:
    enabled: bool
    runs: dict
    searchable: frozenset

    @classmethod
    def parse(cls, raw):
        if raw is None:
            return None   # v1 clients have no authority to search unsaved text
        if (not isinstance(raw, dict) or set(raw) != {"enabled", "runs"} or type(raw["enabled"]) is not bool
                or not isinstance(raw["runs"], list) or len(raw["runs"]) > ROSTER_LIMIT):
            raise ValueError("Invalid conversation evidence list.")
        refs, searchable = {}, set()
        for fields in raw["runs"]:
            # IDs in other folders can justify an already saved worktree
            # memory. Their unsaved text must never be opened by search.
            if (not isinstance(fields, list) or len(fields) not in (3, 4)
                    or len(fields) == 4 and fields[3] is not False or not all(isinstance(v, str) for v in fields[:3])
                    or not HASH.fullmatch(fields[2])):
                raise ValueError("Invalid memory source.")
            chat, run, receipt = fields[:3]
            if str(UUID(chat)) != chat or str(UUID(run)) != run or run in refs:
                raise ValueError("Ambiguous conversation evidence.")
            refs[run] = (chat, receipt)
            if len(fields) == 3:
                searchable.add(run)
        return cls(raw["enabled"], refs, frozenset(searchable))

    def permits(self, row):
        if row["origin"] == "manual":
            return True
        ref = self.runs.get(row["run_id"])
        return bool(ref and ref[0] == row["conversation_id"] and
                    (not row.get("receipt_hash") or ref[1] == row["receipt_hash"]))

    def accepts(self, run):
        return self.runs.get(run["id"]) == (run["conversation_id"], (run.get("turn_receipt") or {}).get("receipt_hash"))


def excerpt(text):
    if (not permitted(text) or UNSAFE_SOURCE.search(text) or DOUBT.search(text)
            or re.search(r'["“«»”\x60]|(?:^|\s)[/#@]', text)):
        return ""
    for phrase in re.split(r"(?<=[.!?])\s+|\n", text):
        phrase = phrase.strip()
        if 12 <= len(phrase) <= SNIPPET_LIMIT and "?" not in phrase and EXPLANATION.search(phrase):
            return phrase
    return ""


def indexable(record):
    policy = record.get("learning_policy") or {}
    return bool(policy.get("archive") and policy.get("capture") and policy.get("mode") == "automatic"
                and policy.get("source") == "direct" and record.get("workspace")
                and record.get("status") == "completed" and record.get("agent_status", "completed") == "completed"
                and record.get("acceptance") != "operator_needs_work"
                and hashlib.sha256(record["input_preview"].encode()).hexdigest() == record["input_sha256"])


class ArchiveIndex:
    """Warm a bounded local index off the completion path, one changed turn at a time.

    Cache offsets only. A hit is never permission to read a record. Even on
    a hot hit the caller must verify the *current* receipt and scope, then
    supply the unaltered text. Nothing private is copied into a second store.
    """

    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pm-history")
        self._lock = Lock()
        self._spans = OrderedDict()

    @staticmethod
    def _key(record):
        return record["id"], record["input_sha256"]

    def _span(self, key, text):
        with self._lock:
            if key not in self._spans:
                phrase = excerpt(text)
                index = text.find(phrase)
                self._spans[key] = (index, index + len(phrase))
                if len(self._spans) > SEARCH_LIMIT:
                    self._spans.popitem(last=False)
            return self._spans[key]

    def schedule(self, record):
        if indexable(record):
            return self._pool.submit(self._span, self._key(record), record["input_preview"])
        return None

    def read(self, record):
        text = record["input_preview"]
        start, end = self._span(self._key(record), text)
        return text[start:end]

    def close(self):
        self._pool.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            self._spans.clear()


def rank_history(records, query, *, decisions=None):
    # Vector resemblance by itself must not introduce a quote from another chat.
    terms = concepts(query) - WEAK - {
        "история", "раньше", "причина", "решение", "нужно", "важно", "почему", "напомни", "проект",
        "history", "reason", "previous", "decision", "project", "because", "recall", "asked", "chose",
        "рішення", "раніше", "чому", "нагадай", "потрібно"}
    # An explanation of the replacement isn't an explanation of the old
    # choice. Require the named option in a quote when the query specifies it.
    choices = set()
    for row in records if decisions is None else decisions:
        if row["body"]["kind"] == "decision" and row["state"] in {"active", "superseded"}:
            edit = decision(row["body"]["content"])
            if edit:
                choices.update(terms & (concepts(edit.value) | concepts(edit.replaces)))
    required = choices or terms
    return ranked([r for r in records if r["origin"] != "archive"
                   or required & concepts(r["body"]["content"])], query)


def past_rows(book, sessions):
    """Current roster + immutable journal + original learning consent, no full history scan."""
    window = book.archive
    if not window or not window.enabled or not book.workspace or sessions is None:
        return []
    existing = {r["run_id"] for r in book.rows.values()}
    known = set(book.seen)
    results = []
    # Native clients send newest receipts first. Never let a forgotten or
    # hidden memory come back as an independently discovered 'new' snippet.
    refs = [(key, *pair) for key, pair in window.runs.items()
            if key in window.searchable and key not in existing][:SEARCH_LIMIT]
    if not refs:
        return []
    for record in sessions.memory_sources(refs):
        policy = record.get("learning_policy") or {}
        if (not same_workspace(record.get("workspace"), book.workspace)
                or policy.get("profile", "") != book.profile or not indexable(record)):
            continue
        snippet = sessions.archive_index.read(record)
        if not snippet:
            continue
        key = candidate_key({"content": snippet})
        if key in known:
            continue
        known.add(key)
        identifier = digest(["project.history.v1", book.key, record["id"], key])
        row = {"id": identifier, "record_hash": record["turn_receipt"]["receipt_hash"],
               "run_id": record["id"], "provider": record["provider"], "conversation_id": record["conversation_id"],
               "input_sha256": record["input_sha256"], "saved_at": record["created_at"], "state": "history",
               "origin": "archive", "temporal": "exception" if is_temporary(snippet) else "historical", "quality": -.15,
               "body": {"kind": "project_fact", "content": snippet, "supersedes_id": "", "fields": {},
                        "verification": "captured_statement", "basis": "Direct user excerpt · run " + record["id"]}}
        results.append(row)
    return results


def history_item(row):
    return {"id": row["id"], "origin": row["origin"], "state": "history", "temporal": row["temporal"],
            "saved_at": row["saved_at"], "sources": [source(row, "previous" if row["temporal"] == "previous" else "source")],
            **{k: row["body"].get(k, {}) for k in ("content", "fields", "verification", "kind", "basis")}}
