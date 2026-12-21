"""Join public work-log entries to the correction that followed them, for display only."""

from __future__ import annotations

import json

from windows.language import t


def live_log(run):
    return next((event["log"] for event in reversed(run.log) if event.get("event") == "work_log"
                 and public(event.get("log"))), {})


def public(log):
    return (isinstance(log, dict) and log.get("schema") == "proto_mind.native_work_log.v1"
            and log.get("public_only") is True and isinstance(log.get("entries"), list))


def live_items(run):
    items = {}
    for event in run.log:
        if event.get("event") == "agent_run":
            items.update((row["id"], row) for row in event["receipt"].get("items", []))
        elif event.get("event") == "agent_activity":
            item = event["item"]
            items[item["id"]] = item
    return items


def send_position(run):
    log = live_log(run)
    entries = log.get("entries", [])
    return {"log": log.get("id"), "after": entries[-1]["id"] if entries else None, "streaming": bool(run.text)}


def stream_tail(run):
    """While a previous answer streams, keep it above the most recent steers."""
    if not run or not run.text or not run.update_positions:
        return None
    current = send_position(run)
    return next((seq for seq, anchor in run.update_positions.items() if anchor == current), None)


def _caption(entry, items):
    kind = entry.get("kind")
    if kind == "commentary":
        return entry.get("text", "").strip()
    if kind == "plan":
        return next((step["step"] for step in entry.get("steps", []) if step["status"] == "inProgress"), "")
    if kind == "context_compaction":
        return t("Context compaction", "Сжатие контекста")
    if kind == "pause":
        ms = entry.get("duration_ms")
        if type(ms) is not int or ms < 0:
            return t("Codex pause", "Пауза Codex")
        seconds = (ms + 999) // 1000
        return t(f"Codex pause · up to {seconds}s", f"Пауза Codex · до {seconds} с")
    if kind == "tool":
        item = items.get(entry.get("tool_id"), {})
        label = item.get("activity") or {}
        value = t(label.get("en"), label.get("ru"))
        if isinstance(value, str) and 0 < len(value) <= 128 and len(value.splitlines()) == 1:
            return value
        kind = entry.get("tool_kind")
    return {
        "commandExecution": t("Terminal command", "Команда в терминале"),
        "webSearch": t("Web search", "Поиск в интернете"),
        "fileRead": t("File inspection", "Чтение файлов"),
        "search": t("Project search", "Поиск по проекту"),
        "fileChange": t("File edits", "Правки файлов"),
        "computerUse": t("App interaction", "Работа с приложениями"),
        "dynamicToolCall": t("Workspace action", "Действие в рабочей области"),
    }.get(kind, "")


def activity_text(log, items=None):
    if log.get("stage") == "answering":
        return t("Writing the reply", "Пишу ответ")
    entries = log.get("entries") or []
    if entries:
        entry = next((row for row in reversed(entries) if row.get("kind") == "tool"
                      and row.get("status") in ("starting", "inProgress", "running")), entries[-1])
        value = " ".join(_caption(entry, items or {}).split())
        if value:
            return value[:177] + "…" if len(value) > 180 else value
    if log.get("stage") == "connecting":
        return t("Connecting", "Подключаюсь")
    return t("Working", "В работе")


def _lines(entries, items):
    """Keep adjacent tools compact, but never group across a steer."""
    lines = []
    previous_tool = False
    for entry in entries:
        label = _caption(entry, items)
        if not label:
            continue
        tool = entry.get("kind") == "tool"
        if tool and previous_tool:
            lines[-1] = label
        else:
            lines.append(label)
        previous_tool = tool
    return lines


def _segments(positions, log, items, reply_seq=None):
    if not public(log):
        return {}
    entries = log["entries"]
    boundaries = {row["id"]: i + 1 for i, row in enumerate(entries)}
    start, segments = 0, {}
    for key, position in sorted(positions.items(), key=lambda pair: int(pair[0])):
        if position.get("log") and position["log"] != log.get("id"):
            continue
        end = max(start, boundaries.get(position.get("after"), 0))
        if (position.get("streaming") and end < len(entries)
                and entries[end]["id"].startswith("commentary:earlier-answer:")):
            end += 1
        segments[int(key)] = _lines(entries[start:end], items)
        start = end
    if reply_seq is not None and segments:
        segments[reply_seq] = _lines(entries[start:], items)
    return segments


def segments(rows, run):
    """Key by turn as well as sequence. Old, unanchored records are untouched."""
    result = {}
    if run and run.update_positions:
        live = _segments(run.update_positions, live_log(run), live_items(run))
        result.update(((run.turn, seq), lines) for seq, lines in live.items())
    for row in rows:
        if row["role"] == "user" or '"update_positions"' not in row["detail"]:
            continue
        detail = json.loads(row["detail"])
        items = {item["id"]: item for item in detail.get("agent_run", {}).get("items", [])}
        saved = _segments(detail.get("update_positions", {}), detail.get("work_log"), items, row["seq"])
        result.update(((row["turn"], seq), lines) for seq, lines in saved.items())
    return result
