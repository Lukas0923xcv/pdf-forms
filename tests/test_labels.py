"""Which text belongs to which field."""

from __future__ import annotations

import pymupdf

from pdf_forms import labels
from pdf_forms.layout import Phrase


def ph(text, x0, y0, x1, y1):
    size = y1 - y0
    return Phrase(text, x0, y0, x1, y1, size, y1 - 0.22 * size)


def check(x, y, side=10):
    return labels.Target(pymupdf.Rect(x, y, x + side, y + side), "check")


def line(x0, y1, x1, height=14):
    return labels.Target(pymupdf.Rect(x0, y1 - height, x1, y1), "text")


def names(targets, phrases):
    return [phrases[m.phrase].text if m else None for m in labels.match_labels(targets, phrases)]


def test_labels_right_of_checkboxes():
    targets = [check(100, 100), check(150, 100)]
    phrases = [ph("Ja", 114, 100, 126, 110), ph("Nein", 164, 100, 184, 110)]
    assert names(targets, phrases) == ["Ja", "Nein"]


def test_labels_left_of_checkboxes():
    targets = [check(126, 100), check(174, 100)]
    phrases = [ph("Ja", 110, 100, 122, 110), ph("Nein", 150, 100, 170, 110)]
    assert names(targets, phrases) == ["Ja", "Nein"]


def test_label_left_on_the_same_row():
    targets = [line(190, 148, 420), line(190, 178, 420)]
    phrases = [ph("Vorname", 72, 135, 113, 145), ph("Nachname", 72, 165, 127, 175)]
    assert names(targets, phrases) == ["Vorname", "Nachname"]


def test_labels_above_the_lines():
    targets = [line(72, 120, 300), line(72, 160, 300)]
    phrases = [ph("Vorname", 72, 92, 113, 102), ph("Nachname", 72, 132, 127, 142)]
    assert names(targets, phrases) == ["Vorname", "Nachname"]


def test_captions_below_the_lines():
    targets = [line(72, 120, 300), line(72, 160, 300)]
    phrases = [ph("Vorname", 72, 122, 113, 130), ph("Nachname", 72, 162, 127, 170)]
    assert names(targets, phrases) == ["Vorname", "Nachname"]


def test_two_fields_on_one_row_take_the_nearest_label_each():
    targets = [line(110, 120, 250), line(330, 120, 500)]
    phrases = [ph("PLZ", 72, 108, 100, 118), ph("Ort", 300, 108, 322, 118)]
    assert names(targets, phrases) == ["PLZ", "Ort"]


def test_field_without_text_nearby_has_no_label():
    assert names([line(72, 400, 300)], [ph("Titel", 72, 50, 200, 70)]) == [None]


def test_label_decoration_is_removed():
    assert labels.clean_label("Nachname *:") == ("Nachname", True)
    assert labels.clean_label("Geburtsdatum: ......") == ("Geburtsdatum", False)
    assert labels.clean_label("  E-Mail   Adresse ") == ("E-Mail Adresse", False)


def test_technical_field_names_become_readable():
    assert labels.pretty_field_name("form1[0].Page1[0].vorName[0]") == "Vor Name"
    assert labels.pretty_field_name("geburts_datum") == "Geburts datum"
    assert labels.pretty_field_name("") == "Feld"
