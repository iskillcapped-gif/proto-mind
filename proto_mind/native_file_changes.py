"""Bounded file-change display metadata, computed before output preview truncation."""
from __future__ import annotations

import os
import re

MAX_FILE_CHANGES = 64
_HUNK = re.compile(r"^@@ -(\d{1,9})(?:,(\d{1,7}))? \+(\d{1,9})(?:,(\d{1,7}))? @@(?:.*)$")


def diff_line_counts(diff: object) -> tuple[int, int] | None:
    """Count complete unified hunks only; absent/malformed/binary diffs are unknown.

    These are observed edit counts, not a net comparison with a Git baseline.
    Hunk lengths distinguish file headers from source lines beginning with +/−.
    """
    if not isinstance(diff, str) or len(diff) > 4_000_000:
        return None
    additions = deletions = old_left = new_left = 0
    seen = False
    for line in diff.splitlines():
        match = _HUNK.match(line)
        if match:
            if old_left or new_left:
                return None
            old_left = int(match[2]) if match[2] is not None else 1
            new_left = int(match[4]) if match[4] is not None else 1
            seen = True
        elif line == "\\ No newline at end of file":
            continue
        elif old_left or new_left:
            if line.startswith("+"):
                additions += 1
                new_left -= 1
            elif line.startswith("-"):
                deletions += 1
                old_left -= 1
            elif line.startswith(" "):
                old_left -= 1
                new_left -= 1
            else:
                return None
            if min(old_left, new_left) < 0:
                return None
        elif line.startswith(("+", "-")) and not line.startswith(("+++ ", "--- ")):
            return None
        elif seen and line and not line.startswith(("diff --git ", "index ", "--- ", "+++ ")):
            return None
    return (additions, deletions) if seen and not (old_left or new_left) else None


def file_change_metadata(changes: list) -> dict:
    result = []
    path_bytes = 0
    for change in changes[:MAX_FILE_CHANGES]:
        if not isinstance(change, dict):
            continue
        path = change.get("path")
        if not isinstance(path, str) or not path or len(path) > 1024 or any(ord(c) < 32 for c in path):
            continue
        path_bytes += len(path.encode("utf-8"))
        if path_bytes > 8192:
            break
        row = {"path": path}
        counts = diff_line_counts(change.get("diff"))
        if counts is not None:
            row.update(additions=counts[0], deletions=counts[1])
        result.append(row)
    return {"file_changes": result, "file_changes_truncated": len(result) != len(changes)}


def indexed_preview(changes: list, preview) -> dict:
    """Index each file in the existing, bounded tool preview by UTF-8 offsets.

    The early-edit ledger and the separate work-session journal never receive
    these indices. A single tool can touch several files in an arbitrary order.
    """
    pieces, ranges = [], []
    used = size = 0
    for change in changes[:8]:
        if not isinstance(change, dict):
            continue
        if pieces:
            used += 1
            size += 1
        text = preview(change.get("diff"), 3000)
        path, kind = change.get("path"), change.get("kind")
        part = text[:max(0, 3000 - used)]
        if part and isinstance(path, str) and 0 < len(path) <= 1024 and not any(ord(c) < 32 for c in path):
            role = kind.get("type") if isinstance(kind, dict) else ""
            ranges.append({"path": path, "offset": size, "bytes": len(part.encode("utf-8")),
                           "kind": role if role in ("add", "delete") else "update",
                           "partial": len(part) != len(text) or text.endswith("\n[preview truncated]")})
        pieces.append(text)
        used += len(text)
        size += len(text.encode("utf-8"))
        if used > 3000:
            break
    return {"diff_preview": preview("\n".join(pieces), 3000), "diff_parts": ranges}


MAX_TURN_PATCH = 2_000_000


def turn_comparisons(patch: str, receipt: dict, preview) -> list[dict]:
    """Accept only unambiguous unified hunks for successful, named tool edits.

    Never read from disk, infer from HEAD, or carry over another turn's diff.
    Header names are matched literally against the receipt, not by basename.
    """
    if not patch or len(patch) > MAX_TURN_PATCH or "\0" in patch:
        return []
    def normalized(path):
        return path.replace("\\", "/") if os.name == "nt" else path
    root = normalized(receipt.get("workspace_root", "")).rstrip("/") + "/"
    paths = {}
    for item in receipt.get("early_file_changes", []) + receipt.get("items", []):
        if item.get("kind") != "fileChange" or item.get("status") != "completed":
            continue
        for change in item.get("file_changes", []):
            path = change["path"]
            relative = normalized(path).removeprefix(root)
            if (not relative or relative.startswith("/") or ".." in relative.split("/")
                    or (os.name == "nt" and ":" in relative)):
                continue
            for alias in (relative, root + relative):
                paths[alias] = path if paths.get(alias, path) == path else None
    if not paths:
        return []
    results, seen = {}, set()
    budget = 48_000
    # Git sections are independent. Refuse unrecognized or quoted paths rather
    # than risk assigning one file's changes to a similarly named neighbour.
    for section in re.split(r"(?m)^diff --git ", patch):
        if not section:
            continue
        lines = section.split("\n")
        head = next((i for i, line in enumerate(lines[:12]) if line.startswith("--- ")), None)
        if head is None or len(lines) <= head + 2 or not lines[head + 1].startswith("+++ "):
            continue
        old = lines[head][4:].split("\t")[0].removeprefix("a/")
        new = lines[head + 1][4:].split("\t")[0].removeprefix("b/")
        if old != new and "/dev/null" not in (old, new):
            continue
        path = paths.get(old if new == "/dev/null" else new)
        if not path:
            continue
        if path in seen:
            results.pop(path, None)
            continue
        seen.add(path)
        if budget <= 0 or len(results) >= MAX_FILE_CHANGES:
            continue
        diff = "\n".join(lines[head + 2:])
        if not diff.startswith("@@ ") or diff_line_counts(diff) is None:
            continue
        limit = min(12_000, budget)
        text = preview(diff, limit)
        budget -= len(text)
        results[path] = {"path": path, "patch": text, "partial": text.endswith("\n[preview truncated]")}
    return list(results.values())
