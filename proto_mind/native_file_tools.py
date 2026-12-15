"""Local, read-only project search and comparisons for open previews on both desktops."""

from __future__ import annotations

from collections import deque
import difflib
import time
import unicodedata

from proto_mind.native_workspace import MAX_PREVIEW_CHARS


def _fold(text):
    return unicodedata.normalize("NFC", text).casefold()


def fuzzy_rank(needle, title):
    """Lower is better. Exact, prefix, substring, then a tight ordered subsequence."""
    q, s = _fold(needle), _fold(title)
    if q == s:
        return 0, 0, len(s)
    start = s.find(q)
    if start >= 0:
        return 1 if not start else 2, start, len(s)
    index = -1
    first = -1
    for c in q:
        index = s.find(c, index + 1)
        if index == -1:
            return None
        if first == -1:
            first = index
    return 3, 2 * (index - first - len(q) + 1) + first, len(s)


def search(reader, path, query):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 160 or "\0" in query:
        raise ValueError("Enter a filename of up to 160 characters.")
    query = query.strip()
    # Reuse the normal directory reader, including its symlink, protected-root
    # and extension checks. Do not send filenames or queries to the model.
    pending = deque([path])
    rows = []
    started = time.monotonic()
    count, partial = 0, False
    while pending and count < 500 and time.monotonic() - started < 0.8:
        folder = pending.popleft()
        try:
            page = reader.list_directory(folder)
        except (OSError, ValueError):
            if not count:
                raise
            partial = True
            continue
        count += 1
        partial |= page["partial"]
        for entry in page["entries"]:
            relative = entry["path"]
            if entry["directory"]:
                if len(pending) < 1024 and len(relative) <= 4000:
                    pending.append(relative)
                else:
                    partial = True
            rank = fuzzy_rank(query, relative if "/" in query else entry["name"])
            if rank is not None:
                rows.append((rank, relative.count("/"), _fold(relative), entry))
        if len(rows) > 1000:
            partial = True
            rows.sort(key=lambda row: row[:3])
            del rows[200:]
    rows.sort(key=lambda row: row[:3])
    return {
        "root": str(reader.root),
        "directory": path or ".",
        "query": query,
        "read_only": True,
        "partial": partial or len(rows) > 200 or bool(pending),
        "entries": [row[3] for row in rows[:200]],
    }


def update(reader, params):
    prior = params.get("preview")
    if not isinstance(prior, str) or len(prior) > MAX_PREVIEW_CHARS:
        raise ValueError("Invalid previous file preview.")
    value = reader.read_file(params.get("path", ""))
    if value["sha256"] == params.get("sha256"):
        return {"changed": False}
    lines = difflib.unified_diff(
        prior.splitlines()[:1500],
        value["preview"].splitlines()[:1500],
        "previous",
        "current",
        n=2,
        lineterm="",
    )
    patch = "\n".join(lines)
    partial = (
        value["truncated"]
        or params.get("truncated") is True
        or len(patch) > 24000
        or max(len(prior.splitlines()), len(value["preview"].splitlines())) > 1500
    )
    return {"changed": True, "file": value, "patch": patch[:24000], "partial": partial}
