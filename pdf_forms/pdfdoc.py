"""Opening, checking, rendering and saving PDFs.

PyMuPDF is not thread safe. Every caller that touches a document holds
PDF_LOCK while it does so.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pymupdf

from . import errors

PDF_LOCK = threading.RLock()

# MuPDF prints repair warnings to stderr. They are noise in the service log.
pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)


def looks_like_pdf(head: bytes) -> bool:
    """The PDF header may be preceded by a few bytes of junk."""
    return b"%PDF-" in head[:1024]


def open_checked(path: str | Path, max_pages: int | None = None) -> pymupdf.Document:
    """Open an uploaded file and reject what cannot be filled."""
    path = Path(path)
    with open(path, "rb") as fh:
        head = fh.read(1024)
    if not looks_like_pdf(head):
        raise errors.not_pdf()
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception:
        raise errors.damaged_pdf() from None
    try:
        if not doc.is_pdf:
            raise errors.not_pdf()
        if doc.needs_pass:
            raise errors.encrypted_pdf()
        if doc.page_count < 1:
            raise errors.empty_pdf()
        if max_pages is not None and doc.page_count > max_pages:
            raise errors.too_many_pages(doc.page_count, max_pages)
        try:
            doc.load_page(0)
        except Exception:
            raise errors.damaged_pdf() from None
    except Exception:
        doc.close()
        raise
    return doc


def may_fill_forms(doc: pymupdf.Document) -> bool:
    """Whether the document's permissions allow setting form field values.
    A document without protection has every permission."""
    return bool(doc.permissions & (pymupdf.PDF_PERM_FORM | pymupdf.PDF_PERM_ANNOTATE))


def may_modify(doc: pymupdf.Document) -> bool:
    """Whether the document's permissions allow adding content to pages."""
    return bool(doc.permissions & pymupdf.PDF_PERM_MODIFY)


def acroform_location(doc: pymupdf.Document) -> tuple[int, str]:
    """Where the AcroForm dictionary lives: (xref, key prefix). It is either
    an object of its own or written directly into the catalog."""
    cat = doc.pdf_catalog()
    kind, value = doc.xref_get_key(cat, "AcroForm")
    if kind == "xref":
        return int(value.split()[0]), ""
    if kind == "dict":
        return cat, "AcroForm/"
    return 0, ""


def has_xfa(doc: pymupdf.Document) -> bool:
    xref, prefix = acroform_location(doc)
    return bool(xref) and doc.xref_get_key(xref, prefix + "XFA")[0] not in ("null", "")


# --------------------------------------------------------------------------
# Geometry. PyMuPDF reports and expects page geometry in the unrotated page
# space. The UI works on the page as displayed. These helpers convert.
# --------------------------------------------------------------------------

def to_display(page: pymupdf.Page, rect) -> pymupdf.Rect:
    r = pymupdf.Rect(rect) * page.rotation_matrix
    r.normalize()
    return r


def to_unrotated(page: pymupdf.Page, rect) -> pymupdf.Rect:
    r = pymupdf.Rect(rect) * page.derotation_matrix
    r.normalize()
    return r


def normalize(page: pymupdf.Page, display_rect) -> list[float]:
    w, h = page.rect.width, page.rect.height
    r = pymupdf.Rect(display_rect)
    box = [r.x0 / w, r.y0 / h, r.x1 / w, r.y1 / h]
    return [round(min(max(v, 0.0), 1.0), 5) for v in box]


def denormalize(page: pymupdf.Page, bbox: list[float]) -> pymupdf.Rect:
    w, h = page.rect.width, page.rect.height
    return pymupdf.Rect(bbox[0] * w, bbox[1] * h, bbox[2] * w, bbox[3] * h)


def page_infos(doc: pymupdf.Document) -> list[dict]:
    infos = []
    for page in doc:
        infos.append({
            "index": page.number,
            "width": round(page.rect.width, 2),
            "height": round(page.rect.height, 2),
            "rotation": page.rotation,
        })
    return infos


def render_png(page: pymupdf.Page, scale: float) -> bytes:
    """Render a page for the preview, form widgets included, as a viewer
    shows it. `scale` is in pixels per point."""
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False, annots=True)
    return pix.tobytes("png")


def save(doc: pymupdf.Document, path: str | Path) -> None:
    """Write the changes and close the document. An incremental update keeps
    every original byte and appends the new objects. Where the file does not
    allow that (it had to be repaired on opening), the document is rewritten
    without cleaning or recompressing anything."""
    path = Path(path)
    if doc.can_save_incrementally():
        doc.saveIncr()
        doc.close()
        return
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        doc.save(tmp, encryption=pymupdf.PDF_ENCRYPT_KEEP)
        doc.close()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
