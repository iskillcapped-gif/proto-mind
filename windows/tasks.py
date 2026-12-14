"""Capture the owner before calling the bridge. Never route work through focus."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field, replace
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION
from proto_mind.native_bridge import MAX_INPUT_CHARS, describe_input
from proto_mind.native_claude_sessions import BOOTSTRAP_MESSAGES
from proto_mind.project_recall_search import ALGORITHM
from windows.bridge import Bridge
from windows.credentials import Credentials
from windows.language import t
from windows.storage import Chat, Store, encode


@dataclass
class Execution:
    chat: Chat
    turn: str
    pipe: Bridge
    start: float = field(default_factory=time.monotonic)
    text: str = ""
    steering: str = ""
    pending: int = 0
    sent: bool = False
    stopping: bool = False
    done: bool = False
    unsaved: tuple | None = None
    log: list = field(default_factory=list)
    ancestors: tuple = ()
    pane: int = 0
    media: dict | None = None
    prompt: str = ""
    selected: dict = field(default_factory=dict)
    screen: bool = False


def check_response(run, data):
    """Verify the original provider response before selecting the readable projection."""
    from proto_mind.native_turn_lineage import build_turn_reference

    if data.get("conversation_id") != run.chat.id:
        raise ValueError("Mismatched conversation.")
    if data.get("operator") or run.chat.model.provider == "mock":
        return None
    session = data.get("work_session") or {}
    if session.get("id") != run.turn or session.get("conversation_id") != run.chat.id:
        raise ValueError("Missing or mismatched work session.")
    # The primary user message and the turn are one-to-one on Windows. Steers
    # are separate delivery receipts and cannot replace that primary message.
    ref = build_turn_reference(
        receipt=session["turn_receipt"],
        source_message_id=run.turn,
        input_text=run.prompt,
        response=data["text"],
    )
    if (
        ref["run_id"] != run.turn
        or ref["conversation_id"] != run.chat.id
        or ref["provider"] != run.chat.model.provider
        or ref["mode"] != ("full_access" if run.chat.full else "chat")
    ):
        raise ValueError("The reply targets another task or provider.")
    if data.get("show_me") != run.media:
        raise ValueError("Mismatched media reference.")
    for group, field_name in (("images", "image_context"), ("pdfs", "pdf_context")):
        if (data.get(field_name) or []) != run.selected.get(group, []):
            raise ValueError("Mismatched attachment.")
    for group, rows in (
        ("files", data.get("workspace_context", [])),
        ("project_memory", (data.get("knowledge_context") or {}).get("project_memory", [])),
    ):
        expected = run.selected.get(group, [])
        if expected and (
            len(rows) != len(expected)
            or any(not all(row.get(k) == v for k, v in spec.items()) for row, spec in zip(rows, expected))
        ):
            raise ValueError("Mismatched project context.")
    return ref


def specs(attachments):
    result = {"files": [], "images": [], "pdfs": [], "project_memory": []}
    for item in attachments:
        if item["kind"] not in result:
            raise ValueError(
                t("Review the attachment before sending.", "Проверьте вложение перед отправкой.")
            )
        result[item["kind"]].append(item["spec"])
    return result


class Tasks(QObject):
    cloudChanged = Signal(bool)
    started = Signal(str)
    changed = Signal(str)
    completed = Signal(str, str, str)
    warning = Signal(str, str)
    tool = Signal(object, dict)

    def __init__(self, store: Store, parent=None, factory=Bridge):
        super().__init__(parent)
        self.store = store
        self.finished = False
        self.vault = Credentials(store.profile.secrets)
        self.running: dict[str, Execution] = {}
        self.bridges = {}
        self.services = {}
        self.factory = factory
        from windows.renewal import Renewals

        self.renewals = Renewals(self)
        self.visible = lambda key: False
        self.last_usage = {}
        self.dirty = set()
        self.pulse = QTimer(self, interval=60)
        self.pulse.timeout.connect(self.flush)
        self.pulse.start()

    @property
    def busy(self):
        return bool(self.running or any(b.pending for b in self.bridges.values()))

    def flush(self):
        changed, self.dirty = self.dirty, set()
        for chat in changed:
            self.changed.emit(chat)

    def _bridge(self, owner, account, services=False):
        pool = self.services if services else self.bridges
        pipe = pool.get(owner)
        if pipe and (pipe.shutting or pipe.account != account):
            if pipe.pending:
                raise ValueError(t("Wait for the current request.", "Дождитесь текущего запроса."))
            pipe.dispose()
            pipe = None
        if pipe is None:
            # Keep idle memory bounded. An idle bridge owns no live tasks.
            if len(pool) >= (3 if services else 4):
                for key, idle in list(pool.items()):
                    if key not in self.running and not idle.pending:
                        pool.pop(key).dispose()
                        break
            pipe = pool[owner] = self.factory(self.store.profile, account, self)
            if not services:
                pipe.progress.connect(lambda e, key=owner: self._event(key, e))
        return pipe

    def service(self, method, params, callback, *, account=""):
        try:
            return self._bridge(account, account, True).request(method, params, callback)
        except (OSError, RuntimeError, ValueError) as exc:
            callback(None, {"message": str(exc)})

    def _params(self, chat, text, *, approved=False, attachments=None, media=None, criteria=None):
        ms = chat.model
        is_cloud = ms.cloud and not text.startswith("/")
        consent = bool(self.store.get("consent", False))
        if is_cloud and not consent:
            raise ValueError(
                t(
                    "Enable cloud processing in Settings first.",
                    "Сначала разрешите облачную обработку в настройках.",
                )
            )
        if not text or len(text) > MAX_INPUT_CHARS or "\0" in text:
            raise ValueError(t("Check the message length.", "Проверьте длину сообщения."))
        if text.startswith("/"):
            meta = describe_input(text)
            if meta.get("blocked") or meta.get("requires_confirmation") and not approved:
                raise ValueError(meta.get("notice") or t("Confirm this command.", "Подтвердите команду."))
            if media or attachments:
                raise ValueError(
                    t("Send attachments in a regular message.", "Отправьте вложения в обычном сообщении.")
                )
        params = dict(
            conversation_id=chat.id,
            provider=ms.provider,
            text=text,
            model=ms.model,
            reasoning_effort=ms.effort,
            cloud_consent=consent,
            history=self.store.history(chat.id, BOOTSTRAP_MESSAGES if ms.provider == "claude" else 12),
            access_mode="chat",
            agent_contract_version=3,
            workspace_tools_version=1,
        )
        # Bound serialized input before the turn is accepted.
        while len(encode(params["history"]).encode()) > 3_000_000:
            params["history"] = params["history"][1:]
        if chat.workspace:
            params["workspace_root"] = chat.workspace
        if approved:
            params["confirmed_text"] = text
        if criteria:
            params["criteria"] = criteria
        if ms.provider == "api" and is_cloud:
            connection = self.store.get("api_connections", {}).get(ms.connection)
            if not connection:
                raise ValueError(t("Choose an API connection.", "Выберите API-подключение."))
            params["api_connection"] = dict(
                endpoint=connection["endpoint"],
                format=connection["format"],
                key=self.vault.read("api." + ms.connection),
            )
            params["api_workspace_tools"] = bool(connection.get("tools"))
        if is_cloud and ms.provider in ("codex", "claude"):
            params.update(
                auto_project_recall=bool(chat.workspace and self.store.get("recall", False)),
                project_recall_algorithm=ALGORITHM,
                auto_skills=bool(self.store.get("skills", False)),
                local_skill_selection=True,
            )
        if media:
            if ms.provider != "codex" or attachments or text.startswith("/"):
                raise ValueError(
                    t(
                        "Use Codex without extra attachments for media.",
                        "Выберите Codex без других вложений для анализа записи.",
                    )
                )
            if chat.full:
                from pathlib import Path

                from proto_mind.native_show_me_review import worktree_parent

                if not chat.workspace or Path(chat.workspace).parent != worktree_parent(
                    self.store.profile.state
                ):
                    raise ValueError(
                        t(
                            "Repair requires a separate checkout.",
                            "Для исправления нужна отдельная копия проекта.",
                        )
                    )
            params["show_me"] = media
        if attachments:
            for kind, values in specs(attachments).items():
                if values:
                    params[kind] = values
        if chat.full and (ms.provider not in ("claude", "codex") or not consent):
            raise ValueError(t("Check this chat’s access settings.", "Проверьте доступ этого чата."))
        if chat.full and self.store.get("screen_tools", False):
            params["windows_screen_tools"] = True
        return params

    def start(
        self,
        key: str,
        text,
        *,
        preserve=False,
        approved=False,
        media=None,
        criteria=None,
        one_turn_access=False,
        ancestors=(),
        chat_only=False,
        expected_claude_account=None,
        use_plan=False,
        authorized=None,
    ):
        stored = self.store.chat(key)
        if chat_only and one_turn_access:
            raise ValueError("Conflicting access modes.")
        chat = replace(stored, full=one_turn_access) if one_turn_access or chat_only else stored
        if key in ancestors or len(ancestors) > 4:
            raise ValueError(t("Recursive delegation stopped.", "Рекурсивная передача остановлена."))
        if key in self.running:
            raise ValueError(t("This chat is busy.", "В этом чате уже идёт задача."))
        text = text.strip()
        plan = self.store.get("plan." + key) if use_plan and not text.startswith("/") and not preserve else {}
        if plan:
            criteria = plan.get("criteria", [])
        params = self._params(
            chat,
            text,
            approved=approved,
            attachments=[] if preserve else chat.attachments,
            media=media,
            criteria=criteria,
        )
        if chat_only:
            params.pop("api_workspace_tools", None)
        if (
            chat.model.provider == "codex"
            and chat.workspace
            and not preserve
            and not media
            and not text.startswith("/")
            and self.store.get("memory_suggestions", False)
        ):
            params["memory_suggestions"] = True
        if plan and plan.get("continuation"):
            params["continuation"] = plan["continuation"]
        if expected_claude_account:
            if chat.model.provider != "claude" or not preserve or media or text.startswith("/"):
                raise ValueError("Invalid continuation target.")
            params["expected_claude_account"] = expected_claude_account
        pipe = self._bridge(key, chat.model.account)
        if pipe.pending:
            raise ValueError(
                t("Wait for the previous action to finish.", "Дождитесь завершения предыдущего действия.")
            )
        turn = self.store.begin(stored, text, preserve=preserve, full=chat.full, consume_plan=plan)
        execution = self.running[key] = Execution(
            chat,
            turn,
            pipe,
            ancestors=ancestors,
            media=media,
            screen=params.get("windows_screen_tools", False),
            prompt=text,
            selected=specs([] if preserve else chat.attachments),
        )
        params["run_id"] = turn
        self.started.emit(key)

        def dispatch(grant=None, error=None):
            if self.running.get(key) is not execution:
                return
            if error or execution.stopping:
                self._finish(
                    execution,
                    None,
                    error or {"message": t("Cancelled before send.", "Отменено до отправки.")},
                )
                return
            try:
                if authorized is not None and not authorized():
                    self._finish(
                        execution,
                        None,
                        dict(message=t("Remote access changed.", "Удалённый доступ изменился.")),
                    )
                    return
                if grant is not None:
                    params.update(access_mode="full_access", access_token=grant["token"])
                execution.sent = True
                pipe.request(
                    "process", params, lambda data, err: self._finish(execution, data, err), key=turn
                )
            except Exception as exc:
                self._finish(execution, None, {"message": str(exc), "unknown": True})

        if chat.full and not text.startswith("/"):
            grant = dict(
                conversation_id=key,
                mode="full_access",
                confirmation=FULL_ACCESS_CONFIRMATION,
                cloud_consent=True,
            )
            if chat.workspace:
                grant["workspace_root"] = chat.workspace
            try:
                pipe.request("agent_access", grant, dispatch)
            except Exception as exc:
                self._finish(execution, None, {"message": str(exc)})
        else:
            dispatch()
        return turn

    def _event(self, key, e):
        run = self.running.get(key)
        if not run or run.turn != e.get("request_id") or run.done:
            return
        name = e.get("event")
        if name == "answer_delta":
            run.text += str(e.get("delta", ""))
        elif name == "answer_reset":
            run.text = ""
        elif name == "steering_ready" and e.get("conversation_id") == key:
            run.steering = e.get("token") or ""
        elif name == "workspace_tool":
            if (
                not run.stopping
                and e.get("conversation_id") == key
                and e.get("expires_at", 0) > time.time()
                and (run.chat.full or run.chat.model.provider == "api")
            ):
                self.tool.emit(run, e)
            else:
                self.tool_result(run, e, error="This tool call is no longer authorized.")
        elif name:
            run.log.append(e)
            run.log = run.log[-100:]
        self.dirty.add(key)

    def tool_result(self, run, e, result=None, error=""):
        if run.done or self.running.get(run.chat.id) is not run or run.turn != e.get("request_id"):
            return
        params = dict(
            request_id=run.turn, call_id=e["call_id"], success=not error, result=result, error=error
        )
        from proto_mind.native_workspace_tools import MAX_RESULT_BYTES

        if len(json.dumps(params, ensure_ascii=False, allow_nan=False).encode()) > MAX_RESULT_BYTES:
            params.update(
                success=False,
                result=None,
                error="Tool output too large. Check prior effects before continuing.",
            )
        try:
            run.pipe.request("workspace_tool_result", params, lambda *_: None)
        except (ValueError, RuntimeError):
            self.warning.emit(
                run.chat.id,
                t(
                    "Tool result delivery uncertain. Check before retrying.",
                    "Доставка результата под вопросом. Проверьте его перед повтором.",
                ),
            )

    def stop(self, key):
        run = self.running.get(key)
        if not run or run.stopping or run.done:
            return
        run.stopping = True
        run.steering = ""
        self.changed.emit(key)
        if run.sent:

            def reported(data, error):
                if self.running.get(key) is run and (error or not data.get("cancel_requested")):
                    run.stopping = False
                    self.warning.emit(key, (error or data).get("message") or data.get("notice", ""))
                    self.changed.emit(key)

            run.pipe.request("cancel", {"request_id": run.turn}, reported)

    def steer(self, key, text, *, preserve=False):
        run = self.running.get(key)
        if not run or run.stopping or run.done or not run.steering or run.pending:
            raise ValueError(
                t(
                    "Wait until this model accepts a correction. Your draft is saved.",
                    "Модель пока не принимает уточнения. Черновик сохранён.",
                )
            )
        if not self.store.get("consent"):
            raise ValueError(t("Cloud processing is off.", "Облачная обработка выключена."))
        chat = self.store.chat(key)
        payload = dict(
            request_id=run.turn,
            conversation_id=key,
            token=run.steering,
            message_id=str(uuid4()),
            text=text,
            cloud_consent=True,
        )
        if chat.attachments and not preserve:
            selected = specs(chat.attachments)
            if selected.pop("project_memory"):
                raise ValueError(
                    t(
                        "Attach project notes in a new turn.",
                        "Заметки можно приложить к следующему сообщению.",
                    )
                )
            payload["attachments"] = selected
        seq = self.store.steer(key, run.turn, text, preserve=preserve, attachments=chat.attachments)
        run.pending = seq

        def receipt(data, error):
            run.pending = 0
            ok = (
                not error
                and data.get("message_id") == payload["message_id"]
                and data.get("status") == "accepted"
            )
            self.store.delivered(seq, ok)
            if not ok:
                self.warning.emit(
                    key,
                    t(
                        "Delivery not confirmed. Check the conversation before retrying.",
                        "Доставка не подтверждена. Перед повтором проверьте чат.",
                    ),
                )
            elif not preserve and self.store.chat(key).attachments == chat.attachments:
                self.store.update(key, attachments=[])
            if ok and not preserve and chat.attachments:
                from windows.shelf import remember

                remember(self, run.turn, seq)
            self.changed.emit(key)

        try:
            run.pipe.request("steer", payload, receipt)
        except (ValueError, RuntimeError):
            receipt(None, {"unknown": True})
        self.changed.emit(key)
        return payload["message_id"]

    def _finish(self, run, result, error):
        chat = run.chat.id
        if run.done or self.running.get(chat) is not run:
            return
        details = {}
        if error:
            status = "unknown" if error.get("unknown") else "failed"
            text = error.get("message") or t("Check this turn.", "Проверьте этот ход.")
            if error.get("resets_at") and status == "failed" and run.chat.model.provider == "claude":
                details["resets_at"] = error["resets_at"]
                details["claude_account"] = error.get("claude_account", "")
                if details["claude_account"]:
                    from windows.renewal import interruption_label

                    text = interruption_label()
            if run.text:
                details["partial_reply"] = run.text[:250000]
            for e in reversed(run.log):
                if e.get("event") == "agent_run" and isinstance(e.get("receipt"), dict):
                    details["agent_run"] = e["receipt"]
                    break
        else:
            result = result or {}
            try:
                ref = check_response(run, result)
                if ref:
                    details["turn_reference"] = ref
                raw = result.get("text", "")
                projection = result.get("cognitive_turn")
                text = projection["response"] if projection else raw
                status = "complete"
                if result.get("exit_requested"):
                    text = t("Session ended. Chat saved locally.", "Сессия завершена. Чат сохранён локально.")
                if not isinstance(text, str):
                    raise ValueError("Invalid response.")
                for field_name in (
                    "agent_run",
                    "work_log",
                    "notices",
                    "work_session",
                    "provider_thread",
                    "memory_suggestions",
                    "knowledge_context",
                    "auto_skills",
                ):
                    if result.get(field_name):
                        details[field_name] = result[field_name]
                if run.chat.model.provider == "mock":
                    details["local_test"] = raw
                agent_state = (result.get("agent_run") or {}).get("status")
                if agent_state in ("stopped", "cancelled", "interrupted"):
                    status = "stopped"
                if agent_state == "failed":
                    status = "failed"
            except (KeyError, TypeError, ValueError, AttributeError):
                status = "unknown"
                text = t(
                    "Could not verify the response against this request. Inspect the task before retrying.",
                    "Не удалось связать ответ с запросом. Проверьте задачу перед повтором.",
                )
        run.done = True
        run.steering = ""
        run.unsaved = (status, text, details)
        self.persist(chat, run.turn)

    def persist(self, chat, turn):
        run = self.running.get(chat)
        if not run or not run.unsaved or run.turn != turn:
            return
        status, text, details = run.unsaved
        try:
            ok = self.store.finish(chat, turn, status, text, detail=details, unread=not self.visible(chat))
        except (sqlite3.Error, OSError, ValueError):
            ok = False
        if not ok:
            run.text = text
            self.changed.emit(chat)
            self.warning.emit(
                chat,
                t(
                    "Couldn’t save the result. It remains in this window.",
                    "Не удалось сохранить результат. Он остался в этом окне.",
                ),
            )
            return
        run.unsaved = None
        del self.running[chat]
        if status == "complete" and any(run.selected.values()):
            from windows.shelf import remember

            remember(self, turn)
        self.changed.emit(chat)
        self.completed.emit(chat, run.turn, status)

    def close(self):
        self.finished = True
        self.pulse.stop()
        self.renewals.close()
        for pipe in list(self.bridges.values()) + list(self.services.values()):
            pipe.shutdown()
        self.bridges.clear()
        self.services.clear()
