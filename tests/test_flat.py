"""PDFs without form fields: detection of the places to fill in, and writing
the values onto the page."""

from __future__ import annotations

import json
from collections import Counter

import pymupdf
import pytest

from helpers import FIXTURES, analyze_file, by_label, field_boxes, fill_by_label, pixels_changed_outside, render, structure
from pdf_forms import analyze, detect, layout, pdfdoc, raster

FLAT = FIXTURES / "flat.pdf"
TRUTH = json.loads((FIXTURES / "flat_truth.json").read_text(encoding="utf-8"))

ANSWERS = {
    "Name": "Güggi-Lüdenscheidt",
    "Vorname": "Jürg",
    "Strasse, Nr": "Bahnhofstrasse 12a",
    "PLZ": "8001",
    "Ort": "Zürich",
    "Geburtsdatum": "1987-03-09",
    "Telefon": "+41 44 123 45 67",
    "Herr": True,
    "Nein": True,
    "Ich möchte den Newsletter erhalten": True,
    "Ich akzeptiere die Teilnahmebedingungen": True,
    "E-Mail": "juerg.gueggi@example.org",
    "Beruf": "Übersetzer für Polnisch (Łódź)",
    "Arbeitgeber": "Übersetzungsbüro Čapek & Söhne",
    "Bemerkungen": "Ich komme mit dem Zug und brauche einen Abstellplatz für das Velo. Bitte vegetarisches Essen.",
    "Begründung der Anmeldung": "Erste Zeile\nZweite Zeile mit Umlauten: äöü ÄÖÜ",
    "Ort, Datum": "Zürich, 07.12.2026",
    "Kursort": "Winterthur",
    "Kursdatum": "2027-01-15",
    "Nachmittag": True,
    "Notfallkontakt (Name und Telefon)": "Anna Güggi, 079 000 00 00",
}
WRITTEN = {**ANSWERS, "Geburtsdatum": "09.03.1987", "Kursdatum": "15.01.2027"}


@pytest.fixture(scope="module")
def analysis():
    return analyze_file(FLAT)


@pytest.fixture(scope="module")
def filled(analysis, tmp_path_factory):
    out = tmp_path_factory.mktemp("flat") / "flat_ausgefuellt.pdf"
    fill_by_label(FLAT, out, analysis, ANSWERS)
    return out


def _points(analysis, f) -> pymupdf.Rect:
    page = analysis.pages[f.page]
    return pymupdf.Rect(f.bbox[0] * page["width"], f.bbox[1] * page["height"],
                        f.bbox[2] * page["width"], f.bbox[3] * page["height"])


def _near(a, b, tol=2.5) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _matches(analysis, f, entry) -> bool:
    """Whether a detected field sits where the fixture drew the field."""
    r = _points(analysis, f)
    box = entry["box"]
    page = analysis.pages[f.page]
    if entry["kind"] == "line":
        # The box is the room above the line and ends on its upper edge.
        highest = 41 if entry["type"] == "signature" else 16
        return (_near((r.x0, r.x1), (box[0], box[2])) and box[1] - 1.5 <= r.y1 <= box[1]
                and 7.5 <= r.height <= highest)
    if entry["kind"] == "rules":
        rules = [[x0 * page["width"], x1 * page["width"], y * page["height"]] for x0, x1, y in f.rules or []]
        return (len(rules) == len(entry["rules"])
                and all(_near(a[:2], b[:2]) and b[2] - 1.5 <= a[2] <= b[2] for a, b in zip(rules, entry["rules"]))
                and _near((r.x0, r.x1), (box[0], box[2])) and abs(r.y1 - box[3]) <= 1.5 and r.y0 <= box[1] - 7.5)
    if entry["kind"] == "cells":
        cells = [[c[0] * page["width"], c[1] * page["height"], c[2] * page["width"], c[3] * page["height"]]
                 for c in f.cells or []]
        return (_near(tuple(r), box) and len(cells) == len(entry["cells"])
                and all(_near(a, b) for a, b in zip(cells, entry["cells"])))
    return _near(tuple(r), box)


def test_pages_without_widgets_are_flat(analysis):
    assert [p["kind"] for p in analysis.pages] == [analyze.FLAT, analyze.FLAT]
    assert analysis.initial == {} and analysis.can_draw


def test_every_field_of_the_form_is_found_and_nothing_else(analysis):
    remaining = list(analysis.fields)
    missing = []
    for entry in TRUTH:
        hits = [f for f in remaining if f.page == entry["page"] and _matches(analysis, f, entry)]
        if len(hits) != 1:
            missing.append((entry["label"], len(hits)))
            continue
        f = hits[0]
        remaining.remove(f)
        assert (f.type, f.label) == (entry["type"], entry["label"])
        assert f.group == entry.get("group")
        assert f.required == entry.get("required", False), f.label
        assert f.source == "detected" and f.enabled
    assert not missing
    # The underlined heading, the separator rule, table borders and the
    # letters of the title must not turn into fields.
    assert [f.label for f in remaining] == []


def test_fields_are_in_reading_order(analysis):
    labels = [f.label for f in analysis.fields]
    assert labels[:7] == ["Name", "Vorname", "Strasse, Nr", "PLZ", "Ort", "Geburtsdatum", "Telefon"]
    assert labels[-5:] == ["Kursort", "Kursdatum", "Vormittag", "Nachmittag", "Notfallkontakt (Name und Telefon)"]
    assert len({f.id for f in analysis.fields}) == len(analysis.fields)


def test_pages_and_original_text_are_unchanged(filled):
    before, after = structure(FLAT), structure(filled)
    assert [p[:3] for p in after] == [p[:3] for p in before]
    added = Counter()
    for (*_, old), (*_, new) in zip(before, after):
        old_words, new_words = Counter(old.split()), Counter(new.split())
        assert not old_words - new_words          # every original word is still there
        added += new_words - old_words
    # What came on top is exactly the text of the answers.
    expected = "".join(v for v in WRITTEN.values() if isinstance(v, str))
    assert sorted("".join(added.elements())) == sorted("".join(expected.split()))


def test_original_bytes_are_kept(filled):
    # The values are appended as an incremental update. Nothing of the
    # original file is rewritten, so fonts and vector content stay as they are.
    assert filled.read_bytes().startswith(FLAT.read_bytes())
    with pymupdf.open(filled) as doc:
        assert all(page.get_images() == [] for page in doc)


def test_nothing_changes_outside_the_fields(filled, analysis):
    assert pixels_changed_outside(FLAT, filled, field_boxes(FLAT, analysis.fields)) == 0


def _changed(page_no: int, box, out, dpi: int = 300):
    """The pixels that differ from the original inside a display rectangle."""
    with pymupdf.open(FLAT) as a, pymupdf.open(out) as b:
        diff = (render(a[page_no], dpi) != render(b[page_no], dpi)).any(axis=2)
    scale = dpi / 72
    r = pymupdf.Rect(box)
    return diff[int(r.y0 * scale):int(r.y1 * scale) + 1, int(r.x0 * scale):int(r.x1 * scale) + 1]


def _changed_rows(page_no: int, box, out, dpi: int = 300) -> tuple[float, float]:
    """Top and bottom of what changed inside a display rectangle, in points."""
    scale = dpi / 72
    r = pymupdf.Rect(box)
    rows = _changed(page_no, box, out, dpi).any(axis=1).nonzero()[0]
    assert len(rows), "nothing was written"
    return r.y0 + rows[0] / scale, r.y0 + (rows[-1] + 1) / scale


def test_text_sits_on_the_line_and_not_through_it(filled, analysis):
    fields = by_label(analysis.fields)
    for entry in TRUTH:
        if entry["kind"] != "line" or entry["label"] not in ANSWERS:
            continue
        x0, y, x1, _ = entry["box"]
        # from well above the line to just below it
        top, bottom = _changed_rows(entry["page"], (x0, y - 20, x1, y + 3), filled)
        assert bottom <= y - 0.3, entry["label"]         # the line itself is untouched
        assert bottom >= y - 4.0, entry["label"]         # and the text is not floating above it
        assert top >= _points(analysis, fields[entry["label"]]).y0 - 0.5
    # «Güggi» has descenders. They end above the line as well.
    name = next(e for e in TRUTH if e["label"] == "Name")
    _, bottom = _changed_rows(0, (name["box"][0], name["box"][1] - 20, name["box"][2], name["box"][1] + 3), filled)
    assert name["box"][1] - 1.5 <= bottom <= name["box"][1] - 0.3


def test_values_are_real_text_in_helvetica(filled):
    with pymupdf.open(filled) as doc:
        text = " ".join(layout.plain_text(page) for page in doc)
        fonts = {f[3] for page in doc for f in page.get_fonts()}
    for value in ("Güggi-Lüdenscheidt", "Zürich,", "09.03.1987", "(Łódź)", "Čapek", "äöü", "ÄÖÜ", "15.01.2027",
                  "Güggi,"):
        assert value in text.split(), value
    assert "Helvetica" in fonts
    assert any("Nimbus" in name for name in fonts)        # embedded for Ł and Č


def test_long_text_wraps_onto_the_ruled_lines(filled, analysis):
    field = by_label(analysis.fields)["Bemerkungen"]
    box = _points(analysis, field)
    with pymupdf.open(filled) as doc:
        page = doc[0]
        words = [w for w in layout.contents_textpage(page).extractWORDS() if w[4] in ANSWERS["Bemerkungen"].split()
                 and box.y0 - 1 <= w[1] and w[3] <= box.y1 + 3]
    baselines = sorted({round(w[3]) for w in words})
    assert len(baselines) >= 2                            # the text needed more than the short first rule
    rules = [r[2] * analysis.pages[0]["height"] for r in field.rules]
    for w in words:
        nearest = min(rules, key=lambda y: abs(y - w[3]))
        assert w[3] <= nearest + 1.0                      # no word hangs below its rule
    first_rule = field.rules[0]
    first_line = [w for w in words if abs(w[3] - min(w[3] for w in words)) < 2]
    assert min(w[0] for w in first_line) >= first_rule[0] * analysis.pages[0]["width"]


def test_comb_field_puts_one_digit_into_each_box(filled, analysis):
    field = by_label(analysis.fields)["PLZ"]
    width, height = analysis.pages[0]["width"], analysis.pages[0]["height"]
    with pymupdf.open(filled) as doc:
        chars = [c for b in layout.contents_textpage(doc[0]).extractRAWDICT()["blocks"] for l in b.get("lines", [])
                 for s in l["spans"] for c in s["chars"]]
    for digit, cell in zip("8001", field.cells):
        box = pymupdf.Rect(cell[0] * width, cell[1] * height, cell[2] * width, cell[3] * height)
        inside = [c["c"] for c in chars if pymupdf.Rect(c["bbox"]).intersects(box)
                  and box.x0 <= (c["bbox"][0] + c["bbox"][2]) / 2 <= box.x1]
        assert inside == [digit]


def test_checked_boxes_get_a_cross_and_the_others_stay_empty(filled, analysis):
    fields = by_label(analysis.fields)
    with pymupdf.open(FLAT) as a, pymupdf.open(filled) as b:
        for label in ("Herr", "Frau", "Ja", "Nein", "Ich möchte den Newsletter erhalten", "Vormittag", "Nachmittag"):
            f = fields[label]
            r = _points(analysis, f)
            scale = 300 / 72
            before, after = render(a[f.page], 300), render(b[f.page], 300)
            window = (slice(int(r.y0 * scale), int(r.y1 * scale)), slice(int(r.x0 * scale), int(r.x1 * scale)))
            changed = int((before[window] != after[window]).any(axis=2).sum())
            if ANSWERS.get(label):
                assert changed > 40, label
                # the cross is centered: as much ink left as right, above as below
                ys, xs = (before[window] != after[window]).any(axis=2).nonzero()
                assert abs(xs.mean() - (window[1].stop - window[1].start) / 2) < 1.5 * scale
                assert abs(ys.mean() - (window[0].stop - window[0].start) / 2) < 1.5 * scale
            else:
                assert changed == 0, label


def test_text_on_a_rotated_page_reads_upright(filled, analysis):
    field = by_label(analysis.fields)["Kursort"]
    box = _points(analysis, field)
    with pymupdf.open(filled) as doc:
        page = doc[1]
        assert page.rotation == 90
        data = layout.contents_textpage(page).extractDICT()
    lines = [l for b in data["blocks"] for l in b.get("lines", []) if any("Winterthur" in s["text"] for s in l["spans"])]
    assert len(lines) == 1
    dx, dy = lines[0]["dir"]
    assert dx > 0.99 and abs(dy) < 0.01                   # left to right as displayed
    assert pymupdf.Rect(lines[0]["bbox"]).intersects(box)
    assert box.x0 <= lines[0]["bbox"][0] and lines[0]["bbox"][2] <= box.x1


def test_signature_lines_are_found_but_left_empty(filled, analysis):
    field = by_label(analysis.fields)["Unterschrift"]
    assert field.type == "signature"
    assert not _changed(0, _points(analysis, field), filled).any()


def test_text_that_does_not_fit_names_the_field(analysis, tmp_path):
    from pdf_forms import errors
    with pytest.raises(errors.AppError) as caught:
        fill_by_label(FLAT, tmp_path / "out.pdf", analysis, {**ANSWERS, "PLZ": "8001 Zürich", "Vorname": "x" * 400})
    problems = caught.value.details["fields"]
    fields = by_label(analysis.fields)
    assert set(problems) == {fields["PLZ"].id, fields["Vorname"].id}
    assert "Kästchen" in problems[fields["PLZ"].id] and "zu lang" in problems[fields["Vorname"].id]
    assert not (tmp_path / "out.pdf").exists()


# --- detection on small pages drawn for one case each ----------------------

def _detect(page: pymupdf.Page):
    phrases, _ = layout.page_text(page)
    gray, scale = raster.render_gray(page)
    fields = detect.build(raster.detect(gray, scale), phrases, 0, page.rect.width, page.rect.height)
    return fields, lambda f: pymupdf.Rect(pdfdoc.denormalize(page, f.bbox))


def test_round_options_on_a_row_are_a_radio_group():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 104), "Zahlung:", fontsize=10)
    for x, label in ((150, "Rechnung"), (250, "Karte"), (330, "Bar")):
        page.draw_circle((x, 100), 5, width=0.8)
        page.insert_text((x + 10, 104), label, fontsize=10)
    fields, _ = _detect(page)
    assert [(f.type, f.label, f.group) for f in fields] == [
        ("radio", "Rechnung", "Zahlung"), ("radio", "Karte", "Zahlung"), ("radio", "Bar", "Zahlung")]


def test_box_with_its_label_inside_leaves_the_label_alone():
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(72, 100, 400, 170), width=0.8)
    page.insert_text((76, 112), "Besondere Wünsche", fontsize=8)
    page.draw_rect(pymupdf.Rect(72, 200, 400, 260), width=0.8)
    page.insert_textbox(pymupdf.Rect(76, 204, 396, 256), "Bitte beachten Sie die Hinweise auf der Rückseite. "
                        "Dieser Kasten enthält nur Text und ist kein Feld zum Ausfüllen.", fontsize=9)
    fields, rect = _detect(page)
    assert [(f.type, f.label) for f in fields] == [("multiline", "Besondere Wünsche")]
    assert 113 <= rect(fields[0]).y0 <= 118 and rect(fields[0]).y1 <= 170


def test_empty_table_cells_take_the_column_header_as_label():
    doc = pymupdf.open()
    page = doc.new_page()
    xs, ys = (72, 250, 400, 523), (100, 120, 140, 160)
    for y0, y1 in zip(ys, ys[1:]):
        for x0, x1 in zip(xs, xs[1:]):
            page.draw_rect(pymupdf.Rect(x0, y0, x1, y1), width=0.8)
    for x, text in zip(xs, ("Name", "Geburtsdatum", "Wohnort")):
        page.insert_text((x + 4, 114), text, fontsize=10)
    fields, _ = _detect(page)
    assert [(f.type, f.label) for f in fields] == [
        ("text", "Name"), ("date", "Geburtsdatum"), ("text", "Wohnort"),
        ("text", "Name (2)"), ("date", "Geburtsdatum (2)"), ("text", "Wohnort (2)")]


def test_page_without_lines_or_boxes_has_no_fields():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 523, 300), "Ein Brief ohne Formular. " * 30, fontsize=11)
    page.draw_line((72, 320), (523, 320), width=1)
    assert _detect(page)[0] == []
