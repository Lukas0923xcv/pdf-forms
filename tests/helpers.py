"""Shared helpers for the tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pymupdf

from pdf_forms import analyze, fill, layout, pdfdoc

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def analyze_file(path) -> analyze.Analysis:
    doc = pdfdoc.open_checked(path)
    try:
        return analyze.analyze(doc)
    finally:
        doc.close()


def by_label(fields) -> dict:
    return {f.label: f for f in fields}


def fill_by_label(src, dst, analysis, answers: dict, *, flatten: bool = False) -> dict:
    """Fill `src` with answers keyed by field label. Fields without an
    answer keep the value the PDF already holds."""
    ids = by_label(analysis.fields)
    raw = dict(analysis.initial)
    raw.update({ids[label].id: value for label, value in answers.items()})
    values = fill.prepare(analysis.fields, raw)
    fill.fill_pdf(src, dst, analysis.fields, values, flatten=flatten)
    return values


def widget_values(path) -> dict[str, list]:
    """Field name -> value of every widget with that name, in page order."""
    result: dict[str, list] = {}
    with pymupdf.open(path) as doc:
        for page in doc:
            for w in page.widgets():
                result.setdefault(w.field_name, []).append(w.field_value)
    return result


def render(page: pymupdf.Page, dpi: int = 100) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()


def structure(path) -> list[tuple]:
    """Per page: size, rotation and the text of the page contents."""
    with pymupdf.open(path) as doc:
        return [(round(p.rect.width, 2), round(p.rect.height, 2), p.rotation, layout.plain_text(p)) for p in doc]


def pixels_changed_outside(original, output, boxes: dict[int, list], dpi: int = 100, margin: float = 1.5) -> int:
    """Number of pixels that differ between the two files outside the given
    boxes. `boxes` maps a page number to rectangles in display coordinates
    (points)."""
    changed = 0
    scale = dpi / 72
    with pymupdf.open(original) as a, pymupdf.open(output) as b:
        assert a.page_count == b.page_count
        for pa, pb in zip(a, b):
            ia, ib = render(pa, dpi), render(pb, dpi)
            assert ia.shape == ib.shape
            diff = (ia != ib).any(axis=2)
            for box in boxes.get(pa.number, []):
                r = pymupdf.Rect(box)
                x0 = max(int((r.x0 - margin) * scale), 0)
                y0 = max(int((r.y0 - margin) * scale), 0)
                x1 = int((r.x1 + margin) * scale) + 1
                y1 = int((r.y1 + margin) * scale) + 1
                diff[y0:y1, x0:x1] = False
            changed += int(diff.sum())
    return changed


def field_boxes(path, fields) -> dict[int, list]:
    """Display rectangles of the given fields by page."""
    boxes: dict[int, list] = {}
    with pymupdf.open(path) as doc:
        for f in fields:
            boxes.setdefault(f.page, []).append(pdfdoc.denormalize(doc[f.page], f.bbox))
    return boxes


def widget_boxes(path) -> dict[int, list]:
    boxes: dict[int, list] = {}
    with pymupdf.open(path) as doc:
        for page in doc:
            boxes[page.number] = [pdfdoc.to_display(page, w.rect) for w in page.widgets()]
    return boxes


def ink(path, page_no: int, box, dpi: int = 150) -> int:
    """Number of dark pixels inside a display rectangle."""
    with pymupdf.open(path) as doc:
        page = doc[page_no]
        clip = pdfdoc.to_unrotated(page, box) if page.rotation else pymupdf.Rect(box)
        pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False, colorspace=pymupdf.csGRAY)
        data = np.frombuffer(pix.samples, dtype=np.uint8)
        return int((data < 128).sum())
