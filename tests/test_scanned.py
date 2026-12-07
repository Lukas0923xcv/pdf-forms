"""Scanned pages: nothing is detected. The user draws the fields by hand in
«Felder prüfen», and the values are written on top of the page image."""

from __future__ import annotations

import hashlib

import pymupdf
import pytest

from helpers import FIXTURES, analyze_file, field_boxes, pixels_changed_outside, structure
from pdf_forms import analyze, fill, layout
from pdf_forms.model import merge_client_fields

SCANNED = FIXTURES / "scanned.pdf"

# what the editor sends for two boxes drawn by hand
DRAWN = [
    {"id": "m1", "page": 0, "type": "text", "label": "Name", "bbox": [0.185, 0.139, 0.487, 0.157]},
    {"id": "m2", "page": 0, "type": "checkbox", "label": "Newsletter", "bbox": [0.122, 0.401, 0.137, 0.412]},
]


@pytest.fixture(scope="module")
def analysis():
    return analyze_file(SCANNED)


def _images(path) -> list[tuple]:
    """Size and content hash of every image on the first page."""
    with pymupdf.open(path) as doc:
        return [(img[2], img[3], hashlib.sha256(doc.xref_stream_raw(img[0])).hexdigest())
                for img in doc[0].get_images()]


def test_page_that_is_one_image_is_a_scan_without_fields(analysis):
    assert [p["kind"] for p in analysis.pages] == [analyze.SCAN]
    assert analysis.fields == [] and analysis.can_draw


def test_fields_drawn_by_hand_are_written_over_the_scan(analysis, tmp_path):
    fields = merge_client_fields(analysis.fields, DRAWN, page_count=1)
    assert [(f.source, f.type) for f in fields] == [("manual", "text"), ("manual", "checkbox")]
    values = fill.prepare(fields, {"m1": "Jürg Güggi", "m2": True})
    out = tmp_path / "scanned_ausgefuellt.pdf"
    fill.fill_pdf(SCANNED, out, fields, values)

    # same page, and the scan itself is still the same image: nothing was rendered again
    assert [p[:3] for p in structure(out)] == [p[:3] for p in structure(SCANNED)]
    assert _images(out) == _images(SCANNED) and len(_images(out)) == 1
    assert out.read_bytes().startswith(SCANNED.read_bytes())
    # the value is text, not pixels
    with pymupdf.open(out) as doc:
        assert layout.plain_text(doc[0]).split() == ["Jürg", "Güggi"]
    assert pixels_changed_outside(SCANNED, out, field_boxes(SCANNED, fields)) == 0
    assert pixels_changed_outside(SCANNED, out, {}) > 100
