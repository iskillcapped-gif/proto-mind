"""Bounded, exact-turn Codex actions. Never use a focused chat as an RPC target."""

from __future__ import annotations

import hashlib
import json
import math
import threading
from uuid import UUID, uuid4

from proto_mind.native_codex import (
    CodexConnectionError,
    CodexRequestRejected,
    resolve_model_selection,
    require_image_model,
)
from proto_mind.native_codex_threads import thread_id


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def string(value, limit=4000):
    if not isinstance(value, str) or not value.strip() or "\0" in value or len(value) > limit:
        raise ValueError("Invalid or oversized Codex control value.")
    return value.strip()


def context_usage(raw):
    """last, never cumulative usage. The UI labels this as an estimate."""
    if not isinstance(raw, dict):
        return None
    last, window = raw.get("last"), raw.get("modelContextWindow")
    if not isinstance(last, dict):
        return None
    used = last.get("totalTokens")
    if type(used) is not int or not 0 <= used <= 10**12:
        return None
    data = {"used": used}
    if type(window) is int and 0 < window <= 10**12:
        baseline = 12000 if window > 12000 else 0
        ratio = max(0, window - max(used, baseline)) / (window - baseline)
        data.update(window=window, remaining=int(100 * ratio + 0.5))
    return data


def terminal_rows(result):
    data = result.get("data")
    if not isinstance(data, list):
        raise CodexConnectionError("Invalid background terminal list.")
    rows = []
    for entry in data[:50]:
        if not isinstance(entry, dict):
            continue
        # No credentials or command arguments in telemetry, even if the user
        # started a process with sensitive command-line parameters.
        pid, cpu, memory = (entry.get(k) for k in ("osPid", "cpuPercent", "rssKb"))
        label = str(entry.get("command", "")).strip().split(maxsplit=1)
        label = label[0].replace("\\", "/").split("/")[-1][:60] if label else ""
        item = {"command": label if label and all(c.isalnum() or c in "._-" for c in label) else "Process"}
        if type(pid) is int and 0 < pid < 2**32:
            item["pid"] = pid
        if type(cpu) in (float, int) and 0 <= cpu < 1e7 and math.isfinite(cpu):
            item["cpu"] = round(cpu, 1)
        if type(memory) is int and 0 <= memory < 2**50:
            item["rss_kb"] = memory
        rows.append(item)
    return {"rows": rows, "more": bool(result.get("nextCursor")) or len(data) > len(rows)}


def delegation(source, text, images=()):
    """Only an explicitly delegated transport input has tool authority."""
    if images:
        raise ValueError("Send agent messages without media.")
    # PM adds the sender label itself. It is not a user instruction or grant.
    return {
        "input": [],
        "toolOutput": {
            "namespace": "proto_mind",
            "name": "delegated_task",
            "output": json.dumps({"source": string(source, 256), "message": text}, ensure_ascii=False),
        },
    }


class CodexControls:
    """One controller per run. A scoped steering token also binds all other actions."""

    def __init__(
        self,
        steering,
        subscription,
        work_session,
        mode,
        *,
        external=None,
        fork=None,
        goal=None,
        expected_owner=None,
    ):
        self.steering, self.subscription, self.session = steering, subscription, work_session
        self.mode, self.external, self.fork, self.goal = mode, external, fork, goal
        self.expected_owner = expected_owner
        self.owner = None
        self.rpc = None
        self.closed = threading.Event()
        self.gate = threading.Lock()
        self.seen = set()
        self.challenge = None
        self.pending = None
        self.usage = None
        self.last_total = 0
        self.spent = 0
        self.has_images = False
        self.has_audio = False
        self.models = []
        self.switched = None

    def _emit(self, name, **fields):
        self.steering.emit(
            {
                "event": name,
                "request_id": self.steering.request_id,
                "conversation_id": self.steering.conversation_id,
                **fields,
            }
        )

    def bind(self, value, rpc):
        if value is None:
            self.close()
            self.steering.set_active(None)
            return
        if self.owner or self.closed.is_set():
            raise CodexConnectionError("The Codex turn has already been bound.")
        self.owner, self.rpc = value, rpc
        thread, turn = value
        owner = self.subscription.account_key
        if owner:
            self.session.observe(
                {
                    "event": "codex_bound",
                    "receipt": {
                        "turn": thread_id(turn),
                        "binding": digest(thread_id(thread)),
                        "account": owner,
                    },
                }
            )
        self.steering.set_active(value, rpc)
        self._emit(
            "codex_controls",
            capabilities=sorted(getattr(rpc, "capabilities", ())),
            run_id=self.session.record["id"],
            mode=self.mode,
            models=self.models,
            account_ref=owner,
        )

    def close(self):
        self.closed.set()
        with self.gate:
            if self.pending is not None:
                self.pending.set()

    def observe(self, method, params):
        if (
            self.closed.is_set()
            or not self.owner
            or self.owner != (params.get("threadId"), params.get("turnId"))
        ):
            return
        if method == "thread/tokenUsage/updated":
            value = context_usage(params.get("tokenUsage"))
            total = (params.get("tokenUsage") or {}).get("total") if value else None
            if isinstance(total, dict) and type(total.get("totalTokens")) is int:
                current = total["totalTokens"]
                if 0 < current <= 10**12 and current != self.last_total:
                    self.spent += (
                        current - self.last_total if 0 < self.last_total < current else value["used"]
                    )
                    self.last_total = current
                value["turn_tokens"] = self.spent
            if value is not None and self.usage != value:
                self.usage = value
                self.session.observe({"event": "codex_context", "usage": value})
                self._emit("codex_context", usage=value)
        elif method == "model/rerouted":
            model = params.get("toModel")
            if isinstance(model, str) and any(row["id"] == model for row in self.models):
                self._emit("codex_rerouted", model=model)
        elif method == "item/completed" and (params.get("item") or {}).get("type") == "userMessage":
            if any(
                isinstance(x, dict) and x.get("type") in {"image", "localImage"}
                for x in params["item"].get("content", [])
            ):
                self.has_images = True

    def _owner(self, p):
        token = self.steering.target
        if (
            not token
            or token[0] != p.get("token")
            or self.owner != token[1]
            or self.rpc is not token[2]
            or self.closed.is_set()
            or self.steering.closed.is_set()
            or p.get("request_id") != self.steering.request_id
            or str(UUID(str(p.get("conversation_id")))) != self.steering.conversation_id
        ):
            raise ValueError("This action no longer belongs to the running turn.")
        return self.owner

    def action(self, p):
        thread, turn = self._owner(p)
        action = p.get("action")
        if action == "approval":
            with self.gate:
                self._owner(p)
                if (
                    not self.challenge
                    or p.get("challenge") != self.challenge
                    or self.pending.is_set()
                    or type(p.get("allow")) is not bool
                ):
                    raise ValueError("This one-time approval is no longer pending.")
                self.allow = p["allow"]
                self.pending.set()
            return {"status": "delivered"}
        rpc = self.rpc
        if action not in {"ask", "switch", "terminals"} or action not in rpc.capabilities:
            raise ValueError("Update Codex CLI to use this action.")
        if action == "terminals":
            result = rpc.request(
                "thread/backgroundTerminals/list", {"threadId": thread, "limit": 50}, timeout=8
            )
            from proto_mind.native_task_metrics import snapshot

            self._owner(p)
            processes = snapshot(getattr(rpc, "process", None))
            self._owner(p)
            return {**terminal_rows(result), "processes": processes}
        if p.get("cloud_consent") is not True:
            raise ValueError("Cloud processing not enabled.")
        key = str(UUID(str(p.get("action_id"))))
        with self.gate:
            self._owner(p)
            if key in self.seen or len(self.seen) >= 256:
                raise ValueError("Action already submitted or limit reached. No retry.")
            self.seen.add(key)
        target = {"threadId": thread}
        if action == "switch":
            model, effort = resolve_model_selection(
                self.models, string(p.get("model"), 160), p.get("effort", "")
            )
            if self.has_images:
                require_image_model(self.models, model)
            if self.has_audio and not any(option["id"] == model and "audio" in option["input_modalities"]
                                          for option in self.models):
                raise CodexConnectionError("This turn includes audio. Choose a model with audio input.")
            if effort:
                target["effort"] = effort
            target.update(turnId=turn, model=model)
            try:
                result = rpc.request("turn/settings/update", target, timeout=12)
            except CodexRequestRejected:
                raise CodexConnectionError(
                    "Codex declined the temporary model change. The saved selection is unchanged."
                ) from None
            if result.get("status") != "applied":
                raise CodexConnectionError("No active step is available for this change.")
            self.switched = (model, effort)
            return {"status": "applied", "model": model, "effort": effort}
        if self.challenge:
            raise ValueError("Resolve the pending approval first.")
        target.update(expectedTurnId=turn, allowInProgressTurn=True, prompt=string(p.get("text")))
        result = rpc.request("thread/sample", target, timeout=120)
        if (
            result.get("sourceTurnId") != turn
            or not isinstance(result.get("text"), str)
            or not result["text"].strip()
        ):
            raise CodexConnectionError("No separate text response. The main turn was not retried.")
        return {"text": result["text"][:50000], "truncated": len(result["text"]) > 50000}

    def approve(self, message, cancelled, changes):
        """No remembered grants, automatic approvals, arbitrary methods or policy amendments."""
        params = message.get("params", {})
        command = message.get("method") == "item/commandExecution/requestApproval"
        if (
            self.mode != "project"
            or self.owner != (params.get("threadId"), params.get("turnId"))
            or self.closed.is_set()
            or cancelled.is_set()
            or not isinstance(params.get("itemId"), str)
            or message.get("method")
            not in {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}
        ):
            return "decline"
        if command:
            choices = params.get("availableDecisions")
            if choices is not None and "accept" not in choices:
                return "decline"
            details = params.get("command")
            if not isinstance(details, str) or not details.strip():
                return "decline"
            details = "\n".join(
                filter(
                    None,
                    [
                        params.get("cwd"),
                        details,
                        json.dumps(params["additionalPermissions"], ensure_ascii=False)
                        if params.get("additionalPermissions")
                        else None,
                        json.dumps(params["networkApprovalContext"], ensure_ascii=False)
                        if params.get("networkApprovalContext")
                        else None,
                    ],
                )
            )
        else:
            patch = changes.get(params["itemId"])
            if not patch:
                return "decline"
            details = (
                str(params.get("grantRoot") or "") + "\n" + json.dumps(patch, ensure_ascii=False, indent=2)
            )
        if len(details) > 20000 or "\0" in details:
            self._emit("codex_approval_closed", reason="The full request could not be displayed. Declined.")
            return "decline"
        with self.gate:
            self.challenge, self.pending, self.allow = str(uuid4()), threading.Event(), False
        try:
            self._emit(
                "codex_approval",
                challenge=self.challenge,
                kind="command" if command else "file",
                details=details,
                reason=str(params.get("reason") or "")[:1200],
            )
            while not self.pending.wait(0.2):
                if cancelled.is_set() or self.closed.is_set():
                    return "decline"
            return (
                "accept" if self.allow and not cancelled.is_set() and not self.closed.is_set() else "decline"
            )
        finally:
            with self.gate:
                self.challenge = self.pending = None
            self._emit("codex_approval_closed")
