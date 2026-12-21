"""Offline interactive answers. Markdown is the only persisted representation."""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata

MAX_BYTES = 192 * 1024
_TAGS = {"pm-app", "interactive"}
_FENCE = re.compile(r"^(`{3,}|~{3,})")
_ASSETS = Path(__file__).resolve().parents[1] / "proto_mind"


@dataclass(frozen=True)
class InlineDocument:
    title: str
    source: str

    @classmethod
    def parse(cls, info: str, source: str) -> InlineDocument | None:
        # Mirror InlineDocument.swift, including the limit in UTF-8 bytes.
        if len(source) > MAX_BYTES or "\0" in source or len(source.encode()) > MAX_BYTES:
            return None
        content = source.strip()
        if not content:
            return None
        parts = info.split(maxsplit=1)
        tag = parts[0].lower() if parts else ""
        document = content[:256].lower().startswith(("<!doctype html", "<html"))
        if tag in ("html", "htm"):
            if not document and not (content.startswith("<") and "<script" in content.lower()):
                return None
        elif tag not in _TAGS and (tag or not document):
            return None
        name = parts[1] if len(parts) == 2 else ""
        if not name:
            title = re.search("<title>(.*?)</title>", source[:4096], re.I | re.S)
            name = title[1] if title else ""
        name = "".join(ch for ch in name if unicodedata.category(ch) not in ("Cc", "Cf"))
        return cls(name.strip()[:64], source)

    @classmethod
    def example(cls, language: str) -> InlineDocument:
        html = (_ASSETS / "interactive_demo.html").read_text(encoding="utf-8")
        return cls("Wave Lab", html.replace("__PM_LANG__", "ru" if language == "ru" else "en"))

    def isolated_html(self) -> str:
        data = self.source.encode()
        template = (_ASSETS / "inline_app.html").read_text(encoding="utf-8")
        if len(data) > MAX_BYTES or template.count("__PM_SOURCE_B64__") != 1:
            raise ValueError("Invalid interactive preview")
        return template.replace("__PM_SOURCE_B64__", b64encode(data).decode("ascii"))


def _fences(lines):
    active = None
    for i, line in enumerate(lines):
        clean = line.strip()
        if active is not None:
            opening, marker, info = active
            if clean.startswith(marker) and not clean.strip(marker[0]):
                yield opening, i, info
                active = None
        elif match := _FENCE.match(clean):
            length = len(match[0])
            active = (i, match[0], clean[length:length + 96].strip())
    if active is not None:
        opening, _, info = active
        yield opening, None, info


def live_text(value: str, hint: str) -> str:
    """Compact only the temporary streaming display. Keep the actual text intact."""
    if "```" not in value and "~~~" not in value:
        return value
    lines = value.splitlines(keepends=True)
    for opening, end, info in _fences(lines):
        if info and info.split(maxsplit=1)[0].lower() in _TAGS:
            stop = end if end is not None else len(lines)
            size = sum(len(line.encode()) for line in lines[opening + 1:stop])
            lines[opening] = f"\n> {hint} · {size / 1024:.1f} KiB\n\n"
            lines[opening + 1:stop] = [""] * (stop - opening - 1)
            if end is not None:
                lines[end] = ""
    return "".join(lines)


def answer_parts(value: str) -> list[str | InlineDocument]:
    """Split only at matching, closed fences. Never treat another code sample's contents as a card."""
    if "```" not in value and "~~~" not in value:
        return [value]
    lines = value.splitlines(keepends=True)
    result: list[str | InlineDocument] = []
    start = 0
    for opening, end, info in _fences(lines):
        if end is None:
            break
        source = "\n".join(part.rstrip("\r\n") for part in lines[opening + 1:end])
        doc = InlineDocument.parse(info, source)
        if doc:
            before = "".join(lines[start:opening])
            if before.strip():
                result.append(before)
            result.append(doc)
            start = end + 1
    if not result:
        return [value]
    after = "".join(lines[start:])
    if after.strip():
        result.append(after)
    return result
