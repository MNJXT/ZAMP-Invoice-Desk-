"""Stage 1 helper: open an uploaded file and describe the PDF inside it.

inspect() never raises for a bad file. It returns {"error": "..."} instead, and
the pipeline rejects the file with that message (finding `unreadable_file`).
"""
from __future__ import annotations

import hashlib
import io

import pdfplumber
from pypdf import PdfReader

from app import config

# A page whose text layer has fewer visible characters than this is treated as a
# scanned image (a scan can still carry a stray page number or stamp text).
MIN_TEXT_CHARS = 20


def inspect(content: bytes, max_pages: int | None = None) -> dict:
    """Describe the file: {error, sha256, size, pages, page_kinds, text}.

    error       None, or why the file can't be used (shown to the user)
    page_kinds  one entry per page: "text" (has a text layer) or "scan" (image only)
    text        the text layer of all pages, joined by newlines ("" for a scan)
    """
    max_pages = max_pages or config.settings.max_pages
    info = {"error": None, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content),
            "pages": 0, "page_kinds": [], "text": ""}

    def failed(message: str) -> dict:
        return {**info, "error": message}

    # Every PDF starts with "%PDF" (a few tools put junk bytes before it).
    if b"%PDF" not in content[:1024]:
        return failed("This file isn't a PDF.")
    try:
        pdf = PdfReader(io.BytesIO(content))
        if pdf.is_encrypted:
            return failed("The PDF is password-protected, so it can't be read. "
                          "Ask the vendor for an unprotected copy.")
        info["pages"] = len(pdf.pages)
    except Exception:  # pypdf raises many different errors for a damaged file; all mean the same here
        return failed("The PDF is damaged and can't be opened.")
    if info["pages"] == 0:
        return failed("The PDF has no pages.")
    if info["pages"] > max_pages:
        return failed(f"The PDF has {info['pages']} pages; the limit is {max_pages}.")
    try:
        # Unpack each page's content with pypdf first: it stops at a size limit, so a small
        # file that inflates to gigabytes (a "zip bomb") fails here instead of filling the
        # memory in pdfplumber below, which has no such limit.
        for page in pdf.pages:
            page.get_contents()
    except Exception:
        return failed("The PDF is damaged and can't be opened.")

    try:
        with pdfplumber.open(io.BytesIO(content)) as doc:
            page_texts = [page.extract_text() or "" for page in doc.pages]
    except Exception:
        return failed("The PDF is damaged and can't be opened.")
    info["page_kinds"] = ["text" if len("".join(t.split())) >= MIN_TEXT_CHARS else "scan"
                          for t in page_texts]
    info["text"] = "\n".join(page_texts)
    return info


def has_text_layer(info: dict | None) -> bool:
    """True if at least one page has real text (a digital PDF, not a scan)."""
    return "text" in ((info or {}).get("page_kinds") or [])
