"""Generate the two sample PDFs that visitors can download to try the app.

Run from the repository root:

    python scripts/make_samples.py

The PDFs are written to pdf_forms/static/beispiele and committed. The form
without fields is the flat test fixture with its own title.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "pdf_forms" / "static" / "beispiele"
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

from make_fixtures import A4, _radio_group, _widget, make_flat  # noqa: E402

TEXT = pymupdf.PDF_WIDGET_TYPE_TEXT
META = {"title": "", "author": "", "subject": "Beispiel zum Ausprobieren", "creator": "", "producer": "PDF-Formulare"}


def make_with_fields(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=A4.width, height=A4.height)

    def label(x, y, s, size=10):
        page.insert_text((x, y), s, fontsize=size, fontname="helv", encoding=pymupdf.TEXT_ENCODING_LATIN)

    label(72, 80, "Anmeldung Velokurs", 16)
    label(72, 100, "Beispielformular mit Formularfeldern. Mit * markierte Felder sind Pflichtfelder.")

    rows = [("Vorname *", "vorname", True, 470), ("Nachname *", "nachname", True, 470),
            ("Strasse und Nr.", "strasse", False, 470), ("PLZ", "plz", False, 250), ("Ort", "ort", False, 470)]
    y = 140
    for text, name, required, right in rows:
        label(72, y + 13, text)
        _widget(page, TEXT, name, (200, y, right, y + 18),
                field_flags=pymupdf.PDF_FIELD_IS_REQUIRED if required else 0,
                **({"text_maxlen": 4} if name == "plz" else {}))
        y += 30
    label(72, y + 13, "Geburtsdatum")
    _widget(page, TEXT, "geburtsdatum", (200, y, 300, y + 18),
            script_format='AFDate_FormatEx("dd.mm.yyyy");', script_stroke='AFDate_KeystrokeEx("dd.mm.yyyy");')
    y += 30
    label(72, y + 13, "E-Mail")
    _widget(page, TEXT, "email", (200, y, 470, y + 18))
    y += 40

    label(72, y + 10, "Kursniveau")
    _radio_group(doc, page, "niveau", [("Einsteiger", (200, y, 212, y + 12)),
                                      ("Fortgeschrittene", (300, y, 312, y + 12))])
    label(217, y + 10, "Einsteiger")
    label(317, y + 10, "Fortgeschrittene")
    y += 30

    label(72, y + 13, "Kursort")
    _widget(page, pymupdf.PDF_WIDGET_TYPE_COMBOBOX, "kursort", (200, y, 340, y + 18),
            choice_values=[("ZH", "Zürich"), ("BE", "Bern"), ("LU", "Luzern"), ("SG", "St. Gallen")])
    y += 36

    _widget(page, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "eigenes_velo", (200, y, 212, y + 12), field_value=False)
    label(217, y + 10, "Ich bringe ein eigenes Velo mit")
    y += 30

    label(72, y + 13, "Bemerkungen")
    _widget(page, TEXT, "bemerkungen", (200, y, 520, y + 70), field_flags=pymupdf.PDF_TX_FIELD_IS_MULTILINE)
    y += 90

    _widget(page, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "bedingungen", (200, y, 212, y + 12), field_value=False,
            field_flags=pymupdf.PDF_FIELD_IS_REQUIRED)
    label(217, y + 10, "Ich akzeptiere die Kursbedingungen *")

    doc.set_metadata({**META, "title": "Anmeldung Velokurs"})
    doc.save(path, garbage=3, deflate=True, no_new_id=True)
    doc.close()


def make_without_fields(path: Path) -> None:
    raw = path.with_suffix(".tmp")
    make_flat(raw)
    doc = pymupdf.open(raw)
    doc.set_metadata({**META, "title": "Kursanmeldung Erste Hilfe"})
    doc.save(path, garbage=3, deflate=True, no_new_id=True)
    doc.close()
    raw.unlink()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    make_with_fields(OUT / "beispiel-mit-formularfeldern.pdf")
    make_without_fields(OUT / "beispiel-ohne-formularfelder.pdf")
    for path in sorted(OUT.glob("*.pdf")):
        print("wrote", path)


if __name__ == "__main__":
    main()
