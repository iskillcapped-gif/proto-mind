"""Append-only learning journal, scoped to a verified project (or unfiled chats).

This is deliberately separate from the operator-only note ledger, legacy skill
contracts and core memory. A learned procedure is data, never executable code.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from proto_mind.decision_history import CURRENCIES, decision, named_candidates, source, temporal, version_match
from proto_mind.learning_candidates import (
    EVIDENCE, FIELDS, FORMS, MODES, PROVIDERS, VERIFICATION, candidate_key, permitted,
)
from proto_mind.native_desk import injection_state
from proto_mind.native_private_records import HASH, PrivateRecordStore, digest, snapshot_hash
from proto_mind.native_project_memory import NativeProjectMemory
from proto_mind.native_work_sessions import workspace_identity
from proto_mind.native_workspace_key import same_workspace, workspace_key
from proto_mind.native_worktrees import project_workspace
from proto_mind.project_archive import history_item, past_rows, rank_history
from proto_mind.project_connections import connections, facet, supports
from proto_mind.semantic_recall import ranked

SCHEMA = "proto_mind.project_learning.v1"
ACTIONS = {"helpful", "unhelpful", "archive", "restore", "stale", "reset"}
SIGNALS = {"selected", "reused"}
OBSERVED_FEEDBACK = {"helpful", "unhelpful", "stale"}
LIMIT = 1000
PAGE_SIZE = 48
# A snoozed item cannot silently reappear if a subsequent turn says the same thing.
MAX_RECALL_COUNT = LIMIT + 200


def check_item(item):
    if (not isinstance(item, dict) or set(item) - {"supersedes_id", "related_ids"} != {"kind", "content", "fields", "evidence"}
            or ("supersedes_id" in item and (item["kind"] not in {"decision", "procedure"}
                                             or not HASH.fullmatch(item["supersedes_id"])))
            or item["kind"] not in FORMS or item["evidence"] not in EVIDENCE
            or not permitted(item["content"]) or len(item["content"]) > 2200
            or not isinstance(item["fields"], dict) or set(item["fields"]) - set(FIELDS)):
        raise ValueError("Learning entry did not verify.")
    if "related_ids" in item:
        ids = item["related_ids"]
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 2 or not facet(item)
                or not all(isinstance(key, str) and HASH.fullmatch(key) for key in ids) or len(set(ids)) != len(ids)
                or item.get("supersedes_id") in ids):
            raise ValueError("Invalid project connection.")
    fields = item["fields"]
    if item["evidence"] == "statement":
        if fields or item["kind"] == "procedure" or len(item["content"]) > 600:
            raise ValueError("Malformed operator statement.")
    elif (not {"symptom", "solution"} <= fields.keys() or any(not permitted(v) or len(v) > 320 for v in fields.values())
          or item["kind"] not in {"lesson", "procedure"}
          or item["content"] != "\n".join(f"{key}: {fields[key]}" for key in FIELDS if key in fields)
          or item["kind"] == "procedure" and (item["evidence"] not in {"checked", "applied_checked", "accepted"}
                                             or not {"cause", "check"} <= fields.keys())):
        raise ValueError("The procedure has no supporting evidence.")


def check_event(body):
    if (not isinstance(body, dict) or body.get("schema") != SCHEMA or body.get("executable") is not False
            or set(body) != {"schema", "scope", "origin", "run", "entries", "signals", "executable"}
            or not HASH.fullmatch(body["scope"]) or body["origin"] not in MODES | {"feedback"}
            or not isinstance(body["entries"], list) or not isinstance(body["signals"], list)
            or not 1 <= len(body["entries"]) + len(body["signals"]) <= 8):
        raise ValueError("Unknown project learning record.")
    run = body["run"]
    if body["origin"] == "feedback":
        if run is not None or body["entries"] or len(body["signals"]) != 1:
            raise ValueError("Invalid feedback.")
    else:
        if (not isinstance(run, dict) or set(run) - {"receipt_hash"} != {"id", "conversation_id", "input_sha256", "provider", "fingerprint", "patch"}
                or "receipt_hash" in run and not HASH.fullmatch(run["receipt_hash"])
                or run["provider"] not in PROVIDERS or not all(HASH.fullmatch(run[k]) for k in ("input_sha256", "fingerprint"))
                or run["patch"] != "" and not HASH.fullmatch(run["patch"])):
            raise ValueError("Source of project experience is invalid.")
        UUID(run["id"])
        UUID(run["conversation_id"])
        if body["origin"] == "review" and body["signals"]:
            raise ValueError("Manual save cannot record automatic feedback.")
    for item in body["entries"]:
        check_item(item)
        if item["evidence"].startswith("applied") != bool(run["patch"]):
            raise ValueError("Inconsistent repair evidence.")
    for signal in body["signals"]:
        if (not isinstance(signal, dict) or set(signal) != {"id", "action", "record_hash", "previous"}
                or signal["action"] not in (ACTIONS if run is None else SIGNALS | OBSERVED_FEEDBACK)
                or not all(HASH.fullmatch(signal[key]) for key in ("id", "record_hash"))
                or signal["previous"] and not HASH.fullmatch(signal["previous"])):
            raise ValueError("Invalid feedback reference.")


def _quality(item, now):
    stamp = datetime.fromisoformat(item["saved_at"])
    age = max(0, (now - stamp).days)
    # Time alone never discards a decision. Votes rank close matches; negative
    # consensus removes an item from automatic selection until reset.
    votes = item["helpful"] - item["unhelpful"]
    age_penalty = .3 if age > 180 and not item["helpful"] else 0.
    return min(.6, max(-.8, votes * .4 + min(2, item["reused"]) * .12)) - age_penalty


def _memory(row, entry):
    run = row["body"]["run"]
    identifier = digest([row["id"], candidate_key(entry)])
    return {"id": identifier, "record_hash": row["record_hash"], "saved_at": row["saved_at"],
            "body": {"supersedes_id": "", **entry, "verification": VERIFICATION[entry["evidence"]],
                     "basis": f"PM · {run['provider']} · {row['body']['origin']} · {entry['evidence']} · run {run['id']}"
                              + (f" · patch {run['patch']}" if run["patch"] else "")},
            "origin": row["body"]["origin"], "provider": run["provider"], "run_id": run["id"],
            "conversation_id": run["conversation_id"], "input_sha256": run["input_sha256"],
            "receipt_hash": run.get("receipt_hash", ""),
            "search_text": (" ".join(entry["fields"].get(k, "") for k in ("symptom", "cause", "solution"))
                            if entry["fields"] else entry["content"])}


def _signal(item, action):
    return {"id": item["id"], "record_hash": item["record_hash"], "action": action, "previous": item["head"]}


def _apply(item, events):
    item.update(head="", helpful=0, unhelpful=0, used=0, reused=0, state="active")
    chain = {}
    for event, signal in events:
        if signal["previous"] in chain or signal["record_hash"] != item["record_hash"]:
            raise ValueError("Ambiguous experience history.")
        chain[signal["previous"]] = event["id"], signal["action"]
    while item["head"] in chain:
        item["head"], action = chain.pop(item["head"])
        if action == "archive":
            item["state"] = "archived"
        elif action == "stale":
            item["state"] = "stale"
        elif action in {"restore", "reset"}:
            item.update(state="active", helpful=0, unhelpful=0, reused=0)
        elif action in SIGNALS:
            item["used"] += 1
            item["reused"] += int(action == "reused")
        else:
            item[action] += 1
            if item["unhelpful"] - item["helpful"] >= 2:
                item["state"] = "muted"
    if chain:
        raise ValueError("Disconnected experience history.")


class ProjectLearning:
    def __init__(self, root, state, conversation, workspace, *, profile="", archive=None):
        self.root, self.workspace = root, workspace
        self.profile, self.archive = profile, archive
        self.scope = project_workspace(workspace) if workspace else None
        self.key = digest({"root": str(root), "scope": workspace_key(self.scope)})
        if profile:
            self.key = digest([self.key, profile])
        self.store = PrivateRecordStore(state / "project_learning" / self.key, "recollections")
        self.notes = NativeProjectMemory(root, state, conversation, workspace) if workspace else None

    def validate_scope(self):
        if injection_state(self.root)["enabled"] is not False:
            raise ValueError("Check Context Injection before using project learning.")
        if self.notes:
            self.notes._check_workspace()
            if not same_workspace(project_workspace(self.workspace), self.scope):
                raise ValueError("The project's main checkout changed.")
            if not same_workspace(workspace_identity(Path(self.scope["path"])), self.scope):
                raise ValueError("The original project folder changed.")

    def read(self):
        self.validate_scope()
        _, records, excluded, problems = self.notes._read() if self.notes else ([], [], {}, [])
        events, issues = self.store.scan(check_event)
        if issues or problems:
            raise ValueError("Some private memory records need inspection.")
        self.event_count = len(events)
        self.snapshot = snapshot_hash(events)
        self.fingerprint = digest([self.key, snapshot_hash(records), sorted(excluded.items()), self.snapshot])
        self.rows = {row["id"]: {**row, "origin": "manual", "provider": "", "run_id": ""}
                     for row in records}
        self.seen = {candidate_key(row["body"]) for row in records}
        self.seen_runs = set()
        signals = {}
        for event in events:
            body = event["body"]
            if body["scope"] != self.key:
                raise ValueError("Another project was found in this memory folder.")
            if body["run"]:
                self.seen_runs.add(body["run"]["id"])
            for entry in body["entries"]:
                row = _memory(event, entry)
                if (not self.workspace and entry["kind"] != "preference") or row["id"] in self.rows:
                    raise ValueError("Invalid unfiled or duplicate project memory.")
                self.seen.add(candidate_key(entry))
                self.rows[row["id"]] = row
            for signal in body["signals"]:
                signals.setdefault(signal["id"], []).append((event, signal))
        if len(self.rows) > MAX_RECALL_COUNT or signals.keys() - self.rows.keys():
            raise ValueError("Incomplete project evidence.")
        now = datetime.now(timezone.utc)
        for row in self.rows.values():
            _apply(row, signals.get(row["id"], ()))
            row["quality"] = _quality(row, now)
            row["temporal"] = temporal(row["body"])
            if row["id"] in excluded:
                row["state"] = "superseded" if excluded[row["id"]] == "superseded" else "removed"
        ordered = sorted(self.rows.values(), key=lambda r: (r["saved_at"], r["id"]))
        for row in ordered:
            prior = row["body"].get("supersedes_id")
            if prior and row["origin"] != "manual":
                old = self.rows.get(prior)
                if (not old or old["state"] == "superseded" or
                        not (row["origin"] == "automatic" and self._may_promote(old, row["body"])
                             or old["origin"] != "manual" and version_match(old["body"], row["body"])
                             and old["saved_at"] <= row["saved_at"] and old["run_id"] != row["run_id"])):
                    raise ValueError("Invalid link to a previous lesson.")
                old["state"] = "superseded"
        self._legacy_decisions(ordered)
        if self.archive is not None:
            for row in self.rows.values():
                if not self.archive.permits(row):
                    row["state"] = "unavailable"
            self.fingerprint = digest([self.fingerprint, sorted(r["id"] for r in self.rows.values()
                                                                if r["state"] == "unavailable")])
        self._mark_choices()
        for row in self.active():
            if row["temporal"] == "current" and row["unhelpful"] <= row["helpful"] and row["run_id"]:
                row["connections"] = connections(self, row["body"], row["conversation_id"])
        # Mere delivery of a note in a parallel chat must not invalidate a
        # pending prompt. Changes to content, rank or eligibility still do.
        self.selection_hash = digest([self.key, sorted(
            (row["id"], row["record_hash"], row["state"], row["quality"], row["temporal"])
            for row in self.rows.values())])
        self.validate_scope()
        return self

    @staticmethod
    def _legacy_decisions(ordered):
        """Project literal edits from pre-receipt journals without migrating them.

        Process only previously visible candidates in date order. A reviewed,
        manual or concurrent alternative blocks the match. Resolve before the
        visibility filter so hiding the correction cannot restore an obsolete rule.
        """
        indexed = {}
        for row in ordered:
            body = row["body"]
            if body["kind"] != "decision":
                continue
            edit = decision(body["content"])
            if not edit:
                continue
            if (edit.replaces and row["origin"] == "automatic" and not row["receipt_hash"]
                    and not body.get("supersedes_id")):
                old = indexed.get((edit.subject, edit.replaces), [])
                if not edit.subject and any(k[1] == edit.replaces and k[0] and v for k, v in indexed.items()):
                    old = []
                if (len(old) == 1 and old[0]["origin"] == "automatic" and old[0]["saved_at"] < row["saved_at"]
                        and not old[0]["receipt_hash"] and version_match(old[0]["body"], body)):
                    previous = old.pop()
                    previous["state"] = "superseded"
                    body["supersedes_id"] = previous["id"]
            if row["state"] == "active":
                indexed.setdefault((edit.subject, edit.value), []).append(row)

    @staticmethod
    def _may_promote(old, item):
        # Match all six fields literally. Similarity alone must never be
        # sufficient to replace a decision or carry a check to another fix.
        return (old["origin"] == "automatic" and old["state"] == "active" and not old["unhelpful"]
                and old["body"]["kind"] == "lesson" and item["kind"] == "procedure"
                and old["body"]["fields"] == item["fields"] and old["body"]["content"] == item["content"])

    def _mark_choices(self):
        currencies = {}
        for row in self.rows.values():
            if row["state"] == "superseded":
                row["temporal"] = "previous"
            if row["state"] != "active" or row["body"]["kind"] != "decision":
                continue
            change = decision(row["body"]["content"])
            if not change:
                continue
            if change.subject and change.value in CURRENCIES:
                currencies.setdefault(change.subject, []).append((change.value, row))
            if not change.replaces or row["body"].get("supersedes_id"):
                continue
            # A contradictory source is visible, never silently discarded.
            for other in named_candidates(self.rows.values(), row["body"]):
                row["temporal"] = "ambiguous"
                if version_match(other["body"], row["body"]):
                    other["temporal"] = "ambiguous"
        for group in currencies.values():
            if len({value for value, _ in group}) > 1:
                for _, row in group:
                    row["temporal"] = "ambiguous"

    def sources(self, row):
        chain, seen = [], set()
        while row and row["id"] not in seen and len(chain) < 8:
            seen.add(row["id"])
            if row["state"] in {"active", "superseded"}:
                chain.append(source(row, "previous" if chain else "source"))
            row = self.rows.get(row["body"].get("supersedes_id"))
        return chain

    def predecessor(self, item, origin="automatic", *, before=None):
        if item["kind"] == "decision":
            hits = named_candidates(self.rows.values(), item)
            if (len(hits) == 1 and version_match(hits[0]["body"], item)
                    and (not before or datetime.fromisoformat(hits[0]["saved_at"]) < datetime.fromisoformat(before))
                    and hits[0]["origin"] in ({"automatic", "review"} if origin == "review" else {"automatic"})):
                return hits[0]["id"]
            return None
        if item["kind"] != "procedure":
            return None
        hits = [row["id"] for row in self.rows.values() if self._may_promote(row, item)]
        return hits[0] if len(hits) == 1 else None

    def active(self, skills=True):
        return [r for r in self.rows.values() if r["state"] == "active"
                and (skills or r["body"]["kind"] != "procedure")]

    def listing(self, query="", *, view="all", offset=0, snapshot=None, sessions=None):
        if (not isinstance(query, str) or len(query) > 500 or type(offset) is not int
                or not 0 <= offset <= MAX_RECALL_COUNT or view not in ("all", "active", "hidden", "history")):
            raise ValueError("Invalid library search.")
        if view == "history":
            rows = [r for r in self.rows.values() if r["state"] in {"active", "superseded"}]
            if query.strip():
                rows.extend(past_rows(self, sessions)[:MAX_RECALL_COUNT - len(rows)])
                rows = rank_history(rows, query)
            else:
                rows = sorted((r for r in rows if r["temporal"] in {"previous", "exception"}),
                              key=lambda r: r["saved_at"], reverse=True)
            marker = digest([self.fingerprint, query, [r["id"] for r in rows]])
            if offset and marker != snapshot:
                raise ValueError("Refresh the conversation history before paging.")
            items = [history_item(row) for row in rows[offset:offset + PAGE_SIZE]]
            return {"schema": SCHEMA, "snapshot": marker, "items": items, "offset": offset,
                    "more": offset + len(items) < len(rows), "matching": len(rows), "scope": self.key,
                    "count": len(rows), "active": len(self.active())}
        if offset and snapshot != self.fingerprint:
            raise ValueError("Memory changed while paging. Refresh the list.")
        records = [r for r in self.rows.values() if r["state"] not in {"superseded", "removed", "unavailable"}]
        filtered = [r for r in records if view == "all" or (r["state"] == "active") == (view == "active")]
        rows = ranked(filtered, query) if query.strip() else sorted(filtered, key=lambda x: (x["saved_at"], x["id"]), reverse=True)
        items = []
        for r in rows[offset:offset + PAGE_SIZE]:
            items.append({**NativeProjectMemory._item(r, {}), "fields": r["body"].get("fields", {}),
                          "temporal": r["temporal"], "sources": self.sources(r),
                          "connections": r.get("connections", []), "facet": facet(r["body"]),
                          **{k: r[k] for k in ("origin", "provider", "run_id", "state", "head", "helpful", "unhelpful", "used", "reused")}})
        return {"schema": SCHEMA, "snapshot": self.fingerprint, "items": items,
                "offset": offset, "more": offset + len(items) < len(rows), "matching": len(rows),
                "scope": self.key, "count": len(records), "active": len(self.active())}

    def save(self, origin, run=None, *, entries=(), signals=(), patch=""):
        self.validate_scope()
        if sum(r["origin"] != "manual" for r in self.rows.values()) + len(entries) > LIMIT:
            raise ValueError("Learning storage is full. Existing memories are unchanged.")
        source = None
        if run:
            if (run["id"] in self.seen_runs or not same_workspace(run["workspace"], self.workspace)
                    or run.get("learning_policy", {}).get("profile", "") != self.profile):
                raise ValueError("Duplicate or out-of-scope capture.")
            prior_ids = set()
            for entry in entries:
                if "related_ids" in entry and entry["related_ids"] != supports(self, entry, run["conversation_id"]):
                    raise ValueError("The evidence for this connection changed.")
                if ("supersedes_id" in entry and (entry["supersedes_id"] in prior_ids
                        or origin != "automatic" and entry["kind"] != "decision"
                        or self.predecessor(entry, origin, before=run.get("created_at")) != entry["supersedes_id"])):
                    raise ValueError("The original lesson changed.")
                if "supersedes_id" in entry:
                    prior_ids.add(entry["supersedes_id"])
            source = {k: run[k] for k in ("id", "conversation_id", "input_sha256", "provider", "fingerprint")}
            source["patch"] = patch
            if run.get("turn_receipt"):
                source["receipt_hash"] = run["turn_receipt"]["receipt_hash"]
        body = dict(schema=SCHEMA, scope=self.key, origin=origin, run=source,
                    entries=list(entries), signals=list(signals), executable=False)
        row, _ = self.store.save(body, check_event, expected_snapshot=self.snapshot, require_fresh_snapshot=True)
        return [_memory(row, entry)["id"] for entry in entries]

    def feedback(self, params):
        item = self.rows.get(params.get("id"))
        action = params.get("action")
        if (not item or item["record_hash"] != params.get("record_hash") or self.fingerprint != params.get("snapshot")
                or action not in ACTIONS or item["state"] in {"superseded", "removed", "unavailable"}
                or (action == "restore") != (item["state"] != "active")):
            raise ValueError("Refresh this project's memory before rating or restoring an item.")
        self.save("feedback", signals=[_signal(item, action)])
        return {"schema": SCHEMA, "id": item["id"], "action": action, "saved": True}
