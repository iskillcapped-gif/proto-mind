"""Every suggestion is an exact excerpt of a completed project request."""

import json
from pathlib import Path

from shiboken6 import isValid

from proto_mind.native_memory_suggestions import (
    SCHEMA,
    candidate_id,
    explicit_statements,
    parse_request,
    text_hash,
)
from windows.design import MINT, SOFT, Sheet, box, button, text, warn
from windows.language import t


def pending(store, chat, row, report):
    if (
        row["role"] != "assistant"
        or row["status"] != "complete"
        or not chat.workspace
        or not store.get("memory_suggestions", False)
        or not isinstance(report, dict)
        or report.get("schema") != SCHEMA
        or report.get("state") != "suggested"
        or report.get("automatic_save") is not False
    ):
        return []
    source = report.get("source", {})
    if (
        source.get("run_id") != row["turn"]
        or source.get("conversation_id") != chat.id
        or source.get("workspace", {}).get("path") != chat.workspace
    ):
        return []
    ignored = store.get("suggestions.dismissed." + row["turn"], [])
    return [
        c
        for c in report.get("candidates", [])
        if isinstance(c, dict) and c.get("id") and c["id"] not in ignored
    ]


def request(store, key, turn, candidate):
    error = t("This suggestion can no longer be verified.", "Не удалось подтвердить источник предложения.")
    chat = store.chat(key)
    store.verify_project(chat.project)
    row = store.db.execute(
        "SELECT * FROM turns WHERE id=? AND chat=? AND status='complete'", (turn, key)
    ).fetchone()
    user = store.db.execute(
        """SELECT text FROM messages WHERE chat=? AND turn=? AND role='user'
                               ORDER BY seq LIMIT 1""",
        (key, turn),
    ).fetchone()
    if not row or not user or json.loads(row["model"])["provider"] != "codex":
        raise ValueError(error)
    report = json.loads(row["detail"]).get("memory_suggestions")
    if candidate not in pending(store, chat, dict(role="assistant", status="complete", turn=turn), report):
        raise ValueError(error)
    source = report["source"]
    prompt = user["text"]
    match = {k: v for k, v in candidate.items() if k != "id"}
    if (
        match not in explicit_statements(prompt)
        or text_hash(prompt) != source.get("input_sha256")
        or len(prompt) != source["input_chars"]
        or candidate_id(
            turn, source["input_sha256"], match["kind"], match["start"], match["end"], match["content_sha256"]
        )
        != candidate["id"]
    ):
        raise ValueError(error)
    params = dict(
        conversation_id=key,
        workspace_root=chat.workspace,
        text=prompt,
        candidate_id=candidate["id"],
        run=dict(run_id=turn, fingerprint=source["fingerprint"]),
    )
    parse_request("memory_suggestion_preview", params)
    return params, prompt[match["start"] : match["end"]]


def review(parent, host, key, turn, candidate):
    from windows.knowledge import kinds

    try:
        params, quote = request(host.store, key, turn, candidate)
    except (ValueError, KeyError, OSError) as exc:
        warn(parent, str(exc))
        return
    d = Sheet(parent, t("Remember this?", "Запомнить?"), 490, 270)
    d.body.addWidget(
        text(kinds()[candidate["kind"]] + "  ·  " + Path(params["workspace_root"]).name, 13, MINT, True, True)
    )
    d.body.addWidget(text(quote, 15, wrap=True))
    d.body.addWidget(
        text(
            t(
                "From your message. This note stays in the project until you change it.",
                "Цитата из вашего сообщения. Заметку можно изменить в памяти проекта.",
            ),
            13,
            SOFT,
            wrap=True,
        )
    )
    controls = box(row=True, gap=9)
    d.body.addLayout(controls)

    def dismissed():
        name = "suggestions.dismissed." + turn
        values = host.store.get(name, [])
        if candidate["id"] not in values:
            host.store.set(name, values + [candidate["id"]])
        if isValid(d):
            d.accept()
        host.chat_changed(key)

    later = t("Dismiss", "Пропустить")
    controls.addWidget(button("close", later, dismissed, label=" " + later))
    controls.addStretch()

    def preview(data, error):
        if not isValid(d) or not d.isVisible():
            return
        note = (data or {}).get("note_preview", {})
        body = note.get("body", {})
        if (
            error
            or data.get("candidate") != candidate
            or body.get("content") != quote
            or body.get("kind") != candidate["kind"]
            or not note.get("preview_fingerprint")
            or not note.get("confirmation_token")
        ):
            warn(d, (error or {}).get("message") or t("No matching note to save.", "Нет подходящей заметки."))
            d.reject()
            return

        def save():
            try:
                if request(host.store, key, turn, candidate) != (params, quote):
                    raise ValueError(t("The message has changed.", "Сообщение изменилось."))
            except (ValueError, KeyError, OSError) as exc:
                warn(d, str(exc))
                return
            d.setEnabled(False)

            def done(result, error):
                if host.closing:
                    return
                if error:
                    if isValid(d):
                        d.reject()
                    warn(
                        host,
                        t(
                            "Check project memory before trying again.",
                            "Проверьте память проекта перед повтором.",
                        ),
                    )
                    return
                dismissed()
                host.toast(t("Saved in project memory", "Сохранено в памяти проекта"), host)

            host.tasks.service(
                "memory_suggestion_save",
                dict(
                    params,
                    acknowledge_operator_note=True,
                    preview_fingerprint=note["preview_fingerprint"],
                    confirmation_token=note["confirmation_token"],
                ),
                done,
            )

        label = t("Save note", "Сохранить")
        controls.addWidget(button("", label, save, label=label, style="primary"))
        d.adjustSize()

    d.show()
    host.tasks.service("memory_suggestion_preview", params, preview)


def add_button(host, parent, chat, row, report, layout):
    pending_items = pending(host.store, chat, row, report)
    if not pending_items:
        return
    title = t("Remember…", "Запомнить…")
    first = pending_items[0]
    layout.addWidget(
        button(
            "memory",
            title,
            lambda: review(parent, host, chat.id, row["turn"], first),
            label="" if parent.width() < 530 else " " + title,
            style="compact",
            size=27,
            pixels=15,
            color=MINT,
        )
    )
