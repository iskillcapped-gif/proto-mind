"""Opt-in, cold Codex actions. No model call for history or goal bookkeeping."""

from __future__ import annotations

from contextlib import contextmanager
from uuid import UUID

from proto_mind.native_codex import (
    CodexConnectionError,
    MAX_ANSWER_CHARS,
    TurnCancelled,
    find_codex_executable,
    resolve_model_selection,
)
from proto_mind.native_codex_controls import digest, string
from proto_mind.native_codex_threads import thread_id
from proto_mind.native_work_sessions import workspace_identity
from proto_mind.native_workspace_key import same_workspace


def _require(rpc, name):
    if name not in getattr(rpc, "capabilities", ()):
        raise ValueError("This action requires a newer Codex CLI.")


def _account(sub):
    if not sub.account()["connected"] or not sub.account_key:
        raise ValueError("Reconnect the original ChatGPT account first.")
    return sub.account_key


def _resolve(backend, sub, p):
    """The client supplies PM IDs only. Never accept a provider thread or turn ID."""
    conversation = str(UUID(str(p.get("conversation_id"))))
    record = backend.work_sessions.lookup(p.get("run_id"), conversation)
    receipt = record.get("codex_turn")
    if record["provider"] != "codex" or not isinstance(receipt, dict):
        raise ValueError("No exact Codex turn receipt. Available for new Codex messages only.")
    if record["display_status"] in {"running", "preparing"}:
        raise ValueError("Wait for the task to finish first.")
    mode = record["access_mode"]
    logical = workspace_identity(backend.agent_workspace(p))
    if mode != p.get("mode") or not same_workspace(logical, record["workspace"]):
        raise ValueError("Choose the original project and access mode first.")
    row = sub.threads.binding(conversation, logical, mode=mode)
    if (
        not row
        or receipt.get("binding") != digest(row["thread_id"])
        or receipt.get("account") != _account(sub)
    ):
        raise ValueError("The Codex account or thread changed. No other history was used.")
    return {
        "thread": row["thread_id"],
        "turn": thread_id(receipt.get("turn")),
        "mode": mode,
        "account": sub.account_key,
        "contract": row["instruction_contract_hash"],
    }, record


def goal_owner(backend, params, conversation, mode):
    """Recheck the saved goal against the original turn before including it in a prompt."""
    ref, _ = _resolve(
        backend,
        backend.subscription,
        {
            "conversation_id": conversation,
            "mode": mode,
            "workspace_root": params.get("workspace_root"),
            "run_id": params.get("session_goal_run_id"),
        },
    )
    return ref["account"]


def _pages(rpc, method, params, *, count=30):
    seen = set()
    for _ in range(count):
        page = rpc.request(method, params, timeout=12)
        rows = page.get("data")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise CodexConnectionError("Invalid Codex history response.")
        yield from rows
        cursor = page.get("nextCursor")
        if not cursor:
            return
        if not isinstance(cursor, str) or cursor in seen:
            raise CodexConnectionError("Invalid Codex history cursor.")
        seen.add(cursor)
        params = {**params, "cursor": cursor}
    raise CodexConnectionError("The selected message is beyond this history window.")


def _turn_status(rpc, ref):
    _require(rpc, "history")
    for row in _pages(
        rpc,
        "thread/turns/list",
        {"threadId": ref["thread"], "limit": 100, "itemsView": "notLoaded", "sortDirection": "desc"},
    ):
        if row.get("id") == ref["turn"]:
            status = row.get("status")
            return status if status in {"completed", "interrupted", "failed", "inProgress"} else "unknown"
    return "missing"


def _recover(rpc, ref):
    status = _turn_status(rpc, ref)
    if status != "completed":
        return {"status": status}
    # Newest first. Never restore hidden reasoning, a command, partial output,
    # commentary or an answer prior to a later steering message.
    for row in _pages(
        rpc,
        "thread/items/list",
        {
            "threadId": ref["thread"],
            "turnId": ref["turn"],
            "limit": 30,
            "sortDirection": "desc",
            "deferOutput": {"commandExecution": True, "mcpToolCall": True},
        },
    ):
        if row.get("turnId") != ref["turn"] or not isinstance(row.get("item"), dict):
            raise CodexConnectionError("Unrelated message in Codex response.")
        item = row["item"]
        if item.get("type") == "userMessage":
            break
        if item.get("type") == "agentMessage" and item.get("phase") == "final_answer":
            return {"status": "recovered", "text": string(item.get("text"), MAX_ANSWER_CHARS)}
    return {"status": "no_final_text"}


def resolve_branch(backend, source, target, mode):
    if not isinstance(source, dict) or str(UUID(str(source.get("conversation_id")))) == target:
        raise ValueError("A branch needs another source chat.")
    sub = backend.subscription
    ref, _ = _resolve(backend, sub, source)
    if ref["mode"] != mode:
        raise ValueError("Choose the source access mode and tool set to branch.")
    rpc = sub.connect()
    _require(rpc, "branch")
    if _turn_status(rpc, ref) != "completed":
        raise ValueError("Only a completed Codex turn can be branched.")
    return ref


def _goal(rpc, action, ref, p):
    _require(rpc, "goal")
    target = {"threadId": ref["thread"]}
    if action == "goal_clear":
        rpc.request("thread/goal/clear", target)
    elif action == "goal_set":
        budget = p.get("budget")
        if type(budget) is not int or not 100 <= budget <= 1_000_000_000:
            raise ValueError("Enter a token budget between 100 and 1,000,000,000.")
        # 'active' launches unsolicited follow-up turns in current Codex.
        # PM alone schedules explicit queued messages and accounts for usage.
        target_text = string(p.get("objective"), 2000)
        rpc.request(
            "thread/goal/set",
            {**target, "origin": "user", "status": "paused", "objective": target_text, "tokenBudget": budget},
        )
    result = rpc.request("thread/goal/get", target).get("goal")
    if action == "goal_clear" and result is not None:
        raise CodexConnectionError("Codex did not confirm goal removal.")
    if action == "goal_set" and (
        not result
        or result.get("objective") != target_text
        or result.get("tokenBudget") != budget
        or result.get("status") != "paused"
    ):
        raise CodexConnectionError("Codex did not confirm the paused goal.")
    if not result:
        return {"goal": None}
    if result.get("threadId") != ref["thread"]:
        raise CodexConnectionError("Unexpected goal owner.")
    return {
        "goal": {
            "objective": string(result["objective"], 2000),
            "budget": result.get("tokenBudget"),
            "state": result.get("status"),
        }
    }


def _await_action(sub, rpc, thread, turn, *, review):
    text, report, compacted, entered, exited = "", "", False, False, False
    while True:
        if sub.cancelled.is_set():
            raise TurnCancelled("Codex operation stopped. No automatic retry.")
        event = rpc.next_event(timeout=0.25)
        method, params = event.get("method"), event.get("params") or {}
        if method == "proto_mind/tool_refused":
            raise CodexConnectionError("Unsupported operation declined during maintenance.")
        if params.get("threadId") != thread:
            continue
        event_turn = (params.get("turn") or {}).get("id") or params.get("turnId")
        if method == "turn/started" and not turn:
            turn = thread_id(event_turn)
            sub.active_turn = (thread, turn)
        if not turn or event_turn != turn:
            continue
        if method == "item/completed":
            item = params.get("item") or {}
            kind = item.get("type")
            if kind == "contextCompaction":
                compacted = True
            if review:
                if kind == "enteredReviewMode":
                    entered = True
                elif kind == "exitedReviewMode" and entered:
                    exited, report = True, item.get("review")
                elif kind == "agentMessage" and item.get("phase") != "commentary":
                    text = item.get("text")
        if method == "turn/completed":
            if params["turn"].get("status") != "completed":
                raise CodexConnectionError("Codex operation did not complete. No automatic retry.")
            if review and entered and exited:
                return {"status": "reviewed", "text": string(report or text, MAX_ANSWER_CHARS)}
            if not review and compacted:
                return {"status": "compacted"}
            raise CodexConnectionError("Codex did not confirm the requested result.")


def _maintenance(sub, rpc, action, p, ref, root):
    _require(rpc, action)
    if sub.cancelled.is_set():
        raise TurnCancelled("Operation cancelled before dispatch.")
    config = {"cwd": str(root), "sandbox": "read-only", "approvalPolicy": "never"}
    if action == "review":
        model, _ = resolve_model_selection(sub.models(), p.get("model", ""), "")
        result = rpc.request("thread/start", {**config, "model": model or None, "ephemeral": True})
        thread = sub._validate_thread_policy(result, None, root, "chat")
        if sub.cancelled.is_set():
            raise TurnCancelled("Review cancelled before dispatch.")
        started = rpc.request("review/start", {"threadId": thread, "target": {"type": "uncommittedChanges"}})
        turn = thread_id(started["turn"]["id"])
        if started.get("reviewThreadId") != thread:
            raise CodexConnectionError("Unexpected review thread.")
        sub.active_turn = (thread, turn)
    else:
        thread = ref["thread"]
        result = rpc.request("thread/resume", {**config, "threadId": thread, "excludeTurns": True})
        sub._validate_thread_policy(result, thread, root, "chat")
        if sub.cancelled.is_set():
            raise TurnCancelled("Compaction cancelled before dispatch.")
        rpc.request("thread/compact/start", {"threadId": thread})
        turn = None
    return _await_action(sub, rpc, thread, turn, review=action == "review")


@contextmanager
def _exclusive(backend, request_id):
    if backend.closing.is_set() or not backend.busy.acquire(blocking=False):
        raise ValueError("Wait for the active turn to finish.")
    sub = None
    try:
        sub = backend._subscription_factory(backend.subscription_state)
        backend.active_request, backend.active_provider = request_id, "codex"
        backend.active_maintenance = sub
        sub.prepare_turn()
        if backend.closing.is_set():
            raise TurnCancelled("Window closed.")
        yield sub
    finally:
        backend.active_request = backend.active_provider = backend.active_maintenance = None
        try:
            if sub is not None:
                sub.close()
        finally:
            backend.busy.release()


def manage(backend, p, request_id):
    action = p.get("action")
    if action not in {
        "review",
        "compact",
        "recover",
        "branch",
        "goal_get",
        "goal_set",
        "goal_clear",
        "context",
    }:
        raise ValueError("Unknown Codex action.")
    if action in {"review", "compact"} and p.get("cloud_consent") is not True:
        raise ValueError("This action makes a separate cloud request.")
    with _exclusive(backend, request_id) as sub:
        if action == "review":
            from pathlib import Path

            root = backend.workspace(p).root
            if root in {Path.home().resolve(), Path(root.anchor)} or not (root / ".git").exists():
                raise ValueError("Select the root of a Git project to review changes.")
            owner = _account(sub)
            sub.close()
            sub.rpc = sub.transport_factory(find_codex_executable(), sub.home, root, review=True)
            if _account(sub) != owner:
                raise ValueError("Account changed before review.")
            return _maintenance(sub, sub.rpc, action, p, None, root)
        if action.startswith("goal_"):
            # The chat process may still own the rollout writer lock.
            if action != "goal_get":
                backend.subscription.close()
            _account(sub)
            sub.close()
            sub.rpc = sub.transport_factory(find_codex_executable(), sub.home, sub.workspace, goals=True)
        ref, record = _resolve(backend, sub, p)
        rpc = sub.connect()
        base = {"mode": ref["mode"], "conversation_id": record["conversation_id"], "run_id": record["id"]}
        if action == "recover":
            return {
                **base,
                "input_sha256": record["input_sha256"],
                "usage": record.get("codex_context"),
                **_recover(rpc, ref),
            }
        if action == "branch":
            _require(rpc, "branch")
            return {**base, "status": _turn_status(rpc, ref)}
        if action == "context":
            return {**base, "usage": record.get("codex_context")}
        if action == "compact":
            backend.subscription.close()  # Do not keep a pre-compaction rollout in memory.
            return {**base, **_maintenance(sub, rpc, action, p, ref, sub.workspace)}
        return {**base, **_goal(rpc, action, ref, p)}
