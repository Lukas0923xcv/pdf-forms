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


# --------------------------------------------------------------------------
# Flat fixture: a form without form fields, drawn with lines and text
# --------------------------------------------------------------------------

class _Flat:
    """Draws a page and records where a person would write, as the truth the
    detection is tested against. Coordinates are points on the page as it is
    displayed."""

    def __init__(self, page, number, truth):
        self.page = page
        self.number = number
        self.truth = truth

    def text(self, x, y, s, size=10, font="helv"):
        self.page.insert_text((x, y), s, fontsize=size, fontname=font, encoding=pymupdf.TEXT_ENCODING_LATIN)

    def expect(self, kind, type_, label, box, **extra):
        self.truth.append({"page": self.number, "kind": kind, "type": type_, "label": label,
                           "box": [round(v, 2) for v in box], **extra})

    def line(self, x0, x1, y, type_="text", label="", dashes=None, **extra):
        """A line to write on. The truth box is the line itself."""
        self.page.draw_line((x0, y), (x1, y), width=0.6, dashes=dashes)
        if label is not None:
            self.expect("line", type_, label, (x0, y, x1, y), **extra)

    def square(self, x, y, side, type_, label, **extra):
        self.page.draw_rect((x, y, x + side, y + side), width=0.6)
        self.expect("check", type_, label, (x, y, x + side, y + side), **extra)

    def box(self, rect, type_, label, **extra):
        self.page.draw_rect(rect, width=0.6)
        self.expect("box", type_, label, rect, **extra)


def _flat_page_1(page, truth):
    f = _Flat(page, 0, truth)
    f.text(72, 70, "Kursanmeldung Erste Hilfe", 16)
    # underlined heading: the line belongs to the text, it is not a field
    f.text(72, 100, "Angaben zur Person", 11)
    page.draw_line((72, 102.5), (171, 102.5), width=0.6)

    f.text(72, 130, "Name:")
    f.line(110, 290, 132, label="Name")
    f.text(310, 130, "Vorname:")
    f.line(362, 523, 132, label="Vorname")

    f.text(72, 154, "Strasse, Nr.")                      # label above the line
    f.line(72, 523, 176, label="Strasse, Nr")

    f.text(72, 205, "PLZ")
    cells = [(110 + 15 * i, 192, 124 + 15 * i, 208) for i in range(4)]
    for c in cells:
        page.draw_rect(c, width=0.6)
    f.expect("cells", "text", "PLZ", (110, 192, 169, 208), cells=[list(c) for c in cells])
    f.text(190, 205, "Ort:")
    f.line(215, 523, 207, label="Ort")

    f.text(72, 235, "Geburtsdatum: " + "_" * 18)        # typed underscores, drawn 1.5 pt below the baseline
    start = 72 + pymupdf.get_text_length("Geburtsdatum: ", "helv", 10)
    f.expect("line", "date", "Geburtsdatum", (start, 236.5, start + 18 * 5.56, 236.5))
    f.text(72, 262, "Telefon " + "." * 50)               # typed dot leader
    start = 72 + pymupdf.get_text_length("Telefon ", "helv", 10)
    f.expect("line", "text", "Telefon", (start, 262, start + 50 * 2.78, 262))

    f.text(72, 296, "Anrede")                            # labels right of the boxes
    f.square(150, 287, 10, "radio", "Herr", group="Anrede")
    f.text(165, 296, "Herr")
    f.square(215, 287, 10, "radio", "Frau", group="Anrede")
    f.text(230, 296, "Frau")

    f.text(72, 318, "Mitglied im Verein?")               # labels left of the boxes
    f.text(200, 318, "Ja")
    f.square(215, 309, 10, "radio", "Ja", group="Mitglied im Verein?")
    f.text(250, 318, "Nein")
    f.square(275, 309, 10, "radio", "Nein", group="Mitglied im Verein?")

    f.square(72, 337, 10, "checkbox", "Ich möchte den Newsletter erhalten")
    f.text(88, 346, "Ich möchte den Newsletter erhalten")
    f.text(72, 366, "o", 11, "zadb")                     # a checkbox typed as a glyph
    f.expect("check", "checkbox", "Ich akzeptiere die Teilnahmebedingungen", (72.4, 357.9, 80.3, 365.8),
             required=True)
    f.text(88, 366, "Ich akzeptiere die Teilnahmebedingungen *")

    # a table with the labels in the left column
    rows = [("E-Mail", 385), ("Beruf", 405), ("Arbeitgeber", 425)]
    for name, y in rows:
        page.draw_rect((72, y, 200, y + 20), width=0.6)
        f.text(77, y + 14, name)
        f.box((200, y, 523, y + 20), "text", name)

    f.text(72, 478, "Bemerkungen:")                      # ruled lines, the first one shorter
    f.line(150, 523, 480, label=None)
    f.line(72, 523, 498, label=None)
    f.line(72, 523, 516, label=None)
    f.expect("rules", "multiline", "Bemerkungen", (72, 480, 523, 516),
             rules=[[150, 523, 480], [72, 523, 498], [72, 523, 516]])

    f.text(72, 548, "Begründung der Anmeldung")
    f.box((72, 554, 523, 620), "multiline", "Begründung der Anmeldung")

    # a rule across the page that separates two sections
    page.draw_line((72, 640), (523, 640), width=1.2)
    f.text(72, 660, "Bestätigung", 11)
    f.text(72, 676, "Ich bestätige, dass die Angaben vollständig und richtig sind.")

    f.line(72, 250, 730, label="Ort, Datum")             # captions below the lines
    f.text(72, 741, "Ort, Datum", 8)
    f.line(300, 523, 730, type_="signature", label="Unterschrift")
    f.text(300, 741, "Unterschrift", 8)
    f.text(72, 800, "Seite 1 von 2", 8)


def _flat_page_2(page, truth):
    """Landscape content. It ends up on a portrait page with /Rotate."""
    f = _Flat(page, 1, truth)
    f.text(60, 60, "Kursdaten", 16)
    f.text(60, 110, "Kursort:")
    f.line(120, 400, 112, label="Kursort")
    f.text(430, 110, "Kursdatum:")
    f.line(495, 780, 112, type_="date", label="Kursdatum")
    f.square(60, 141, 10, "checkbox", "Vormittag")
    f.text(76, 150, "Vormittag")
    f.square(160, 141, 10, "checkbox", "Nachmittag")
    f.text(176, 150, "Nachmittag")
    f.text(60, 200, "Notfallkontakt (Name und Telefon)")
    f.box((60, 206, 780, 232), "text", "Notfallkontakt (Name und Telefon)")
    f.text(60, 560, "Seite 2 von 2", 8)


def make_flat(path: Path) -> list[dict]:
    truth: list[dict] = []
    doc = pymupdf.open()
    _flat_page_1(doc.new_page(width=A4.width, height=A4.height), truth)

    landscape = pymupdf.open()
    _flat_page_2(landscape.new_page(width=A4.height, height=A4.width), truth)
    page = doc.new_page(width=A4.width, height=A4.height)
    page.show_pdf_page(page.rect, landscape, 0, rotate=90)
    page.set_rotation(90)
    landscape.close()

    doc.set_metadata({"title": "Kursanmeldung", "producer": "pdf-forms fixtures"})
    doc.save(path, garbage=3, deflate=True, no_new_id=True)
    doc.close()
    return truth


def make_scanned(path: Path, source: Path) -> None:
    """A scan of the first page of the flat form: the page is one grey JPEG
    and has no text layer, the way a scanner without OCR writes it."""
    with pymupdf.open(source) as form:
        pix = form[0].get_pixmap(dpi=110, colorspace=pymupdf.csGRAY, alpha=False)
    doc = pymupdf.open()
    page = doc.new_page(width=A4.width, height=A4.height)
    page.insert_image(page.rect, stream=pix.tobytes("jpg", jpg_quality=70))
    doc.set_metadata({"title": "Scan", "producer": "pdf-forms fixtures"})
    doc.save(path, garbage=3, deflate=True, no_new_id=True)
    doc.close()


def main() -> None:
    make_acroform(HERE / "acroform.pdf")
    truth = make_flat(HERE / "flat.pdf")
    (HERE / "flat_truth.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    make_scanned(HERE / "scanned.pdf", HERE / "flat.pdf")
    for name in ("acroform.pdf", "flat.pdf", "flat_truth.json", "scanned.pdf"):
        print("wrote", HERE / name)


if __name__ == "__main__":
    main()
