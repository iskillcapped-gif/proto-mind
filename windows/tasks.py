"""Capture the owner before calling the bridge. Never route work through focus."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field, replace
from hashlib import sha256
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION, PROJECT_CONFIRMATION
from proto_mind.native_bridge import MAX_INPUT_CHARS, describe_input
from proto_mind.native_claude_sessions import BOOTSTRAP_MESSAGES
from proto_mind.project_recall_search import HYBRID
from windows import video_files
from windows.action_preview import Observation
from windows.chat_activity import live_log, send_position
from windows.bridge import Bridge
from windows.credentials import Credentials
from windows.language import t
from windows.storage import DATABASE_ERRORS, Chat, Store, encode
from windows.task_flow import TaskFlow, exhausted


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
    stopped_before_dispatch: bool = False
    consumes_draft: bool = False
    stopping: bool = False
    done: bool = False
    unsaved: tuple | None = None
    log: list = field(default_factory=list)
    update_positions: dict = field(default_factory=dict)
    handled_tools: set = field(default_factory=set, repr=False)
    messenger_turn: object | None = field(default=None, repr=False)
    operator_updates: list = field(default_factory=list, repr=False)
    initial_reply: bool = False
    clarified: bool = False
    reply_references: set = field(default_factory=set, repr=False)
    ancestors: tuple = ()
    pane: int = 0
    media: dict | None = None
    video_ref: dict | None = field(default=None, repr=False)
    video_stop: threading.Event | None = field(default=None, repr=False)
    video_status: str = ""
    prompt: str = ""
    selected: dict = field(default_factory=dict)
    screen: bool = False
    control: bool = False
    remote_messenger_access: object | None = field(default=None, repr=False)
    restricted: bool = False
    preview: Observation | None = field(default=None, repr=False)
    flow: dict = field(default_factory=dict, repr=False)
    scope: tuple = ()
    project: bool = False
    branch: bool = False
    sender: str = ""
    goal: dict | None = None

    @property
    def mode(self):
        return "project" if self.project else "full_access" if self.chat.full else "chat"


def check_response(run, data):
    """Verify the original provider response before selecting the readable projection."""
    from proto_mind.native_turn_lineage import build_turn_reference

    if data.get("conversation_id") != run.chat.id:
        raise ValueError("Mismatched conversation.")
    if run.video_stop is not None and (not run.video_ref or data.get("operator") or run.chat.model.provider != "codex"):
        raise ValueError("Missing video turn.")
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
        or ref["mode"] != run.mode
    ):
        raise ValueError("The reply targets another task or provider.")
    if data.get("show_me") != (run.video_ref or run.media):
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
    videoProgress = Signal(str, str, int, int)
    started = Signal(str)
    changed = Signal(str)
    previewChanged = Signal(str)
    completed = Signal(str, str, str)
    warning = Signal(str, str)
    tool = Signal(object, object)  # Preserve the exact bridge frame, including filesystem IDs.

    def __init__(self, store: Store, parent=None, factory=Bridge):
        super().__init__(parent)
        self.store = store
        self.videoProgress.connect(self._video_progress)
        self.importing_videos = {}
        self.finished = False
        self.vault = Credentials(store.profile.secrets)
        self.running: dict[str, Execution] = {}
        self.duck_active = lambda: False
        self.web_sessions = {}  # Per chat + model, never part of history, exports or automation.
        self.bridges = {}
        self.services = {}
        self.factory = factory
        from windows.renewal import Renewals

        self.flow = TaskFlow(self)
        self.renewals = Renewals(self)
        self.visible = lambda key: False
        self.last_usage = {}
        # Only already fetched choices. Opening the home panel must never launch a CLI.
        self.catalogs = {}
        self._catalog_version = {}
        self.dirty = set()
        self.pulse = QTimer(self, interval=60)
        self.pulse.timeout.connect(self.flush)
        self.pulse.start()

    @property
    def busy(self):
        return bool(self.running or any(b.pending for b in self.bridges.values()))

    def flush(self):
        now = time.monotonic()
        for run in list(self.running.values()):
            if run.preview and now - run.preview.updated >= 45:
                self.show_preview(run, None)
        changed, self.dirty = self.dirty, set()
        for chat in changed:
            self.changed.emit(chat)

    def show_preview(self, run, item):
        key = run.chat.id
        if self.running.get(key) is not run or (item is not None and (run.stopping or run.done or self.finished)):
            return
        if item is run.preview:
            return
        run.preview = item
        self.previewChanged.emit(key)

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

    def forget_models(self, provider, account):
        self.catalogs.pop((provider, account), None)
        self._catalog_version.pop((provider, account), None)

    def service(self, method, params, callback, *, account=""):
        provider = {"models": "codex", "claude_metadata": "claude", "ollama_status": "ollama"}.get(method)
        ready = callback
        if provider:
            key = (provider, account if provider == "codex" else "")
            version = self._catalog_version[key] = object()

            def remember(data, error):
                if self._catalog_version.get(key) is version:
                    valid = isinstance(data, dict) and not error and data.get("connected") is not False
                    rows = data.get("models") if valid else []
                    names = (x.get("id") if isinstance(x, dict) else x for x in (rows if isinstance(rows, list) else ()))
                    self.catalogs[key] = tuple(dict.fromkeys(
                        x for x in names if isinstance(x, str) and 0 < len(x) <= 160 and x.isprintable() and "@" not in x
                    ))[:24]
                callback(data, error)

            ready = remember
        try:
            return self._bridge(account, account, True).request(method, params, ready)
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
        if ms.provider == "acp" and is_cloud:
            from windows.external_agents import approved
            params["acp_program"] = approved(self, ms.connection)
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
        if ms.provider in ("codex", "claude", "api", "ollama", "acp") and not text.startswith("/"):
            from windows.memory_sources import memory_archive
            mode = self.store.get("learning_mode", "review")
            params.update(
                learning_mode=mode,
                memory_archive=memory_archive(self.store, chat),
                learning_enabled=bool(self.store.get("memory_suggestions", True)),
                auto_project_recall=bool(self.store.get("recall", mode == "automatic")),
                project_recall_algorithm=HYBRID,
                auto_skills=bool(self.store.get("skills", mode == "automatic")),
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
        from_paired_device=False,
        queued=None,
        delegated_by="",
        local_reply=False,
    ):
        stored = self.store.chat(key)
        if local_reply and (not preserve or ancestors or chat_only or authorized or delegated_by
                            or one_turn_access or from_paired_device or media or queued or text.strip().startswith("/")):
            raise ValueError("Invalid local question reply.")
        if not preserve and key in self.importing_videos:
            raise ValueError(t("Wait for video import to finish.", "Дождитесь добавления видео."))
        attached = [] if preserve else stored.attachments
        videos = video_files.specs(attached)
        regular = [item for item in attached if item["kind"] != "videos"]
        if videos:
            video_files.plan(videos)
            if (stored.model.provider != "codex" or media or authorized or delegated_by or ancestors or
                    text.strip().startswith("/") or self.store.get("branch." + key)):
                raise ValueError(t("Send videos in a regular Codex message outside a branch operation.",
                                   "Отправьте видео в обычном сообщении Codex после создания ветки."))
        if self.store.get("detached." + key):
            raise ValueError(t("The previous profile was removed. Choose a model to resume this chat.",
                               "Профиль удалён. Чтобы продолжить этот чат, выберите модель."))
        if chat_only and one_turn_access:
            raise ValueError("Conflicting access modes.")
        chat = replace(stored, full=one_turn_access) if one_turn_access or chat_only else stored
        if key in ancestors or len(ancestors) > 4:
            raise ValueError(t("Recursive delegation stopped.", "Рекурсивная передача остановлена."))
        if key in self.running or key in self.flow.maintenance:
            raise ValueError(t("This chat is busy.", "В этом чате уже идёт задача."))
        text = text.strip()
        plan = self.store.get("plan." + key) if use_plan and not text.startswith("/") and not preserve else {}
        if plan:
            criteria = plan.get("criteria", [])
        params = self._params(
            chat,
            text,
            approved=approved,
            attachments=regular,
            media=media,
            criteria=criteria,
        )
        if ("api_connection" in params and not (chat_only or ancestors or delegated_by or (preserve and not local_reply) or queued or authorized)
                and self.web_sessions.get(chat.id) == chat.model):
            params["api_web"] = True
        if chat_only:
            params.pop("api_workspace_tools", None)
        if ancestors or delegated_by or (preserve and not local_reply and not media and not queued):
            params["delegated_input"] = True
            params["learning_enabled"] = False
        if (
            chat.model.provider == "codex"
            and chat.workspace
            and not preserve
            and not media
            and not text.startswith("/")
            and not self.store.get("learning_mode") and self.store.get("memory_suggestions", False)
        ):
            params["memory_suggestions"] = True
        if plan and plan.get("continuation"):
            params["continuation"] = plan["continuation"]
        if expected_claude_account:
            if chat.model.provider != "claude" or not preserve or media or text.startswith("/"):
                raise ValueError("Invalid continuation target.")
            params["expected_claude_account"] = expected_claude_account
        if not queued:
            self.flow.pause(key)
        elif not self.flow.armed(chat) or not preserve or chat != stored or media or ancestors or chat_only:
            raise ValueError("Queue permissions changed.")
        project = (self.flow.mode(chat) == "project" and not (chat_only or ancestors or authorized or text.startswith("/"))
                   and (not preserve or local_reply or queued is not None))
        if project:
            if media:
                raise ValueError(t("Switch to chat for media.", "Для медиа выберите режим чата."))
            params.pop("workspace_tools_version", None)
        mode = "project" if project else "full_access" if chat.full else "chat"
        from windows.home import has_control
        home = (has_control(self.store, chat) and not
                (project or chat_only or ancestors or delegated_by or text.startswith("/") or self.store.get("branch." + key)))
        paired = (home and from_paired_device and preserve and not (media or queued or one_turn_access)
                  and stored.full and chat.model.provider in ("codex", "claude")
                  and authorized is not None and authorized())
        control = home and (not preserve or local_reply or queued is not None or paired)
        initial_reply = bool(local_reply or (queued and queued.get("reply"))
                             or (not preserve and self.store.get("reply_draft." + key, False)))
        if control and not initial_reply and not preserve and stored.has_messages:
            from windows.clarifications import current_questions
            initial_reply = bool(current_questions(self.store, stored, None))
        if paired:
            # Keep the desktop draft and learning policy. This command came
            # directly from the operator, not another agent or automation.
            params.pop("delegated_input", None)
            params["pm_paired_messengers"] = True
        if (self.duck_active() and key == self.store.home_id() and not chat.workspace
                and not delegated_by and not ancestors and not text.startswith("/")):
            params["duck_companion"] = True
        if control:
            params["pm_control"] = True
        if delegated_by and chat.model.provider == "codex":
            params["external_source"] = delegated_by
        if chat.model.provider == "claude":
            params["queue_owner"] = True
        if queued and (proof := self.flow.leases[key][1]) and chat.model.provider in ("codex", "claude"):
            params[f"expected_{chat.model.provider}_account"] = proof
        branch = self.store.get("branch." + key)
        if branch:
            if (chat.model.provider != "codex" or chat.model.account != branch["account"] or
                    mode != branch["ref"]["mode"] or text.startswith("/") or delegated_by or chat_only or media):
                raise ValueError(t("Use the source Codex account and access mode, or cancel the branch.",
                                   "Выберите исходный аккаунт Codex и режим доступа или отмените ветку."))
            params["branch_from"] = branch["ref"]
        goal = self.flow.goal(chat)
        if (goal and not goal["paused"] and not exhausted(goal) and mode == goal["ref"]["mode"]
                and not (text.startswith("/") or delegated_by or chat_only or ancestors)):
            params["session_goal"] = goal["objective"]
            params["session_goal_run_id"] = goal["ref"]["run_id"]
        else:
            goal = None
        pipe = self._bridge(key, chat.model.account)
        if pipe.pending:
            raise ValueError(
                t("Wait for the previous action to finish.", "Дождитесь завершения предыдущего действия.")
            )
        turn = self.store.begin(stored, text, preserve=preserve, full=chat.full, consume_plan=plan,
                                mode=mode if chat.model.provider == "codex" and not text.startswith("/") else "",
                                queued=queued, branch=branch, sender=delegated_by)
        execution = self.running[key] = Execution(
            chat,
            turn,
            pipe,
            ancestors=ancestors,
            project=project, scope=self.flow.scope(stored), branch=bool(branch), goal=goal, sender=delegated_by,
            media=media,
            screen=params.get("windows_screen_tools", False),
            control=bool(control),
            initial_reply=initial_reply,
            remote_messenger_access=authorized if paired else None,
            restricted=bool(control and not chat.full and not params.get("api_workspace_tools")),
            prompt=text,
            consumes_draft=not preserve,
            selected=specs(regular),
            video_stop=threading.Event() if videos else None,
            video_status=t("Checking video support", "Проверяю поддержку видео") if videos else "",
        )
        params["run_id"] = turn
        self.started.emit(key)

        def dispatch(grant=None, error=None):
            if self.finished or self.running.get(key) is not execution or execution.done or execution.sent:
                return
            if error or execution.stopping:
                self._finish(
                    execution,
                    None,
                    error or {"message": t("Cancelled before send.", "Отменено до отправки.")},
                )
                return
            try:
                if not current():
                    raise ValueError(t("Chat or access changed before sending.", "Чат или доступ изменились до отправки."))
                if authorized is not None and not authorized():
                    self._finish(
                        execution,
                        None,
                        dict(message=t("Remote access changed.", "Удалённый доступ изменился.")),
                    )
                    return
                if (chat.full or project) and not text.startswith("/"):
                    if not isinstance(grant, dict) or not isinstance(grant.get("token"), str) or not grant["token"]:
                        raise ValueError(t("Access could not be confirmed.", "Не удалось подтвердить доступ."))
                    params.update(access_mode=mode, access_token=grant["token"])
                execution.sent = True
                pipe.request(
                    "process", params, lambda data, err: self._finish(execution, data, err), key=turn
                )
            except Exception as exc:
                self._finish(execution, None, {"message": str(exc), "unknown": execution.sent})

        def current():
            now = self.store.chat(key)
            return not self.finished and not now.archived and self.flow.scope(now) == execution.scope

        def authorize():
            if execution.stopping or self.finished or self.running.get(key) is not execution:
                if not self.finished:
                    dispatch()
                return
            if (chat.full or project) and not text.startswith("/"):
                grant = dict(
                    conversation_id=key,
                    mode=mode,
                    confirmation=PROJECT_CONFIRMATION if project else FULL_ACCESS_CONFIRMATION,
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

        if videos:
            from windows.design import Background

            profile = self.store.profile

            def ready(ref, error):
                if self.finished or self.running.get(key) is not execution or execution.done:
                    video_files.cleanup(profile.state, ref)
                    return
                execution.video_ref = ref
                if error or not current() or execution.stopping:
                    dispatch(error={"message": error or t("Stopped before sending video.",
                                                          "Остановлено до отправки видео.")})
                    return
                params["show_me"] = ref
                execution.video_status = t("Sending video to Codex", "Передаю видео в Codex")
                self.changed.emit(key)
                authorize()

            def checked(data, error):
                if self.finished or self.running.get(key) is not execution:
                    return
                if execution.stopping or error or not current():
                    dispatch(error=error or dict(message=t("Stopped before sending video.", "Остановлено до отправки видео.")))
                    return
                models = (data or {}).get("models", [])
                name = chat.model.model
                selected = next((item for item in models if (item["id"] == name if name else item.get("default"))), {})
                inputs = selected.get("input_modalities", [])
                if "image" not in inputs:
                    dispatch(error=dict(message=t("Choose a Codex model with image input.",
                                                  "Выберите модель Codex с поддержкой изображений.")))
                    return
                if "audio" not in inputs and any(v["sound"] for v in videos):
                    dispatch(error=dict(message=t("Mute the videos or select a model with audio input.",
                                                  "Отключите звук у видео или выберите модель с поддержкой звука.")))
                    return
                execution.video_status = t("Checking video files", "Проверяю видеофайлы")
                self.changed.emit(key)
                Background(self, lambda: video_files.prepare(
                    videos, profile.state, profile.root, key, mode, execution.video_stop,
                    lambda i, n: self.videoProgress.emit(key, turn, i, n)), ready)

            self.service("models", {}, checked, account=chat.model.account)
        else:
            authorize()
        return turn

    def _video_progress(self, key, turn, part, total):
        run = self.running.get(key)
        if run and run.turn == turn and not (run.stopping or run.done or run.sent):
            run.video_status = t("Preparing video", "Готовлю видео") + f" · {part}/{total}"
            self.changed.emit(key)

    def _event(self, key, e):
        run = self.running.get(key)
        if not run or run.turn != e.get("request_id") or run.done:
            return
        name = e.get("event")
        if name == "computer_preview":
            # Mac helper side channel. Windows displays only locally approved frames.
            return
        if name == "video_progress":
            index, count = e.get("index"), e.get("count")
            if (run.video_ref and e.get("conversation_id") == key and type(index) is int
                    and count == run.video_ref["requests"] and 1 <= index <= count):
                title = (t("Combining findings", "Собираю общий ответ") if index == count and count > 1
                         else t("Analyzing video", "Разбираю видео"))
                run.video_status = f"{title} · {index}/{count}"
        elif name == "queue_owner" or name and name.startswith("codex_"):
            self.flow.event(run, e)
        elif name == "answer_delta":
            run.text += str(e.get("delta", ""))
        elif name == "answer_reset":
            run.text = ""
        elif name == "steering_ready" and e.get("conversation_id") == key:
            run.steering = e.get("token") or ""
        elif name == "workspace_tool":
            call_id = e.get("call_id")
            if not isinstance(call_id, str) or not 0 < len(call_id) <= 256 or call_id in run.handled_tools:
                return
            run.handled_tools.add(call_id)
            if (
                not run.stopping
                and e.get("conversation_id") == key
                and e.get("expires_at", 0) > time.time()
                and (run.chat.full or run.chat.model.provider == "api" or run.control)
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
        self.flow.pause(key)
        run.stopping = True
        if run.video_stop is not None:
            run.video_stop.set()
        self.show_preview(run, None)
        self.changed.emit(key)
        if not run.sent:
            # Grants, model discovery and media preparation may finish later.
            # Their callbacks check the original execution before dispatch.
            self._finish(run, None, {"message": "Cancelled before send."})
        else:

            def reported(data, error):
                if self.running.get(key) is not run or run.done:
                    return
                if not error and isinstance(data, dict) and data.get("cancel_requested") is True:
                    run.steering = ""
                else:
                    run.stopping = False
                    reason = error if isinstance(error, dict) else data if isinstance(data, dict) else {}
                    self.warning.emit(key, reason.get("message") or reason.get("notice") or
                                      t("Stop was not confirmed.", "Остановка не подтверждена."))
                    self.changed.emit(key)

            try:
                run.pipe.request("cancel", {"request_id": run.turn}, reported)
            except (RuntimeError, ValueError, OSError):
                reported(None, None)

    def steer(self, key, text, *, preserve=False, paired_authorization=None, local_reply=False):
        run = self.running.get(key)
        if not run or run.stopping or run.done or not run.steering or run.pending:
            raise ValueError(
                t(
                    "Wait until this model accepts a correction. Your draft is saved.",
                    "Модель пока не принимает уточнения. Черновик сохранён.",
                )
            )
        if not isinstance(text, str) or not text.strip() or len(text) > 20_000 or "\0" in text:
            raise ValueError(t("Enter a correction up to 20,000 characters.", "Уточнение должно содержать от 1 до 20 000 символов."))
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
        if run.control and not preserve:
            from windows.clarifications import current_questions
            local_reply = bool(self.store.get("reply_draft." + key, False)
                               or current_questions(self.store, chat, run))
        seq = self.store.steer(key, run.turn, text, preserve=preserve, attachments=chat.attachments)
        if run.control and local_reply:
            run.clarified = True
        run.update_positions[str(seq)] = send_position(run)
        run.pending = seq

        def receipt(data, error):
            if run.pending != seq or self.finished:
                return
            run.pending = 0
            ok = (
                not error and isinstance(data, dict)
                and data.get("schema") == "proto_mind.task_update.v1"
                and data.get("request_id") == run.turn
                and data.get("conversation_id") == key
                and data.get("message_id") == payload["message_id"]
                and data.get("text_sha256") == sha256(text.encode()).hexdigest()
                and data.get("attachments") == payload.get("attachments")
                and data.get("status") == "accepted"
            )
            try:
                self.store.delivered(seq, ok)
            except DATABASE_ERRORS:
                # The bridge already received this request. A failed local
                # receipt write must never turn into an automatic resend.
                try:
                    self.store.delivered(seq, False)
                except DATABASE_ERRORS:
                    self.store.uncertain_updates.add((run.turn, seq))
                self.flow.update_settled(run, False)
                self.changed.emit(key)
                self.warning.emit(key, t("Could not save delivery status. Check the chat before retrying.",
                                         "Не удалось сохранить статус доставки. Перед повтором проверьте чат."))
                return
            # A late receipt can finish its own history row, never touch a
            # subsequent turn's draft, grants or attachment selection.
            self.flow.update_settled(run, ok)
            if self.running.get(key) is not run or run.done or run.stopping:
                self.changed.emit(key)
                return
            if not ok:
                self.warning.emit(
                    key,
                    t(
                        "Delivery not confirmed. Check the conversation before retrying.",
                        "Доставка не подтверждена. Перед повтором проверьте чат.",
                    ),
                )
            else:
                if run.control and local_reply:
                    run.reply_references.add(text[:512])
                elif run.control and (not preserve or (run.chat.full and paired_authorization is not None)):
                    run.operator_updates.append((text, paired_authorization))
                if not preserve and chat.attachments and self.store.chat(key).attachments == chat.attachments:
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
        self.show_preview(run, None)
        video_files.cleanup(self.store.profile.state, run.video_ref)
        details = {}
        if run.chat.model.provider == "codex" and not run.prompt.startswith("/"):
            details["access_mode"] = run.mode
            if usage := run.flow.get("usage"):
                details["codex_context"] = usage
            if applied := run.flow.get("applied"):
                details["temporary_selection"] = applied
        if run.sender:
            details["sender"] = run.sender
        if error:
            status = "unknown" if error.get("unknown") else "failed"
            text = error.get("message") or t("Check this turn.", "Проверьте этот ход.")
            if run.chat.model.provider == "acp" and text.startswith("ACP: "):
                from windows.external_agents import explanation
                text = explanation(text[5:]) + t(" No automatic retry.", " Автоповтора не было.")
            if error.get("cancelled") is True and not error.get("unknown"):
                status = "stopped"
                run.stopped_before_dispatch = error.get("before_dispatch") is True
            if (run.stopping and not run.sent) or run.stopped_before_dispatch:
                status = "stopped"
                text = (t("Stopped before sending video.", "Остановлено до отправки видео.")
                        if run.video_stop is not None else t("Stopped before sending the main request.", "Остановлено до отправки основного запроса."))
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
                if ref and text != raw:
                    details["display_sha256"] = sha256(text.encode()).hexdigest()
                for field_name in (
                    "agent_run",
                    "work_log",
                    "notices",
                    "work_session",
                    "provider_thread",
                    "memory_suggestions",
                    "learning",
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
        if run.update_positions:
            details["update_positions"] = dict(run.update_positions)
            if "work_log" not in details and (progress := live_log(run)):
                details["work_log"] = progress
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
            ok = self.store.finish(chat, turn, status, text, detail=details, unread=not self.visible(chat),
                                   goal=self.flow.goal_progress(run),
                                   restore_reply=run.initial_reply,
                                   restore=run.chat if run.consumes_draft and (not run.sent or run.stopped_before_dispatch or run.video_stop is not None)
                                   and self.flow.scope(self.store.chat(chat)) == run.scope else None,
                                   branched=run.branch and (bool(run.flow.get("features")) or status=="complete"))
        except (*DATABASE_ERRORS, OSError, ValueError):
            ok = False
        if not ok:
            self.flow.pause(chat)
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
        self.flow.advance(run, status == "complete")
        self.changed.emit(chat)
        self.completed.emit(chat, run.turn, status)

    def close(self):
        self.finished = True
        for stop in self.importing_videos.values():
            stop.set()
        for run in list(self.running.values()):
            if run.video_stop is not None:
                run.video_stop.set()
            video_files.cleanup(self.store.profile.state, run.video_ref)
            self.show_preview(run, None)
        self.pulse.stop()
        self.renewals.close()
        for pipe in list(self.bridges.values()) + list(self.services.values()):
            pipe.shutdown()
        self.bridges.clear()
        self.services.clear()
