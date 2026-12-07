"""Text layout for values that are drawn onto a page."""

from __future__ import annotations

import pymupdf
import pytest

from pdf_forms import overlay


def test_text_sits_above_the_line_and_inside_the_box():
    box = pymupdf.Rect(100, 100, 300, 114)       # the line is the bottom edge
    [line] = overlay.layout_single("Jürg Äbi-Gygax", box)
    assert line.size == pytest.approx(11.0)
    descender = line.baseline + overlay.DESCENT * line.size
    cap_top = line.baseline - overlay.CAP_ASCENT * line.size
    assert descender <= box.y1 - 0.5
    assert cap_top >= box.y0
    assert line.x == box.x0 + overlay.PAD_X


def test_font_follows_the_box_height_up_to_11_pt():
    assert overlay.layout_single("x", pymupdf.Rect(0, 0, 200, 40))[0].size == pytest.approx(11.0)
    small = overlay.layout_single("x", pymupdf.Rect(0, 0, 200, 9))[0]
    assert small.size == pytest.approx(9 / 1.19, abs=0.01)


def test_long_text_shrinks_to_fit_the_width():
    box = pymupdf.Rect(0, 0, 120, 14)
    text = "Bahnhofstrasse 117, Postfach"
    [line] = overlay.layout_single(text, box)
    assert line.size < 11
    assert overlay.measure(text, line.size) <= box.width - 2 * overlay.PAD_X + 0.01


def test_text_that_cannot_fit_is_refused():
    with pytest.raises(overlay.TextError) as info:
        overlay.layout_single("Ein sehr langer Text, der in dieses Feld sicher nicht hineinpasst", pymupdf.Rect(0, 0, 60, 14))
    assert info.value.reason == "ist zu lang für das Feld"
    with pytest.raises(overlay.TextError):
        overlay.layout_single("x", pymupdf.Rect(0, 0, 200, 3))


def test_multiline_wraps_and_stays_inside_the_box():
    box = pymupdf.Rect(50, 200, 250, 260)
    text = "Erste Zeile.\nEin längerer Absatz, der umbrochen werden muss, weil er nicht auf eine Zeile passt."
    lines = overlay.layout_multiline(text, box)
    assert len(lines) >= 3
    assert lines[0].text == "Erste Zeile."
    for line in lines:
        assert overlay.measure(line.text, line.size) <= box.width - 2 * overlay.PAD_X + 0.01
        assert line.baseline - overlay.CAP_ASCENT * line.size >= box.y0
        assert line.baseline + overlay.DESCENT * line.size <= box.y1


def test_multiline_shrinks_until_the_text_fits():
    box = pymupdf.Rect(0, 0, 150, 30)
    lines = overlay.layout_multiline("eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf", box)
    assert lines[0].size < 11
    with pytest.raises(overlay.TextError):
        overlay.layout_multiline("Wort " * 400, box)


def test_multiline_on_ruled_lines_puts_one_text_line_on_each_rule():
    box = pymupdf.Rect(50, 100, 300, 160)
    rules = [(130.0, 300.0, 120.0), (50.0, 300.0, 140.0), (50.0, 300.0, 160.0)]
    lines = overlay.layout_multiline("eins\nzwei\ndrei", box, rules=rules)
    assert [line.text for line in lines] == ["eins", "zwei", "drei"]
    for line, (x0, _x1, y) in zip(lines, rules):
        assert y - 4 < line.baseline < y
        assert line.x == x0 + overlay.PAD_X


def test_text_on_ruled_lines_wraps_to_the_length_of_each_rule():
    box = pymupdf.Rect(50, 100, 300, 160)
    rules = [(230.0, 300.0, 120.0), (50.0, 300.0, 140.0), (50.0, 300.0, 160.0)]
    text = "Ich komme mit dem Zug und brauche einen Parkplatz für das Velo."
    lines = overlay.layout_multiline(text, box, rules=rules)
    assert " ".join(line.text for line in lines) == text
    for line, (x0, x1, _y) in zip(lines, rules):
        assert x0 <= line.x and line.x + overlay.measure(line.text, line.size) <= x1
    # the short first rule takes less text than the full ones
    assert len(lines[0].text) < len(lines[1].text)


def test_comb_cells_take_one_character_each():
    cells = [pymupdf.Rect(100 + 15 * i, 50, 114 + 15 * i, 64) for i in range(4)]
    lines = overlay.layout_cells("8001", cells)
    assert [line.text for line in lines] == list("8001")
    for line, cell in zip(lines, cells):
        assert cell.x0 < line.x < cell.x1
    # separators are dropped if the value would not fit otherwise
    assert [line.text for line in overlay.layout_cells("80-01", cells)] == list("8001")
    with pytest.raises(overlay.TextError):
        overlay.layout_cells("80011", cells)


def test_dates():
    assert overlay.format_date("1988-03-07") == "07.03.1988"
    assert overlay.format_date("7.3.1988") == "07.03.1988"
    assert overlay.format_date("1988-03-07", "d.m.yy") == "7.3.88"
    assert overlay.format_date("1988-03-07", "mm/dd/yyyy") == "03/07/1988"
    assert overlay.format_date("1988-03-07", "d-mmm-yyyy") == "7-Mar-1988"
    for bad in ("", "gestern", "1988-13-01", "31.02.2020", "1988/03/07"):
        with pytest.raises(overlay.TextError):
            overlay.format_date(bad)
    assert overlay.parse_date("07.03.1988", "dd.mm.yyyy") == "1988-03-07"
    assert overlay.parse_date("03/07/1988", "mm/dd/yyyy") == "1988-03-07"
    assert overlay.parse_date("7-Mar-1988", "d-mmm-yyyy") == "1988-03-07"
    assert overlay.parse_date("7.3.88", "d.m.yy") == "1988-03-07"
    assert overlay.parse_date("im März", "dd.mm.yyyy") is None


def test_values_are_cleaned():
    assert overlay.clean_text("  Müller\t​x\x07 ") == "Müller x"
    assert overlay.clean_text("a\r\nb\rc", multiline=True) == "a\nb\nc"
    assert overlay.clean_text("a\nb") == "a b"


def test_fonts_by_script():
    assert overlay.split_runs("Zürich") == [("helv", "Zürich")]
    assert overlay.is_plain("Zürich") and not overlay.is_plain("Łódź")
    assert overlay.split_runs("Łódź Ωμέγα Жук") == [("helv", "Łódź Ωμέγα Жук")]
    assert [key for key, _ in overlay.split_runs("東京 Tokyo")] == ["cjk", "helv"]
    with pytest.raises(overlay.TextError):
        overlay.split_runs("\U0001F600")


def test_width_measurement_matches_the_rendered_text():
    doc = pymupdf.open()
    page = doc.new_page()
    text = "Müller-Äbi, Zürich"
    page.insert_text((72, 100), text, fontname="helv", fontsize=11)
    x0, _, x1, _ = page.get_text("words")[0][:4]
    last = page.get_text("words")[-1]
    assert last[2] - x0 == pytest.approx(overlay.measure(text, 11), abs=0.5)
    doc.close()


def test_font_is_listed_on_the_page_when_only_a_nested_form_uses_its_name():
    from pdf_forms import layout
    source = pymupdf.open()
    source.new_page().insert_text((72, 100), "Formular", fontname="helv")
    doc = pymupdf.open()
    page = doc.new_page()
    page.show_pdf_page(page.rect, source, 0)
    assert [f[4] for f in page.get_fonts()] == ["helv"]                 # inside the form XObject only
    assert doc.xref_get_key(page.xref, "Resources/Font")[0] == "null"

    writer = overlay.PageWriter(page)
    writer.lines([overlay.Line("Güggi", 100, 200, 11)])
    writer.commit()
    assert "/helv" in doc.xref_get_key(page.xref, "Resources/Font")[1]
    # A font that the page does not list has no encoding: ü would come out as U+FFFD.
    assert "Güggi" in layout.plain_text(page).split()


def test_other_font_under_the_name_helv_is_not_used():
    doc = pymupdf.open()
    page = doc.new_page()
    serif = page.insert_font(fontname="serif", fontbuffer=pymupdf.Font("tiro").buffer)
    resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
    doc.xref_set_key(resources, "Font", f"<</helv {serif} 0 R>>")
    assert [(f[4], "Roman" in f[3]) for f in page.get_fonts()] == [("helv", True)]
    writer = overlay.PageWriter(page)
    writer.lines([overlay.Line("Zürich", 100, 200, 11)])
    writer.commit()
    spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
    assert [(s["text"], "Nimbus" in s["font"]) for s in spans] == [("Zürich", True)]


def test_long_word_without_spaces_is_broken_in_linear_time():
    import time

    box = pymupdf.Rect(0, 0, 500, 700)
    word = "Donaudampfschifffahrtsgesellschaftskapitän" * 12
    lines = overlay.layout_multiline(word, box)
    assert "".join(line.text for line in lines) == word
    for line in lines:
        assert overlay.measure(line.text, line.size) <= box.width - 2 * overlay.PAD_X + 0.01
    # 20'000 characters are the limit of a field. Before the fix 800 took 11 seconds.
    started = time.perf_counter()
    with pytest.raises(overlay.TextError):
        overlay.layout_multiline("x" * 20_000, pymupdf.Rect(0, 0, 200, 60))
    assert time.perf_counter() - started < 5
