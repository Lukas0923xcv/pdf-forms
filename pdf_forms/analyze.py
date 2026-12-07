"""Find the fields of a document.

Every page is handled according to what it is. A page with form widgets is
read as an AcroForm page. A flat page has no widgets: its lines and boxes
are found in a rendering of the page and labelled with the text layer. A
page that is one big image is a scan. Nothing is detected there, the user
draws the fields by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pymupdf

from . import acroform, detect, errors, layout, pdfdoc, raster
from .model import Field

ACROFORM = "acroform"
FLAT = "flat"
SCAN = "scan"

# A page counts as a scan when images cover this share of it and it has
# next to no visible text of its own.
SCAN_COVERAGE = 0.5
SCAN_MAX_VISIBLE_CHARS = 200


@dataclass
class Analysis:
    pages: list[dict]
    fields: list[Field]
    # values the PDF already holds, by field id
    initial: dict = field(default_factory=dict)
    # whether content may be added to the pages (boxes drawn by hand, flattening)
    can_draw: bool = True


def image_coverage(page: pymupdf.Page) -> float:
    """Share of the page area that is covered by images."""
    rect = page.rect
    if rect.is_empty:
        return 0.0
    infos = layout.contents_textpage(page, pymupdf.TEXT_PRESERVE_IMAGES).extractIMGINFO()
    n = 50
    grid = np.zeros((n, n), dtype=bool)
    for info in infos:
        box = pymupdf.Rect(info["bbox"])
        box.normalize()
        box &= rect
        if box.is_empty:
            continue
        x0, x1 = round(box.x0 / rect.width * n), round(box.x1 / rect.width * n)
        y0, y1 = round(box.y0 / rect.height * n), round(box.y1 / rect.height * n)
        grid[y0:y1, x0:x1] = True
    return float(grid.mean())


def visible_chars(page: pymupdf.Page) -> int:
    """Number of characters a reader can see. The invisible text layer that
    OCR software puts over a scan does not count."""
    count = 0
    data = layout.contents_textpage(page).extractDICT()
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if span.get("alpha", 255) == 0:
                    continue
                count += sum(1 for ch in span.get("text", "") if not ch.isspace())
    return count


def classify(page: pymupdf.Page) -> str:
    if acroform.has_fillable_widgets(page):
        return ACROFORM
    if image_coverage(page) >= SCAN_COVERAGE and visible_chars(page) < SCAN_MAX_VISIBLE_CHARS:
        return SCAN
    return FLAT


def reading_order(fields: list[Field]) -> list[Field]:
    """Sort fields by page, then row by row from left to right. The options
    of a radio group stay together at the place of their first option."""
    by_page: dict[int, list[Field]] = {}
    for f in fields:
        by_page.setdefault(f.page, []).append(f)
    ordered: list[Field] = []
    for page_no in sorted(by_page):
        items = sorted(by_page[page_no], key=lambda f: ((f.bbox[1] + f.bbox[3]) / 2, f.bbox[0]))
        rows: list[list[Field]] = []
        for f in items:
            cy = (f.bbox[1] + f.bbox[3]) / 2
            if rows:
                first = rows[-1][0]
                first_cy = (first.bbox[1] + first.bbox[3]) / 2
                if first.bbox[1] <= cy <= first.bbox[3] or f.bbox[1] <= first_cy <= f.bbox[3]:
                    rows[-1].append(f)
                    continue
            rows.append([f])
        for row in rows:
            ordered.extend(sorted(row, key=lambda f: f.bbox[0]))
    result: list[Field] = []
    placed: set[str] = set()
    for f in ordered:
        if f.id in placed:
            continue
        if f.type == "radio":
            key = f.group_key()
            for g in ordered:
                if g.type == "radio" and g.id not in placed and g.group_key() == key:
                    result.append(g)
                    placed.add(g.id)
        else:
            result.append(f)
            placed.add(f.id)
    return result


def analyze(doc: pymupdf.Document, progress: Callable[[int, int], None] | None = None) -> Analysis:
    """Classify every page and collect the fields of the document.

    The PDF lock is taken page by page, so that other requests are served
    while a long document is being analysed.
    """
    with pdfdoc.PDF_LOCK:
        pages = pdfdoc.page_infos(doc)
    initial: dict = {}
    hints: dict = {}
    acro: list[Field] = []
    other: list[Field] = []
    total = len(pages)
    for number in range(total):
        with pdfdoc.PDF_LOCK:
            page = doc[number]
            kind = classify(page)
            pages[number]["kind"] = kind
            flat = None
            if kind == ACROFORM:
                phrases, _ = layout.page_text(page)
                acro.extend(acroform.read_page(page, phrases, initial, hints))
            elif kind == FLAT:
                phrases, _ = layout.page_text(page)
                flat = (phrases, *raster.render_gray(page), page.rect.width, page.rect.height)
            page = None
        if flat:
            # The image work needs no access to the document and runs without the lock.
            phrases, gray, scale, width, height = flat
            other.extend(detect.build(raster.detect(gray, scale), phrases, number, width, height))
        if progress:
            progress(number + 1, total)
    with pdfdoc.PDF_LOCK:
        if not acro and pdfdoc.has_xfa(doc):
            raise errors.xfa_only()
        if acro and not pdfdoc.may_fill_forms(doc):
            raise errors.restricted_pdf()
        can_draw = pdfdoc.may_modify(doc)
    if not acro and not can_draw:
        raise errors.restricted_pdf()
    fields = reading_order(acroform.merge_document_fields(acro, hints) + other)
    ids = {f.id for f in fields}
    return Analysis(pages, fields, {k: v for k, v in initial.items() if k in ids}, can_draw)
