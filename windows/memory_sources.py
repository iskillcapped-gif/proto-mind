"""Receipt-only view over the unlocked Windows workspace, including encrypted profiles."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json

from proto_mind.native_turn_lineage import validate_turn_reference
from proto_mind.project_archive import ROSTER_LIMIT
from windows.language import t


def memory_archive(store, chat):
    enabled = bool(chat.workspace and not chat.archived and store.get("learning_mode") == "automatic"
                   and store.get("memory_suggestions", True) and store.get("memory_archive", True))
    # The Store writes only on the UI thread. Cache IDs, never message text,
    # and drop the snapshot after either local or external database changes.
    revision = (store.db.total_changes, store.db.execute("PRAGMA data_version").fetchone()[0],
                chat.project, chat.model.account)
    cached = getattr(store, "_memory_receipts", None)
    if cached and cached[0] == revision:
        return {"enabled": enabled, "runs": [list(item) for item in cached[1]]}
    rows = store.db.execute("""
        WITH inputs AS (
            SELECT turn, min(CASE WHEN role='user' THEN seq END) AS first,
                   max(CASE WHEN role='assistant' THEN seq END) AS reply
            FROM messages WHERE pending=0 GROUP BY turn
        ), recent AS (
            SELECT t.id, t.chat, coalesce(c.project,'') AS project, inputs.first, inputs.reply
            FROM inputs JOIN turns t ON t.id=inputs.turn JOIN chats c ON t.chat=c.id
            WHERE t.status='complete' AND NOT c.archived AND json_valid(t.detail) AND inputs.first < inputs.reply
              AND (c.project IS NULL) = (? = '')
              AND coalesce(json_extract(c.model,'$.account'),'')=?
              AND coalesce(json_extract(t.model,'$.account'),'')=?
            ORDER BY (coalesce(c.project,'')=?) DESC, t.start DESC, t.id LIMIT ?
        )
        SELECT r.id, r.chat, m.text, json_extract(t.detail,'$.turn_reference'), r.project,
               a.text, json_extract(t.detail,'$.display_sha256')
        FROM recent r JOIN turns t ON t.id=r.id
        JOIN messages m ON m.seq=r.first AND m.chat=r.chat
        JOIN messages a ON a.seq=r.reply AND a.chat=r.chat
    """, (chat.project, chat.model.account, chat.model.account, chat.project, ROSTER_LIMIT))
    permitted = []
    for turn, key, prompt, raw, project, answer, projection in rows:
        if not raw:
            continue
        try:
            ref = validate_turn_reference(json.loads(raw))
        except (TypeError, ValueError):
            continue
        if (ref["conversation_id"] == key and ref["source_message_id"] == ref["run_id"] == turn
                and ref["input_sha256"] == sha256(prompt.encode()).hexdigest()
                and (projection or ref["response_sha256"]) == sha256(answer.encode()).hexdigest()):
            item = [key, turn, ref["turn_receipt_hash"]]
            if project != chat.project:
                item.append(False)
            permitted.append(item)
    store._memory_receipts = revision, tuple(tuple(item) for item in permitted)
    return {"enabled": enabled, "runs": permitted}


def destination(store, owner, source):
    """Never open an archived chat implicitly, or jump to a later steering message."""
    key, turn = source.get("conversation_id"), source.get("run_id")
    if not key or not turn:
        return None
    try:
        current = store.chat(owner.id)
        chat = store.chat(key)
        if (current.model.account != owner.model.account or current.project != owner.project or chat.archived
                or chat.model.account != owner.model.account):
            return None
        proof = store.db.execute("""SELECT json_extract(detail,'$.turn_reference'),model,
                                           json_extract(detail,'$.display_sha256') FROM turns
                                    WHERE id=? AND chat=? AND status='complete'""", (turn, key)).fetchone()
        if not proof or json.loads(proof[1]).get("account", "") != owner.model.account:
            return None
        ref = validate_turn_reference(json.loads(proof[0]))
        rows = store.db.execute("""SELECT seq,role,text FROM messages WHERE chat=? AND turn=? AND pending=0
                                 ORDER BY seq""", (key, turn)).fetchall()
        if (len(rows) < 2 or rows[0][1] != "user" or rows[-1][1] != "assistant"
                or ref["source_message_id"] != turn or ref["run_id"] != turn or ref["conversation_id"] != key
                or ref["input_sha256"] != source.get("input_sha256")
                or ref["input_sha256"] != sha256(rows[0][2].encode()).hexdigest()
                or (proof[2] or ref["response_sha256"]) != sha256(rows[-1][2].encode()).hexdigest()):
            return None
        return key, rows[0 if source.get("verification") == "captured_statement" else -1][0]
    except (TypeError, KeyError, ValueError):
        return None


def date_text(row):
    try:
        return datetime.fromisoformat(row["saved_at"]).astimezone().strftime("%d.%m.%Y · %H:%M")
    except (ValueError, TypeError, KeyError):
        return ""


def temporal_label(item):
    return {"exception": t("One-off exception", "Разовое исключение"),
            "previous": t("Earlier version", "Прежняя версия"),
            "ambiguous": t("Unresolved choice", "Есть расхождение"),
            "historical": t("Conversation excerpt", "Фрагмент разговора")}.get(item.get("temporal"), "")


def connection_label(source):
    return {"local_models": t("Consider the device when choosing a local model. Compatibility is unverified.",
                              "При выборе локальной модели стоит учесть устройство. Совместимость не проверена."),
            "checked_context": t("This check may apply here.", "Результат проверки может быть применим и здесь."),
            "constraint": t("This constraint may have shaped the decision.", "Это условие могло повлиять на решение."),
            "rationale": t("These notes may explain the same choice.", "Записи могут объяснять один выбор.")
            }.get(source.get("connection"), "")
