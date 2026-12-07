"""AcroForm PDFs: reading the fields, filling them, keeping the document intact."""

from __future__ import annotations

import pymupdf
import pytest

from helpers import (FIXTURES, analyze_file, by_label, fill_by_label, ink, pixels_changed_outside, structure,
                     widget_boxes, widget_values)
from pdf_forms import errors, fill, layout, pdfdoc

SRC = FIXTURES / "acroform.pdf"

ANSWERS = {
    "Vorname": "Jürg Müller-Äbi",
    "Nachname": "Łukasz Čapek",
    "Geburtsdatum": "1988-03-07",
    "PLZ": "8001",
    "Frau": True,
    "Newsletter abonnieren": True,
    "Statuten gelesen": True,
    "Kanton": "ZH",
    "Bemerkungen": "Grüsse aus Zürich.\nZweite Zeile mit € und «Anführungszeichen».",
    "Mitgliedsnummer": "M-0042",
    "Telefon": "+41 44 123 45 67",
    "Sportart": "sw",
}


@pytest.fixture(scope="module")
def analysis():
    return analyze_file(SRC)


@pytest.fixture(scope="module")
def filled(analysis, tmp_path_factory):
    out = tmp_path_factory.mktemp("acro") / "filled.pdf"
    fill_by_label(SRC, out, analysis, ANSWERS)
    return out


@pytest.fixture(scope="module")
def flattened(analysis, tmp_path_factory):
    out = tmp_path_factory.mktemp("acro") / "flat.pdf"
    fill_by_label(SRC, out, analysis, ANSWERS, flatten=True)
    return out


def test_pages_are_recognised_as_acroform(analysis):
    assert [p["kind"] for p in analysis.pages] == ["acroform", "acroform"]


def test_fields_in_reading_order_with_labels_and_types(analysis):
    assert [(f.label, f.type) for f in analysis.fields] == [
        ("Vorname", "text"),
        ("Nachname", "text"),
        ("Geburtsdatum", "date"),
        ("PLZ", "text"),
        ("Herr", "radio"),
        ("Frau", "radio"),
        ("Newsletter abonnieren", "checkbox"),
        ("Statuten gelesen", "checkbox"),
        ("Kanton", "select"),
        ("Bemerkungen", "multiline"),
        ("Unterschrift", "signature"),
        ("Mitgliedsnummer", "text"),
        ("Telefon", "text"),
        ("Ort", "text"),
        ("Eintritt", "date"),
        ("Sportart", "select"),
    ]


def test_field_properties(analysis):
    f = by_label(analysis.fields)
    assert f["Nachname"].required and not f["Vorname"].required
    assert f["Statuten gelesen"].required
    assert f["PLZ"].max_length == 4
    assert f["Geburtsdatum"].date_format == "dd.mm.yyyy"
    assert f["Herr"].group == f["Frau"].group == "Anrede"
    assert (f["Herr"].on_state, f["Frau"].on_state) == ("Herr", "Frau")
    assert f["Kanton"].options == [
        {"value": "ZH", "label": "Zürich"},
        {"value": "BE", "label": "Bern"},
        {"value": "LU", "label": "Luzern"},
    ]
    assert all(x.source == "acroform" for x in analysis.fields)
    # read-only fields are not offered
    assert "intern" not in {x.name for x in analysis.fields}


def test_repeated_fields_are_shown_once(analysis):
    f = by_label(analysis.fields)
    # two separate fields with the same name, and one field with two widgets
    assert [m[0] for m in f["Nachname"].mirrors] == [1]
    assert [m[0] for m in f["Mitgliedsnummer"].mirrors] == [1]
    assert sum(1 for x in analysis.fields if x.name == "f1_02[0]") == 1


def test_existing_values_are_read(analysis):
    f = by_label(analysis.fields)
    assert analysis.initial == {f["Ort"].id: "Bern", f["Eintritt"].id: "2020-02-01"}


def test_values_are_stored_in_the_fields(filled):
    assert widget_values(filled) == {
        "f1_01[0]": ["Jürg Müller-Äbi"],
        "f1_02[0]": ["Łukasz Čapek", "Łukasz Čapek"],
        "f1_03[0]": ["07.03.1988"],
        "f1_04[0]": ["8001"],
        "rb_anrede": ["Off", "Frau"],
        "cb_news": ["Yes"],
        "cb_agb": ["Yes"],
        "dd_kanton": ["ZH"],
        "f1_05[0]": ["Grüsse aus Zürich.\nZweite Zeile mit € und «Anführungszeichen»."],
        "intern": ["A-17"],
        "sig_1": [""],
        "mitglied_nr": ["M-0042", "M-0042"],
        "f2_01[0]": ["+41 44 123 45 67"],
        "ort": ["Bern"],
        "eintritt": ["01.02.2020"],
        "lb_sport": ["sw"],
    }


def test_fields_stay_editable(filled):
    with pymupdf.open(SRC) as a, pymupdf.open(filled) as b:
        before = [(w.field_name, w.field_type) for p in a for w in p.widgets()]
        after = [(w.field_name, w.field_type) for p in b for w in p.widgets()]
        assert before == after
        assert b.is_form_pdf


def test_pages_and_original_text_are_unchanged(filled):
    assert structure(filled) == structure(SRC)


def test_original_bytes_are_kept(filled):
    original = SRC.read_bytes()
    assert filled.read_bytes().startswith(original)


def test_nothing_changes_outside_the_fields(filled):
    assert pixels_changed_outside(SRC, filled, widget_boxes(SRC)) == 0


def test_every_widget_of_a_repeated_field_shows_the_value(filled, analysis):
    with pymupdf.open(filled) as doc:
        shown = [doc[n].get_text() for n in range(2)]
    assert "M-0042" in shown[0] and "M-0042" in shown[1]
    assert "Łukasz Čapek" in shown[0] and "Łukasz Čapek" in shown[1]


def test_dropdown_shows_the_label_not_the_export_value(filled):
    with pymupdf.open(filled) as doc:
        words = doc[0].get_text("words")
    texts = [w[4] for w in words]
    assert texts.count("Zürich") == 2          # title and dropdown
    assert "ZH" not in texts


def test_list_box_marks_the_selection(filled, analysis):
    f = by_label(analysis.fields)["Sportart"]
    with pymupdf.open(filled) as doc:
        page = doc[1]
        box = pdfdoc.denormalize(page, f.bbox)
        pix = page.get_pixmap(clip=box, dpi=100)
        colours = {pix.pixel(x, y) for x in range(0, pix.width, 3) for y in range(0, pix.height, 3)}
    assert any(abs(r - 153) < 4 and abs(g - 191) < 4 and abs(b - 217) < 4 for r, g, b in colours)


def test_text_outside_latin_1_is_drawn(filled, analysis):
    f = by_label(analysis.fields)["Nachname"]
    with pymupdf.open(SRC) as doc:
        box = pdfdoc.denormalize(doc[0], f.bbox)
    inner = pymupdf.Rect(box.x0 + 2, box.y0 + 2, box.x1 - 2, box.y1 - 2)
    assert ink(SRC, 0, inner) == 0
    assert ink(filled, 0, inner) > 200


def test_flatten_turns_fields_into_page_content(flattened):
    original = structure(SRC)
    flat = structure(flattened)
    assert [p[:3] for p in flat] == [p[:3] for p in original]
    with pymupdf.open(flattened) as doc:
        assert not any(True for p in doc for _ in p.widgets())
        assert not doc.is_form_pdf
    for (_, _, _, before), (_, _, _, after) in zip(original, flat):
        assert after.startswith(before)
    for expected in ("Jürg Müller-Äbi", "07.03.1988", "8001", "Zürich", "M-0042", "Grüsse aus Zürich."):
        assert expected in flat[0][3]
    for expected in ("Łukasz Čapek", "+41 44 123 45 67", "M-0042", "Bern", "01.02.2020"):
        assert expected in flat[1][3]


def test_flatten_keeps_vector_content(flattened):
    with pymupdf.open(flattened) as doc:
        assert all(not page.get_images() for page in doc)


def test_fields_that_keep_their_value_are_not_touched(analysis, tmp_path):
    out = tmp_path / "few.pdf"
    fill_by_label(SRC, out, analysis, {"Nachname": "Meier", "Statuten gelesen": True})
    changed = []
    with pymupdf.open(SRC) as a, pymupdf.open(out) as b:
        for pa, pb in zip(a, b):
            for wa, wb in zip(pa.widgets(), pb.widgets()):
                same = (a.xref_get_key(wa.xref, "AP") == b.xref_get_key(wb.xref, "AP")
                        and a.xref_get_key(wa.xref, "AS") == b.xref_get_key(wb.xref, "AS"))
                if not same:
                    changed.append(wa.field_name)
    assert changed == ["f1_02[0]", "cb_agb", "f1_02[0]"]


def test_values_can_be_cleared_and_changed(filled, tmp_path):
    again = analyze_file(filled)
    f = by_label(again.fields)
    assert again.initial[f["Vorname"].id] == "Jürg Müller-Äbi"
    assert again.initial[f["Geburtsdatum"].id] == "1988-03-07"
    assert again.initial[f["Frau"].id] is True
    assert again.initial[f["Kanton"].id] == "ZH"
    out = tmp_path / "second.pdf"
    fill_by_label(filled, out, again, {
        "Vorname": "", "Nachname": "Meier", "Herr": True, "Frau": False, "Newsletter abonnieren": False,
        "Kanton": "", "Bemerkungen": "", "Sportart": "", "Geburtsdatum": "",
    })
    values = widget_values(out)
    assert values["f1_01[0]"] == [""]
    assert values["f1_02[0]"] == ["Meier", "Meier"]
    assert values["rb_anrede"] == ["Herr", "Off"]
    assert values["cb_news"] == ["Off"]
    assert values["cb_agb"] == ["Yes"]
    assert values["dd_kanton"] == [""]
    assert values["f1_05[0]"] == [""]
    assert values["f1_03[0]"] == [""]
    assert values["lb_sport"] == [""]
    # a radio group can be switched off entirely
    third = tmp_path / "third.pdf"
    fill_by_label(out, third, analyze_file(out), {"Herr": False})
    assert widget_values(third)["rb_anrede"] == ["Off", "Off"]


def test_disabled_fields_are_left_alone(analysis, tmp_path):
    fields = [type(f)(**{**f.__dict__}) for f in analysis.fields]
    target = by_label(fields)["Vorname"]
    target.enabled = False
    values = fill.prepare(fields, {target.id: "soll nicht erscheinen", by_label(fields)["Nachname"].id: "Meier",
                                   by_label(fields)["Statuten gelesen"].id: True})
    assert target.id not in values
    out = tmp_path / "out.pdf"
    fill.fill_pdf(SRC, out, fields, values)
    assert widget_values(out)["f1_01[0]"] == [""]


def test_validation_names_every_field_at_fault(analysis):
    f = by_label(analysis.fields)
    with pytest.raises(errors.AppError) as info:
        fill.prepare(analysis.fields, {
            f["PLZ"].id: "80011",
            f["Geburtsdatum"].id: "31.02.2020",
            f["Kanton"].id: "XX",
            f["Herr"].id: True,
            f["Frau"].id: True,
            f["Vorname"].id: "Smiley \U0001F600",
        })
    assert info.value.code == "validation" and info.value.status == 422
    problems = info.value.details["fields"]
    assert problems[f["Nachname"].id] == "Bitte ausfüllen."
    assert problems[f["Statuten gelesen"].id] == "Bitte ankreuzen."
    assert problems[f["PLZ"].id] == "Höchstens 4 Zeichen."
    assert problems[f["Geburtsdatum"].id] == "Kein gültiges Datum."
    assert problems[f["Kanton"].id] == "Ungültige Auswahl."
    assert problems[f["Herr"].id] == "Bitte nur eine Option wählen."
    assert "nicht dargestellt" in problems[f["Vorname"].id]
    assert f["Telefon"].id not in problems


def test_dates_are_accepted_in_iso_and_swiss_notation(analysis):
    f = by_label(analysis.fields)
    base = {f["Nachname"].id: "Meier", f["Statuten gelesen"].id: True}
    assert fill.prepare(analysis.fields, {**base, f["Geburtsdatum"].id: "1988-03-07"})[f["Geburtsdatum"].id] == "07.03.1988"
    assert fill.prepare(analysis.fields, {**base, f["Geburtsdatum"].id: "7.3.1988"})[f["Geburtsdatum"].id] == "07.03.1988"


# ---------------------------------------------------------------- problem files

def test_file_that_is_not_a_pdf(tmp_path):
    path = tmp_path / "brief.pdf"
    path.write_text("Sehr geehrte Damen und Herren")
    with pytest.raises(errors.AppError) as info:
        pdfdoc.open_checked(path)
    assert info.value.code == "not_pdf"
    assert info.value.message == "Die Datei ist kein PDF."


def test_damaged_pdf(tmp_path):
    path = tmp_path / "kaputt.pdf"
    path.write_bytes(b"%PDF-1.7\n" + b"\x00garbage" * 50)
    with pytest.raises(errors.AppError) as info:
        doc = pdfdoc.open_checked(path)
        doc.close()
    assert info.value.code in ("damaged_pdf", "empty_pdf")


def _encrypted(tmp_path, permissions, user_pw=""):
    path = tmp_path / "geschuetzt.pdf"
    with pymupdf.open(SRC) as doc:
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw=user_pw,
                 permissions=permissions)
    return path


def test_pdf_that_needs_a_password_is_rejected(tmp_path):
    path = _encrypted(tmp_path, int(pymupdf.PDF_PERM_FORM), user_pw="geheim")
    with pytest.raises(errors.AppError) as info:
        pdfdoc.open_checked(path)
    assert info.value.code == "encrypted_pdf"


def test_pdf_that_forbids_filling_is_rejected(tmp_path):
    path = _encrypted(tmp_path, int(pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_ACCESSIBILITY))
    with pytest.raises(errors.AppError) as info:
        analyze_file(path)
    assert info.value.code == "restricted_pdf"


def test_protected_pdf_that_allows_filling_keeps_its_protection(tmp_path):
    path = _encrypted(tmp_path, int(pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_FORM))
    analysis = analyze_file(path)
    assert not analysis.can_draw
    out = tmp_path / "out.pdf"
    fill_by_label(path, out, analysis, {"Nachname": "Meier", "Statuten gelesen": True, "Kanton": "BE"})
    with pymupdf.open(out) as doc:
        assert doc.metadata["encryption"] and not doc.needs_pass
        assert not doc.permissions & pymupdf.PDF_PERM_MODIFY
    values = widget_values(out)
    assert values["f1_02[0]"] == ["Meier", "Meier"] and values["dd_kanton"] == ["BE"]
    # flattening would change page content, which this file does not allow
    with pytest.raises(errors.AppError) as info:
        fill_by_label(path, tmp_path / "flat.pdf", analysis, {"Nachname": "Meier", "Statuten gelesen": True},
                      flatten=True)
    assert info.value.code == "restricted_pdf"
    assert not (tmp_path / "flat.pdf").exists()


@pytest.mark.parametrize("indirect", [False, True])
def test_xfa_data_is_removed_so_the_values_show(tmp_path, indirect):
    path = tmp_path / "xfa.pdf"
    with pymupdf.open(SRC) as doc:
        cat = doc.pdf_catalog()
        if indirect:
            new = doc.get_new_xref()
            doc.update_object(new, doc.xref_get_key(cat, "AcroForm")[1])
            doc.xref_set_key(cat, "AcroForm", f"{new} 0 R")
            doc.xref_set_key(new, "XFA", "(dummy)")
        else:
            doc.xref_set_key(cat, "AcroForm/XFA", "(dummy)")
        doc.save(path)
    with pymupdf.open(path) as doc:
        assert pdfdoc.has_xfa(doc)
    analysis = analyze_file(path)
    out = tmp_path / "out.pdf"
    fill_by_label(path, out, analysis, {"Nachname": "Meier", "Statuten gelesen": True})
    with pymupdf.open(out) as doc:
        assert not pdfdoc.has_xfa(doc)
        assert doc.is_form_pdf
    assert widget_values(out)["f1_02[0]"] == ["Meier", "Meier"]


def test_dynamic_xfa_form_without_fields_is_rejected(tmp_path):
    path = tmp_path / "xfa_only.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Please wait...")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<</Fields[]/XFA(dummy)>>")
    doc.save(path)
    doc.close()
    with pytest.raises(errors.AppError) as info:
        analyze_file(path)
    assert info.value.code == "xfa_only"


# ------------------------------------------- checkboxes that share one name

def exclusive_checkboxes(path, options, value=None):
    """One field «Kurszeit» with a checkbox widget per (label, on-state)."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    parent = doc.get_new_xref()
    kids = []
    for i, (label, state) in enumerate(options):
        x = 40 + 110 * i
        page.insert_text((x + 18, 60), label, fontsize=10)
        kid, on, off = doc.get_new_xref(), doc.get_new_xref(), doc.get_new_xref()
        for xref, content in ((on, b"0 0 m 12 12 l 0 12 m 12 0 l S"), (off, b"")):
            doc.update_object(xref, "<</Type/XObject/Subtype/Form/BBox[0 0 12 12]>>")
            doc.update_stream(xref, content)
        shown = state if state == value else "Off"
        doc.update_object(kid, f"<</Type/Annot/Subtype/Widget/Parent {parent} 0 R/Rect[{x} 138 {x + 12} 150]/F 4"
                               f"/P {page.xref} 0 R/AS/{shown}/AP<</N<</{state} {on} 0 R/Off {off} 0 R>>>>>>")
        kids.append(kid)
    refs = " ".join(f"{kid} 0 R" for kid in kids)
    doc.update_object(parent, f"<</FT/Btn/T(Kurszeit)/Kids[{refs}]/V/{value or 'Off'}>>")
    doc.xref_set_key(page.xref, "Annots", f"[{refs}]")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields[{parent} 0 R]>>")
    doc.save(path)
    doc.close()


def checkbox_states(path):
    """The value of the field and the state each of its widgets shows."""
    with pymupdf.open(path) as doc:
        widgets = list(doc[0].widgets())
        parent = int(doc.xref_get_key(widgets[0].xref, "Parent")[1].split()[0])
        return doc.xref_get_key(parent, "V")[1], [doc.xref_get_key(w.xref, "AS")[1] for w in widgets]


def tick(src, out, analysis, label=None):
    raw = {f.id: f.label == label for f in analysis.fields}
    fill.fill_pdf(src, out, analysis.fields, fill.prepare(analysis.fields, raw), flatten=False)
    return checkbox_states(out)


def test_checkboxes_with_one_name_and_different_states_are_one_choice(tmp_path):
    src, out = tmp_path / "choice.pdf", tmp_path / "out.pdf"
    exclusive_checkboxes(src, [("Vormittag", "A"), ("Nachmittag", "B")], value="B")
    analysis = analyze_file(src)
    assert [(f.type, f.label, f.group, f.on_state) for f in analysis.fields] == [
        ("radio", "Vormittag", "Kurszeit", "A"), ("radio", "Nachmittag", "Kurszeit", "B")]
    assert [analysis.initial.get(f.id, False) for f in analysis.fields] == [False, True]
    assert tick(src, out, analysis, "Vormittag") == ("/A", ["/A", "/Off"])
    assert tick(src, out, analysis, "Nachmittag") == ("/B", ["/Off", "/B"])
    assert tick(src, out, analysis) == ("/Off", ["/Off", "/Off"])


def test_repeated_state_in_a_choice_is_a_copy_of_the_same_option(tmp_path):
    src, out = tmp_path / "choice.pdf", tmp_path / "out.pdf"
    exclusive_checkboxes(src, [("Vormittag", "A"), ("Nachmittag", "B"), ("Vormittag (Kopie)", "A")])
    analysis = analyze_file(src)
    assert [(f.type, f.label, len(f.mirrors)) for f in analysis.fields] == [
        ("radio", "Vormittag", 1), ("radio", "Nachmittag", 0)]
    assert tick(src, out, analysis, "Vormittag") == ("/A", ["/A", "/Off", "/A"])
    assert tick(src, out, analysis, "Nachmittag") == ("/B", ["/Off", "/B", "/Off"])


def test_checkboxes_with_one_name_and_one_state_stay_one_checkbox(tmp_path):
    src, out = tmp_path / "copies.pdf", tmp_path / "out.pdf"
    exclusive_checkboxes(src, [("Links", "Yes"), ("Rechts", "Yes")])
    analysis = analyze_file(src)
    assert [(f.type, f.label, len(f.mirrors)) for f in analysis.fields] == [("checkbox", "Links", 1)]
    assert tick(src, out, analysis, "Links") == ("/Yes", ["/Yes", "/Yes"])
    assert tick(src, out, analysis) == ("/Off", ["/Off", "/Off"])
