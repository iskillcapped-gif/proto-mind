"""Show only recorded changes for this response. No best guesses from today's disk."""

from pathlib import Path

from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QPlainTextEdit

from windows.design import BLUE, GOLD, MINT, RED, SOFT, Sheet, text
from windows.language import t


def fragments(receipt, path):
    patches = [
        row for row in receipt.get("file_comparisons", []) if row.get("path") == path and row.get("patch")
    ]
    if len(patches) == 1:
        return [(patches[0]["patch"], bool(patches[0].get("partial")))]
    out = []
    for row in receipt.get("items", []):
        if row.get("kind") != "fileChange" or row.get("status") != "completed":
            continue
        preview = row.get("diff_preview", "")
        if not isinstance(preview, str) or not preview:
            continue
        diff = preview.encode("utf-8")
        parts = row.get("diff_parts", [])
        for part in parts:
            if part.get("path") != path:
                continue
            start, size = part.get("offset"), part.get("bytes")
            if not (type(start) == type(size) == int and 0 <= start and 1 <= size <= len(diff) - start):
                continue
            try:
                snippet = diff[start : start + size].decode("utf-8")
            except UnicodeError:
                continue
            out.append((snippet, part.get("partial", True)))
        if not parts and row.get("paths") == [path] and len(row.get("file_changes", [])) == 1:
            out.append((preview, True))
    return out


class Changes(QSyntaxHighlighter):
    def highlightBlock(self, value):
        colors = {"+": (MINT, "#15302b"), "-": (RED, "#321e23"), "@": (BLUE, "#192837")}
        if value[:1] not in colors:
            return
        ink, base = colors[value[0]]
        style = QTextCharFormat()
        style.setForeground(QColor(ink))
        style.setBackground(QColor(base))
        style.setProperty(QTextCharFormat.FullWidthSelection, True)
        self.setFormat(0, len(value.encode("utf-16-le")) // 2, style)


def compare(parent, path, parts):
    dialog = Sheet(parent, Path(path).name[:75], 748, 510)
    dialog.body.addWidget(text(path, 13, SOFT, wrap=True))
    partial = any(p[1] for p in parts)
    note = (
        t(
            "Partial excerpts from this task · some changes may be missing.",
            "Фрагменты из этой задачи · часть правок может отсутствовать.",
        )
        if partial
        else t(
            "Recorded changes from this task. The file may have changed since.",
            "Зафиксированные правки этой задачи. С тех пор файл мог измениться.",
        )
    )
    dialog.body.addWidget(text(note, 13, GOLD if partial else MINT, wrap=True))
    view = QPlainTextEdit("\n\n".join(value for value, _ in parts))
    view.setReadOnly(True)
    view.setObjectName("mono")
    view.setLineWrapMode(QPlainTextEdit.NoWrap)
    view.colors = Changes(view.document())
    dialog.body.addWidget(view, 1)
    dialog.show()
    return dialog
