"""Completed-turn learning and local review routes. No provider or command calls."""
from __future__ import annotations

from time import sleep
from uuid import UUID

from proto_mind.decision_history import source, temporal
from proto_mind.project_archive import MemoryArchive, past_rows
from proto_mind.project_connections import connections, supports
from proto_mind.learning_candidates import candidates, candidate_key, feedback_from_words
from proto_mind.native_private_records import HASH, PrivateRecordStore, PrivateRecordConflict, digest
from proto_mind.native_work_sessions import workspace_identity
from proto_mind.native_workspace_key import same_workspace
from proto_mind.project_learning import ProjectLearning, SCHEMA, _signal
from proto_mind.recall_vectors import table

METHODS = {"learning_list", "learning_preview", "learning_save", "learning_feedback", "learning_explain"}


def _check_application(body):
    if (not isinstance(body, dict) or set(body) != {"schema", "scope", "run_id", "input_sha256", "patch"}
            or body["schema"] != "proto_mind.repair_receipt.v1"
            or any(not HASH.fullmatch(body[k]) for k in ("scope", "input_sha256", "patch"))):
        raise ValueError("Invalid Show Me application evidence.")
    UUID(body["run_id"])


def _receipt_store(book):
    return PrivateRecordStore(book.store.directory.parent, "repair_receipts")


def _applied(book, run):
    if run["learning_policy"]["source"] != "repair":
        return ""
    rows, issues = _receipt_store(book).scan(_check_application)
    matches = [r["body"]["patch"] for r in rows if r["body"]["run_id"] == run["id"]
               and r["body"]["scope"] == book.key and r["body"]["input_sha256"] == run["input_sha256"]]
    if issues or len(matches) > 1:
        raise ValueError("Check Show Me receipt history.")
    return matches[0] if matches else ""


def _eligible(book, run):
    if run["id"] in book.seen_runs:
        return [], ""
    patch = _applied(book, run)
    seen = set(book.seen)
    result = []
    for item in candidates(run, applied=bool(patch)):
        key = candidate_key(item)
        # A review offer may predate the decision it would otherwise replace.
        prior = (book.predecessor(item, run["learning_policy"]["mode"], before=run.get("created_at"))
                 if item["kind"] == "decision" else None)
        # A literal reversal may recur after another explicit change. A
        # user's dismissal or unavailable source must never be revived.
        reversal = (prior and key in book.seen and all(r["state"] == "superseded"
                    for r in book.rows.values() if candidate_key(r["body"]) == key))
        if key not in seen or reversal:
            if prior:
                item = dict(item, supersedes_id=prior)
            result.append(item)
            seen.add(key)
        elif item["kind"] == "procedure" and run["learning_policy"]["mode"] == "automatic":
            prior = book.predecessor(item)
            if prior:
                result.append(dict(item, supersedes_id=prior))
    # Two proposed changes to the same decision in one message are ambiguous.
    links = [item["supersedes_id"] for item in result if "supersedes_id" in item]
    for item in result:
        if links.count(item.get("supersedes_id")) > 1:
            item.pop("supersedes_id")
        related = supports(book, item, run["conversation_id"])
        if related:
            item["related_ids"] = related
    return result, patch


def _signals(book, run, findings):
    context = run.get("context_manifest", {}).get("knowledge_context") or {}
    if not context.get("automatic_recall"):
        return []
    # Recalling an item is never a vote. A reuse signal requires the same
    # resolution AND validation from a separately checked run.
    pairs = {(f["fields"].get("solution"), f["fields"].get("check")) for f in findings
             if f["evidence"] in {"checked", "accepted", "applied_checked"}}
    result = []
    for ref in context["project_memory"]:
        row = book.rows.get(ref["id"])
        if not row or row["record_hash"] != ref["record_hash"] or row["state"] != "active":
            continue
        fields = row["body"].get("fields", {})
        reused = fields.get("check") and (fields.get("solution"), fields["check"]) in pairs
        # Bound passive samples so a popular preference cannot exhaust the
        # journal. Reserve space for new memories and explicit feedback.
        if book.event_count < book.store.record_limit - 1400 and (row["reused"] < 2 if reused else row["used"] < 3):
            result.append(_signal(row, "reused" if reused else "selected"))
    return result


def _previous_feedback(backend, book, run):
    """Only one identifiable reference in the immediately preceding chat turn."""
    verdict = feedback_from_words(run["input_preview"])
    if not verdict or run["learning_policy"]["source"] != "direct":
        return None
    page = backend.work_sessions.page(run["conversation_id"])
    history = page["runs"]
    if page["warnings"] or len(history) < 2 or history[0]["id"] != run["id"]:
        return None
    previous = history[1]
    policy = previous.get("learning_policy") or {}
    if (previous["display_status"] != "completed" or previous.get("agent_status", "completed") != "completed"
            or not same_workspace(previous.get("workspace"), run["workspace"])
            or not policy.get("capture") or policy.get("mode") != "automatic" or policy.get("source") != "direct"
            or feedback_from_words(previous["input_preview"])):
        return None
    metadata = previous.get("context_manifest", {}).get("knowledge_context") or {}
    refs = metadata.get("project_memory", [])
    if not metadata.get("automatic_recall") or len(refs) != 1:
        return None
    ref = refs[0]
    row = book.rows.get(ref["id"])
    if not row or row["state"] != "active" or row["record_hash"] != ref["record_hash"]:
        return None
    return _signal(row, verdict)


def _book(backend, run, archive=None):
    profile = run.get("learning_policy", {}).get("profile", "")
    if profile != backend.memory_profile:
        raise ValueError("The source belongs to another account profile.")
    return ProjectLearning(backend.root, backend.state_dir, run["conversation_id"], run["workspace"],
                           profile=profile, archive=archive).read()


def after_turn(backend, run, *, applied=False, archive=None):
    policy = run.get("learning_policy") if run else None
    if not policy or not policy["capture"] or policy["source"] == "media":
        return None
    if (run["status"] != "completed" or run["display_status"] != "completed"
            or run.get("agent_status", "completed") != "completed"):
        return None
    if policy["source"] == "repair" and not applied:
        return {"state": "waiting_for_patch", "count": 0}
    book = _book(backend, run, archive)
    if archive and archive.enabled and policy.get("archive") and run["id"] not in book.seen_runs:
        backend.work_sessions.archive_index.schedule(run)
    entries, patch = _eligible(book, run)
    if run["id"] in book.seen_runs:
        return {"state": "already_recorded", "count": 0}
    if policy["mode"] == "review":
        return {"state": "review" if entries else "empty", "count": len(entries)}
    vote = _previous_feedback(backend, book, run)
    signals = [vote] if vote else _signals(book, run, candidates(run, applied=applied))
    if not entries and not signals:
        return {"state": "empty", "count": 0}
    backend.work_sessions.inspect({"run_id": run["id"], "fingerprint": run["fingerprint"]}, run["conversation_id"])
    ids = book.save("automatic", run, entries=entries, signals=signals, patch=patch)
    return {"state": "saved" if ids else "feedback" if vote else "usage", "ids": ids, "count": len(ids), "observed": len(signals)}


def finish_learning(backend, run, *, application=None, archive=None):
    """A learning fault cannot turn delivered actions into a failed/retried turn."""
    try:
        # Only retry a proven local pre-publication conflict, always rebuilding
        # the candidate set. No provider, patch or uncertain write is repeated.
        recorded = False
        for attempt in range(5):
            try:
                if application and not recorded:
                    if not run or not run.get("learning_policy", {}).get("capture"):
                        return None
                    if run["learning_policy"]["source"] != "repair" or run["provider"] != "codex":
                        raise ValueError("Not a matching Show Me repair.")
                    book = _book(backend, run)
                    if not application.get("applied") or not book.workspace:
                        raise ValueError("No matching applied patch.")
                    _receipt_store(book).save({"schema": "proto_mind.repair_receipt.v1", "scope": book.key,
                                               "run_id": run["id"], "input_sha256": run["input_sha256"],
                                               "patch": application["digest"]}, _check_application)
                    recorded = True
                return after_turn(backend, run, applied=bool(application), archive=archive)
            except PrivateRecordConflict:
                if attempt == 4:
                    raise
                sleep(0.015 * (2 ** attempt))
    except Exception:
        # Do not copy sensitive provider text or filesystem exceptions to the result.
        return {"state": "unavailable", "count": 0}


def applied_run(backend, params, checkout, application):
    ref = params.get("learning_run")
    if not ref:
        return None
    run = backend.work_sessions.lookup(ref["run_id"], ref["conversation_id"])
    if not run.get("learning_policy", {}).get("capture"):
        return None
    if (not same_workspace(run["workspace"], workspace_identity(checkout))
            or run["status"] != "completed" or run["provider"] != "codex"
            or run.get("learning_policy", {}).get("source") != "repair"
            or run["access_mode"] != "full_access"):
        raise ValueError("The Show Me turn does not match this checkout.")
    captured = {row["path"]: row["sha256"] for row in (run.get("artifact_snapshot") or {}).get("items", [])
                if row["state"] == "captured"}
    if captured:
        # Older tests cannot vouch for a later, manually edited patch. Read
        # back the applied files in the destination via the scoped reader.
        if set(application["files"]) != set(captured):
            raise ValueError("Applied file set differs from the observed repair.")
        reader = backend.workspace({"workspace_root": params["source_project"]})
        if any(reader.read_file(path)["sha256"] != expected for path, expected in captured.items()):
            raise ValueError("Applied files differ from the observed repair.")
    return run


def _explain(backend, book, run):
    """Explain only the references actually attached to this reply, under today's visibility."""
    policy = run.get("learning_policy", {})
    if (not book.archive or not book.archive.accepts(run) or run["display_status"] != "completed"
            or policy.get("profile", "") != book.profile or not same_workspace(run["workspace"], book.workspace)):
        raise ValueError("This reply no longer belongs to the visible archive.")
    metadata = run.get("context_manifest", {}).get("knowledge_context") or {}
    refs = metadata.get("project_memory", [])
    selected = {r["id"] for r in refs}
    by_id = dict(book.rows)
    if selected - by_id.keys() and policy.get("archive"):
        by_id.update((r["id"], r) for r in past_rows(book, backend.work_sessions))
    results = []
    for ref in refs:
        row = by_id.get(ref["id"])
        if (not row or row["state"] not in {"active", "superseded", "history"}
                or row["record_hash"] != ref["record_hash"]):
            continue
        relations = [link for link in row.get("connections", []) if link["id"] in selected]
        chain = [source(row)] if row["state"] == "history" else book.sources(row)
        results.append({"id": row["id"], "temporal": row["temporal"], "connections": relations,
                        "sources": [s for s in chain if s["relation"] == "source" or s["id"] not in selected]})
    return {"schema": SCHEMA, "run_id": run["id"], "read_only": True, "items": results,
            "unavailable": len(refs) - len(results)}


def dispatch_learning(backend, method, params):
    extra = {"learning_list": {"query", "offset", "snapshot", "view"}, "learning_feedback": {"id", "record_hash", "action", "snapshot"},
             "learning_preview": {"run_id"}, "learning_explain": {"run_id"},
             "learning_save": {"run_id", "preview", "selected", "confirmed"}}
    if method not in METHODS or set(params) - {"workspace_root", "conversation_id", "memory_archive"} - extra[method]:
        raise ValueError("Only explicit project learning operations are supported.")
    conversation = str(UUID(params["conversation_id"]))
    workspace = workspace_identity(backend.workspace(params).root) if params.get("workspace_root") else None
    archive = MemoryArchive.parse(params.get("memory_archive"))
    book = ProjectLearning(backend.root, backend.state_dir, conversation, workspace,
                           profile=backend.memory_profile, archive=archive).read()
    if method == "learning_feedback":
        return book.feedback(params)
    if method == "learning_list":
        return book.listing(params.get("query", ""), view=params.get("view", "all"),
                            offset=params.get("offset", 0), snapshot=params.get("snapshot"),
                            sessions=backend.work_sessions) | {"vectors": table() is not None}
    run = backend.work_sessions.lookup(params["run_id"], conversation)
    if method == "learning_explain":
        return _explain(backend, book, run)
    if (not same_workspace(run["workspace"], workspace) or not run.get("learning_policy", {}).get("capture")
            or run["learning_policy"].get("profile", "") != backend.memory_profile
            or archive is not None and not archive.accepts(run)
            or run["learning_policy"]["mode"] != "review"):
        raise ValueError("No matching reviewable learning turn.")
    entries, patch = _eligible(book, run)
    material = {"schema": SCHEMA, "snapshot": book.fingerprint, "run_id": run["id"],
                "fingerprint": run["fingerprint"], "scope": book.key, "patch": patch,
                "entries": [dict(item, id=candidate_key(item), temporal=temporal(item),
                                 connections=connections(book, item, conversation),
                                 **({"previous": {"content": book.rows[item["supersedes_id"]]["body"]["content"],
                                                  "saved_at": book.rows[item["supersedes_id"]]["saved_at"]}}
                                    if item.get("supersedes_id") else {})) for item in entries]}
    preview = digest(material)
    if method == "learning_preview":
        return {**material, "preview": preview, "read_only": True}
    selected = params.get("selected")
    if (params.get("preview") != preview or params.get("confirmed") is not True or not isinstance(selected, list)
            or not selected or len(set(selected)) != len(selected)
            or not set(selected) <= {candidate_key(i) for i in entries}):
        raise ValueError("Review the exact current candidates before saving.")
    backend.work_sessions.inspect({"run_id": run["id"], "fingerprint": run["fingerprint"]}, conversation)
    ids = book.save("review", run, entries=[i for i in entries if candidate_key(i) in selected], patch=patch)
    return {"schema": SCHEMA, "state": "saved", "count": len(ids), "ids": ids}
