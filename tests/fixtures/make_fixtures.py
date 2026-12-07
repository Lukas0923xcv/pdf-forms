"""Generate the sample PDFs used by the tests.

Run from the repository root:

    python tests/fixtures/make_fixtures.py

The script writes acroform.pdf, flat.pdf, scanned.pdf and flat_truth.json
next to itself. The PDFs are committed, so the tests do not depend on this
script, only on its output.
"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
A4 = pymupdf.paper_rect("a4")


# --------------------------------------------------------------------------
# AcroForm fixture
# --------------------------------------------------------------------------

def _widget(page, ftype, name, rect, **attrs):
    w = pymupdf.Widget()
    w.field_type = ftype
    w.field_name = name
    w.rect = pymupdf.Rect(rect)
    w.border_color = (0.4, 0.4, 0.4)
    w.border_width = 0.5
    w.text_fontsize = attrs.pop("text_fontsize", 10)
    for key, value in attrs.items():
        setattr(w, key, value)
    return page.add_widget(w).xref


def _radio_group(doc, page, name, options):
    """Build a real radio group: one parent field with one kid per option.

    PyMuPDF creates radio buttons as independent fields, so the parent and the
    per-option appearance state names are wired up by hand.
    """
    kids = []
    for state, rect in options:
        xref = _widget(page, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON, name, rect, field_value=False)
        ap = doc.xref_get_key(xref, "AP/N")[1]
        doc.xref_set_key(xref, "AP/N", ap.replace("/Yes", "/" + state))
        kids.append(xref)
    parent = doc.get_new_xref()
    kid_refs = " ".join(f"{k} 0 R" for k in kids)
    doc.update_object(parent, f"<</FT/Btn/Ff 49152/T({name})/V/Off/Kids[{kid_refs}]>>")
    for xref in kids:
        for key in ("T", "FT", "Ff", "V"):
            doc.xref_set_key(xref, key, "null")
        doc.xref_set_key(xref, "Parent", f"{parent} 0 R")
    cat = doc.pdf_catalog()
    fields = doc.xref_get_key(cat, "AcroForm/Fields")[1]
    for xref in kids:
        fields = fields.replace(f"{xref} 0 R", "")
    fields = fields.rstrip("]") + f" {parent} 0 R]"
    doc.xref_set_key(cat, "AcroForm/Fields", fields)
    return parent


def _shared_field(doc, name, kids):
    """Turn same-named text widgets into the kids of one field, the way a
    form that repeats a field on several pages is built."""
    parent = doc.get_new_xref()
    kid_refs = " ".join(f"{k} 0 R" for k in kids)
    doc.update_object(parent, f"<</FT/Tx/T({name})/Kids[{kid_refs}]>>")
    for xref in kids:
        for key in ("T", "FT"):
            doc.xref_set_key(xref, key, "null")
        doc.xref_set_key(xref, "Parent", f"{parent} 0 R")
    cat = doc.pdf_catalog()
    fields = doc.xref_get_key(cat, "AcroForm/Fields")[1]
    for xref in kids:
        fields = fields.replace(f"{xref} 0 R", "")
    fields = fields.rstrip("]") + f" {parent} 0 R]"
    doc.xref_set_key(cat, "AcroForm/Fields", fields)
    return parent


def make_acroform(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=A4.width, height=A4.height)
    text = pymupdf.TEXT_ENCODING_LATIN

    def label(x, y, s, size=10):
        page.insert_text((x, y), s, fontsize=size, fontname="helv", encoding=text)

    label(72, 80, "Anmeldung Sportverein Zürich", 16)
    label(72, 100, "Bitte füllen Sie alle Felder aus. Grösse und Gewicht sind freiwillig.")

    label(72, 143, "Vorname")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "f1_01[0]", (190, 130, 420, 148))
    label(72, 173, "Nachname *")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "f1_02[0]", (190, 160, 420, 178),
            field_flags=pymupdf.PDF_FIELD_IS_REQUIRED)
    label(72, 203, "Geburtsdatum")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "f1_03[0]", (190, 190, 300, 208),
            script_format='AFDate_FormatEx("dd.mm.yyyy");',
            script_stroke='AFDate_KeystrokeEx("dd.mm.yyyy");')
    label(72, 233, "PLZ")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "f1_04[0]", (190, 220, 250, 238), text_maxlen=4)

    label(72, 263, "Anrede")
    _radio_group(doc, page, "rb_anrede", [("Herr", (190, 252, 202, 264)), ("Frau", (260, 252, 272, 264))])
    label(207, 262, "Herr")
    label(277, 262, "Frau")

    _widget(page, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "cb_news", (190, 282, 202, 294), field_value=False)
    label(207, 292, "Newsletter abonnieren")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "cb_agb", (190, 302, 202, 314), field_value=False,
            field_label="Statuten gelesen", field_flags=pymupdf.PDF_FIELD_IS_REQUIRED)

    _widget(page, pymupdf.PDF_WIDGET_TYPE_COMBOBOX, "dd_kanton", (190, 330, 330, 348),
            choice_values=[("ZH", "Zürich"), ("BE", "Bern"), ("LU", "Luzern")],
            field_label="Kanton")

    label(72, 383, "Bemerkungen")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "f1_05[0]", (190, 370, 520, 440),
            field_flags=pymupdf.PDF_TX_FIELD_IS_MULTILINE)

    label(72, 483, "Interne Nummer")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "intern", (190, 470, 300, 488),
            field_flags=pymupdf.PDF_FIELD_IS_READ_ONLY, field_value="A-17")

    label(72, 560, "Unterschrift")
    sig = _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "sig_1", (190, 520, 420, 570))
    doc.xref_set_key(sig, "FT", "/Sig")
    doc.xref_set_key(sig, "DA", "null")

    label(72, 603, "Mitgliedsnummer")
    nr_1 = _widget(page, pymupdf.PDF_WIDGET_TYPE_TEXT, "mitglied_nr", (190, 590, 300, 608))

    page2 = doc.new_page(width=A4.width, height=A4.height)
    page2.insert_text((72, 80), "Hinweise", fontsize=14, fontname="helv", encoding=text)
    page2.insert_textbox(
        (72, 95, 520, 170),
        "Die Mitgliedschaft beginnt mit der Bestätigung durch den Vorstand. "
        "Änderungen der Adresse sind dem Verein schriftlich mitzuteilen. "
        "Für Rückfragen geben Sie bitte eine Telefonnummer an.",
        fontsize=10, fontname="helv", encoding=text,
    )
    page2.insert_text((72, 203), "Telefon", fontsize=10, fontname="helv", encoding=text)
    _widget(page2, pymupdf.PDF_WIDGET_TYPE_TEXT, "f2_01[0]", (190, 190, 380, 208))
    page2.insert_text((72, 233), "Nachname", fontsize=10, fontname="helv", encoding=text)
    _widget(page2, pymupdf.PDF_WIDGET_TYPE_TEXT, "f1_02[0]", (190, 220, 420, 238),
            field_flags=pymupdf.PDF_FIELD_IS_REQUIRED)

    page2.insert_text((72, 263), "Mitgliedsnummer", fontsize=10, fontname="helv", encoding=text)
    nr_2 = _widget(page2, pymupdf.PDF_WIDGET_TYPE_TEXT, "mitglied_nr", (190, 250, 300, 268))
    _shared_field(doc, "mitglied_nr", [nr_1, nr_2])
    page2.insert_text((72, 293), "Ort", fontsize=10, fontname="helv", encoding=text)
    _widget(page2, pymupdf.PDF_WIDGET_TYPE_TEXT, "ort", (190, 280, 380, 298), field_value="Bern")
    page2.insert_text((72, 323), "Eintritt", fontsize=10, fontname="helv", encoding=text)
    _widget(page2, pymupdf.PDF_WIDGET_TYPE_TEXT, "eintritt", (190, 310, 300, 328), field_value="01.02.2020",
            script_format='AFDate_FormatEx("dd.mm.yyyy");')
    page2.insert_text((72, 358), "Sportart", fontsize=10, fontname="helv", encoding=text)
    _widget(page2, pymupdf.PDF_WIDGET_TYPE_LISTBOX, "lb_sport", (190, 345, 330, 405),
            choice_values=[("fb", "Fussball"), ("te", "Tennis"), ("sw", "Schwimmen"), ("ru", "Rudern")])

    doc.set_metadata({"title": "Anmeldung Sportverein", "producer": "pdf-forms fixtures"})
    doc.save(path, garbage=3, deflate=True, no_new_id=True)
    doc.close()


def main() -> None:
    make_acroform(HERE / "acroform.pdf")
    print("wrote", HERE / "acroform.pdf")


if __name__ == "__main__":
    main()
