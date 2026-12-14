"""PDFium reader in a fresh process. Only bytes and explicit page numbers cross stdio."""

import base64
import io
import json
import math
import sys

from proto_mind.native_pdf import (
    MAX_PAGE_CHARS,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    MAX_RENDER_BYTES,
    MAX_RENDER_EDGE,
    page_selection,
)


def read(data, mode, selection):
    import pypdfium2 as pdf

    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError()
    pages = page_selection([int(n) for n in selection.split(",")])
    if mode not in ("--pages", "--render-page") or mode == "--render-page" and len(pages) != 1:
        raise ValueError()
    doc = pdf.PdfDocument(data)
    try:
        if not 1 <= len(doc) <= MAX_PDF_PAGES or max(pages) > len(doc):
            raise ValueError()
        result = {
            "schema": "proto_mind.native_pdf_text.v1",
            "engine": "pdfium_text_v1",
            "page_count": len(doc),
            "pages": [],
        }
        for number in pages:
            page = doc[number - 1]
            layer = page.get_textpage()
            if layer.count_chars() > 2_000_000:
                raise ValueError()
            raw = layer.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n")
            text = "".join(c for c in raw if ord(c) >= 32 and ord(c) != 127 or c in "\n\t")
            part = text[:MAX_PAGE_CHARS]
            result["pages"].append(
                dict(
                    number=number,
                    text=part,
                    characters=len(text),
                    included_chars=len(part),
                    truncated=len(part) != len(text),
                )
            )
            layer.close()
            if mode == "--render-page":
                w, h = page.get_size()
                if not all(math.isfinite(n) and 0 < n <= 100000 for n in (w, h)):
                    raise ValueError()
                bitmap = page.render(scale=min(2, (MAX_RENDER_EDGE - 1) / max(w, h)))
                img = bitmap.to_pil()
                target = io.BytesIO()
                img.save(target, format="PNG")
                if target.tell() > MAX_RENDER_BYTES:
                    raise ValueError()
                return dict(
                    schema="proto_mind.native_pdf_render.v1",
                    text_preview=result,
                    page=number,
                    width=img.width,
                    height=img.height,
                    png_base64=base64.b64encode(target.getvalue()).decode(),
                )
            page.close()
        return result
    finally:
        doc.close()


if __name__ == "__main__":
    try:
        payload = read(sys.stdin.buffer.read(MAX_PDF_BYTES + 1), sys.argv[1], sys.argv[2])
    except Exception:
        print(
            json.dumps({"error": "Cannot read these pages. Check the page numbers, size and PDF protection."})
        )
        raise SystemExit(1)
    print(json.dumps(payload, ensure_ascii=True))
