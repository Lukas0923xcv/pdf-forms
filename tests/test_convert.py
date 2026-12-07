"""Conversions and page operations, called directly and through a process
of their own."""

from __future__ import annotations

import io
import socket
import struct
import subprocess
import sys
import zipfile
import zlib

import pymupdf
import pytest

from helpers import ROOT
from pdf_forms import convert, errors, jobs

SAMPLES = ROOT / "pdf_forms" / "static" / "beispiele"
WITH_FIELDS = SAMPLES / "beispiel-mit-formularfeldern.pdf"
FLAT = SAMPLES / "beispiel-ohne-formularfelder.pdf"   # page 2 is stored with /Rotate 90


def texts(path) -> list[str]:
    with pymupdf.open(path) as doc:
        return [" ".join(page.get_text().split()) for page in doc]


def restricted(tmp_path, permissions: int):
    path = tmp_path / "geschuetzt.pdf"
    with pymupdf.open(FLAT) as doc:
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="besitzer", user_pw="",
                 permissions=permissions)
    return path


def jpeg(tmp_path, name="bild.jpg"):
    path = tmp_path / name
    with pymupdf.open(FLAT) as doc:
        doc[0].get_pixmap(dpi=30).save(path)
    return path


def png(tmp_path, name="bild.png"):
    path = tmp_path / name
    with pymupdf.open(FLAT) as doc:
        doc[1].get_pixmap(dpi=30).save(path)
    return path


# ------------------------------------------------------------ PDF to PDF

def test_merge_copies_the_pages_unchanged(tmp_path):
    out = tmp_path / "out.pdf"
    assert convert.merge([FLAT, WITH_FIELDS], out, {}, 10) == {"pages": 3}
    assert [t[:15] for t in texts(out)] == ["Kursanmeldung E", "Kursdaten Kurso", "Anmeldung Velok"]
    with pymupdf.open(out) as doc, pymupdf.open(FLAT) as flat:
        # vector content: no page became an image
        assert all(not page.get_images() for page in doc)
        assert doc[1].rotation == flat[1].rotation == 90
        assert doc[0].rect == flat[0].rect


def test_merge_respects_page_limit_and_protection(tmp_path):
    with pytest.raises(errors.AppError) as info:
        convert.merge([FLAT, WITH_FIELDS], tmp_path / "out.pdf", {}, 2)
    assert info.value.code == "too_many_pages"
    locked = restricted(tmp_path, pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY)
    with pytest.raises(errors.AppError) as info:
        convert.merge([FLAT, locked], tmp_path / "out.pdf", {}, 10)
    assert info.value.code == "assemble_not_allowed"


def test_arrange_reorders_removes_and_adds_rotation(tmp_path):
    out = tmp_path / "out.pdf"
    spec = {"pages": [{"page": 1, "rotate": 90}, {"page": 0, "rotate": 270}]}
    assert convert.arrange([FLAT], out, spec, 10) == {"pages": 2}
    with pymupdf.open(out) as doc:
        assert [page.rotation for page in doc] == [180, 270]
    assert [t[:9] for t in texts(out)] == ["Kursdaten", "Kursanmel"]
    convert.arrange([WITH_FIELDS], out, {"pages": [{"page": 0}]}, 10)
    with pymupdf.open(out) as doc, pymupdf.open(WITH_FIELDS) as original:
        # form fields survive
        assert len(list(doc[0].widgets())) == len(list(original[0].widgets())) > 10


@pytest.mark.parametrize("spec", [
    {}, {"pages": []}, {"pages": [{"page": 2}]}, {"pages": [{"page": -1}]}, {"pages": [{"page": True}]},
    {"pages": [{"page": 0, "rotate": 45}]}, {"pages": [{"page": "0"}]}, {"pages": [{"page": 0}, {"page": 0}]},
])
def test_arrange_refuses_bad_instructions(tmp_path, spec):
    with pytest.raises(errors.AppError) as info:
        convert.arrange([FLAT], tmp_path / "out.pdf", spec, 10)
    assert info.value.code == "invalid_request"


# ---------------------------------------------------------------- images

def test_images_to_pdf_keeps_jpeg_data_as_it_is(tmp_path):
    picture = jpeg(tmp_path)
    out = tmp_path / "out.pdf"
    assert convert.images_to_pdf([picture, png(tmp_path)], out, {"page": "a4"}, 10) == {"pages": 2}
    with pymupdf.open(out) as doc:
        assert doc[0].rect.width == pytest.approx(convert.A4[0], abs=0.01)
        assert doc[0].rect.height == pytest.approx(convert.A4[1], abs=0.01)
        assert doc[1].rect.width > doc[1].rect.height     # landscape picture, landscape page
        xref = doc[0].get_images()[0][0]
        assert doc.xref_get_key(xref, "Filter") == ("name", "/DCTDecode")
        assert doc.xref_stream_raw(xref) == picture.read_bytes()


def test_images_to_pdf_with_page_size_of_the_picture(tmp_path):
    out = tmp_path / "out.pdf"
    convert.images_to_pdf([jpeg(tmp_path)], out, {"page": "image"}, 10)
    with pymupdf.open(out) as doc, pymupdf.open(jpeg(tmp_path, "b.jpg")) as img:
        assert doc[0].rect == img[0].rect


def test_images_are_checked_before_they_are_decoded(tmp_path):
    fake = tmp_path / "bild.jpg"
    fake.write_bytes(b"kein Bild")
    with pytest.raises(errors.AppError) as info:
        convert.images_to_pdf([fake], tmp_path / "out.pdf", {}, 10)
    assert info.value.code == "not_image"
    # a PNG header claiming 400 megapixels
    huge = tmp_path / "riesig.png"
    ihdr = struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0)
    huge.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr
                     + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr)))
    with pytest.raises(errors.AppError) as info:
        convert.images_to_pdf([huge], tmp_path / "out.pdf", {}, 10)
    assert info.value.code == "image_too_large"
    with pytest.raises(errors.AppError) as info:
        convert.images_to_pdf([jpeg(tmp_path)] * 3, tmp_path / "out.pdf", {}, 2)
    assert info.value.code == "too_many_pages"


def test_image_size_reads_png_and_jpeg_headers(tmp_path):
    with pymupdf.open(jpeg(tmp_path)) as img:
        expected = (int(img[0].rect.width), int(img[0].rect.height))
    assert convert.image_size(jpeg(tmp_path)) == expected
    assert convert.image_size(png(tmp_path))[0] > convert.image_size(png(tmp_path))[1]
    (tmp_path / "x.png").write_bytes(b"GIF89a")
    assert convert.image_size(tmp_path / "x.png") is None


def test_pdf_to_images_makes_one_png_per_page(tmp_path):
    out = tmp_path / "out.zip"
    assert convert.pdf_to_images([FLAT], out, {}, 10) == {"pages": 2}
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == ["seite-01.png", "seite-02.png"]
        first = pymupdf.Pixmap(z.read("seite-01.png"))
    assert abs(first.width - 595 * 150 / 72) <= 1 and abs(first.height - 842 * 150 / 72) <= 1
    locked = restricted(tmp_path, pymupdf.PDF_PERM_PRINT)
    with pytest.raises(errors.AppError) as info:
        convert.pdf_to_images([locked], out, {}, 10)
    assert info.value.code == "copy_not_allowed"


# ------------------------------------------------------------------ Word

def test_pdf_to_word_keeps_the_text(tmp_path):
    docx = pytest.importorskip("docx")
    out = tmp_path / "out.docx"
    assert convert.pdf_to_word([FLAT], out, {}, 10) == {"pages": 2}
    text = " ".join(p.text for p in docx.Document(str(out)).paragraphs)
    assert "Kursanmeldung Erste Hilfe" in text
    locked = restricted(tmp_path, pymupdf.PDF_PERM_PRINT)
    with pytest.raises(errors.AppError) as info:
        convert.pdf_to_word([locked], out, {}, 10)
    assert info.value.code == "copy_not_allowed"


def make_docx(path, text="Bestätigung der Anmeldung"):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("Velokurs", 1)
    document.add_paragraph(text)
    document.save(str(path))
    return path


def test_office_files_must_match_their_extension(tmp_path):
    good = make_docx(tmp_path / "a.docx")
    assert convert.office_kind_ok(good)
    renamed = tmp_path / "a.odt"
    renamed.write_bytes(good.read_bytes())
    assert not convert.office_kind_ok(renamed)
    rtf = tmp_path / "a.rtf"
    rtf.write_bytes(b"{\\rtf1\\ansi Hallo}")
    assert convert.office_kind_ok(rtf)
    doc = tmp_path / "a.doc"
    doc.write_bytes(b"{\\rtf1\\ansi Hallo}")
    assert not convert.office_kind_ok(doc)
    with pytest.raises(errors.AppError) as info:
        convert.office_to_pdf([renamed], tmp_path / "out.pdf", {}, 10)
    assert info.value.code == "not_office"


needs_office = pytest.mark.skipif(convert.office_binary() is None, reason="LibreOffice is not installed")


@needs_office
def test_word_to_pdf(tmp_path):
    work = tmp_path / "job"
    work.mkdir()
    source = make_docx(work / "eingabe-01.docx")
    result = jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10)
    assert result == {"ok": True, "pages": 1}
    assert "Bestätigung der Anmeldung" in " ".join(texts(work / "ergebnis.pdf"))


# ---------------------------------------------------------------- process

def test_runner_reports_errors_from_the_process(tmp_path):
    fake = tmp_path / "eingabe-01.pdf"
    fake.write_bytes(b"kein PDF")
    with pytest.raises(errors.AppError) as info:
        jobs.run(tmp_path, "merge", [fake, fake], tmp_path / "ergebnis.pdf", max_pages=10)
    assert info.value.code == "not_pdf" and "kein PDF" in info.value.message


def test_runner_stops_a_conversion_that_takes_too_long(tmp_path):
    with pytest.raises(errors.AppError) as info:
        jobs.run(tmp_path, "pdf-to-images", [FLAT], tmp_path / "ergebnis.zip", max_pages=10, timeout=0.01)
    assert info.value.code == "conversion_timeout"


def test_runner_turns_a_crash_into_a_plain_message(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.sys, "executable", "/bin/false")
    with pytest.raises(errors.AppError) as info:
        jobs.run(tmp_path, "merge", [FLAT, FLAT], tmp_path / "ergebnis.pdf", max_pages=10)
    assert info.value.code == "conversion_failed"


def test_conversion_process_has_no_network():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    code = ("import socket, sys\n"
            "from pdf_forms.convert import _isolate\n"
            "if not _isolate(10): sys.exit(5)\n"
            f"socket.create_connection(('127.0.0.1', {port}), timeout=2)\n")
    try:
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=30)
    finally:
        server.close()
    if result.returncode == 5:
        pytest.skip("the kernel does not allow a network namespace here")
    assert result.returncode == 1 and "Network is unreachable" in result.stderr


# ------------------------------------------------------- page numbers etc.

def test_page_numbers_as_text_also_on_rotated_pages(tmp_path):
    out = tmp_path / "out.pdf"
    convert.page_numbers([FLAT], out, {"style": "seite-n-von-m", "position": "bottom-right", "start": "3"}, 10)
    with pymupdf.open(out) as doc:
        for page, expected in zip(doc, ("Seite 3 von 4", "Seite 4 von 4")):
            hits = page.search_for(expected)
            assert len(hits) == 1
            # bottom right of the page as it is shown, also on the page with /Rotate 90
            box = hits[0] * page.rotation_matrix
            assert box.x1 > page.rect.width - 40 and box.y1 > page.rect.height - 40
            assert not page.get_images()


def test_page_numbers_can_leave_out_the_title_page(tmp_path):
    out = tmp_path / "out.pdf"
    convert.page_numbers([FLAT], out, {"style": "n-von-m", "skip_first": "1"}, 10)
    with pymupdf.open(out) as doc, pymupdf.open(FLAT) as original:
        assert doc[0].get_text() == original[0].get_text()
        assert "1 / 1" in doc[1].get_text()


@pytest.mark.parametrize("form, message", [
    ({"start": "abc"}, "erste Seitenzahl"), ({"size": "99"}, "Schriftgrösse"),
])
def test_page_number_options_are_checked(form, message):
    with pytest.raises(errors.AppError) as info:
        convert.page_number_options(form)
    assert message in info.value.message


def test_watermark(tmp_path):
    out = tmp_path / "out.pdf"
    convert.watermark([FLAT], out, {"text": "ENTWURF", "position": "diagonal", "strength": "light"}, 10)
    with pymupdf.open(out) as doc:
        for page in doc:
            assert "ENTWURF" in page.get_text()
            assert not page.get_images()
        assert "/ca .15" in "".join(doc.xref_object(x) for x in range(1, doc.xref_length()))
    with pytest.raises(errors.AppError):
        convert.watermark_options({"text": "  "})
    with pytest.raises(errors.AppError):
        convert.watermark_options({"text": "x" * 61})


def test_marks_need_permission_to_modify(tmp_path):
    locked = restricted(tmp_path, pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY)
    for tool in (convert.page_numbers, convert.watermark, convert.clean):
        with pytest.raises(errors.AppError) as info:
            tool([locked], tmp_path / "out.pdf", {"text": "x"}, 10)
        assert info.value.code == "modify_not_allowed"


# ------------------------------------------------------------------ split

def test_parse_ranges():
    assert convert.parse_ranges("1-3, 5;8-", 10) == [(1, 3), (5, 5), (8, 10)]
    assert convert.parse_ranges("2–4") == [(2, 4)]
    for bad in ("", "a", "3-1", "0", "1-x"):
        with pytest.raises(errors.AppError):
            convert.parse_ranges(bad)
    with pytest.raises(errors.AppError) as info:
        convert.parse_ranges("1-12", 10)
    assert "nur 10 Seiten" in info.value.message


def test_split_into_a_zip_and_into_one_pdf(tmp_path):
    out = tmp_path / "out.zip"
    assert convert.split([FLAT], out, {"mode": "each", "name": "Kurs"}, 10) == {"pages": 2, "parts": 2}
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == ["Kurs_seiten-1.pdf", "Kurs_seiten-2.pdf"]
        with pymupdf.open(stream=z.read("Kurs_seiten-2.pdf"), filetype="pdf") as part:
            assert part.page_count == 1 and part[0].rotation == 90
    single = tmp_path / "out.pdf"
    convert.split([FLAT], single, {"mode": "ranges", "ranges": "2"}, 10)
    assert texts(single)[0].startswith("Kursdaten")
    with pytest.raises(errors.AppError):
        convert.split([FLAT], out, {"mode": "ranges", "ranges": "3"}, 10)


# -------------------------------------------------------------- passwords

def test_protect_and_unlock(tmp_path):
    locked = tmp_path / "locked.pdf"
    convert.protect([FLAT], locked, {"password": "geheim1", "allow_print": "1"}, 10)
    with pymupdf.open(locked) as doc:
        assert doc.needs_pass and doc.authenticate("geheim1") == 6
    with pymupdf.open(locked) as doc:
        assert doc.authenticate("geheim1") and "AES" in doc.metadata["encryption"]
    with pytest.raises(errors.AppError) as info:
        convert.protect([locked], tmp_path / "twice.pdf", {"password": "geheim1"}, 10)
    assert info.value.code == "encrypted_pdf"

    with pytest.raises(errors.AppError) as info:
        convert.unlock([locked], tmp_path / "open.pdf", {"password": "falsch"}, 10)
    assert info.value.code == "wrong_password"
    opened = tmp_path / "open.pdf"
    convert.unlock([locked], opened, {"password": "geheim1"}, 10)
    with pymupdf.open(opened) as doc:
        assert not doc.needs_pass and not doc.metadata["encryption"] and doc.permissions == -4
    with pytest.raises(errors.AppError) as info:
        convert.unlock([FLAT], tmp_path / "x.pdf", {"password": "x"}, 10)
    assert info.value.code == "not_protected"


def test_restrictions_need_the_owner_password(tmp_path):
    locked = tmp_path / "locked.pdf"
    convert.protect([FLAT], locked, {"password": "oeffnen", "owner_password": "besitzer"}, 10)
    with pytest.raises(errors.AppError) as info:
        convert.unlock([locked], tmp_path / "x.pdf", {"password": "oeffnen"}, 10)
    assert info.value.code == "owner_password_needed"
    convert.unlock([locked], tmp_path / "x.pdf", {"password": "besitzer"}, 10)
    # a PDF that opens without password but has restrictions
    restricted_only = restricted(tmp_path, pymupdf.PDF_PERM_PRINT)
    with pytest.raises(errors.AppError) as info:
        convert.protect([restricted_only], tmp_path / "y.pdf", {"password": "abcd"}, 10)
    assert info.value.code == "already_protected"
    convert.unlock([restricted_only], tmp_path / "y.pdf", {"password": "besitzer"}, 10)
    with pymupdf.open(tmp_path / "y.pdf") as doc:
        assert doc.permissions == -4


def test_protect_options():
    for form in ({"password": "abc"}, {"password": "x" * 101}):
        with pytest.raises(errors.AppError):
            convert.protect_options(form)
    options = convert.protect_options({"password": "abcd", "allow_copy": "1", "allow_print": ""})
    assert options["allow_copy"] and not options["allow_print"]


# --------------------------------------------------------------- cleaning

def test_clean_removes_metadata_and_reports_it(tmp_path):
    source = tmp_path / "meta.pdf"
    with pymupdf.open(FLAT) as doc:
        doc.set_metadata({"author": "Erika Muster", "creator": "Textverarbeitung 7", "title": "Kurs"})
        doc.set_xml_metadata("<x:xmpmeta xmlns:x='adobe:ns:meta/'/>")
        doc.embfile_add("notiz.txt", b"intern")
        doc.save(source)
    with pymupdf.open(source) as doc:
        doc[0].insert_text((50, 50), "Nachtrag")
        doc.saveIncr()
    out = tmp_path / "out.pdf"
    report = convert.clean([source], out, {}, 10)
    assert "Autor: Erika Muster" in report["removed"] and "XMP-Metadaten" in report["removed"]
    assert "Angehängte Dateien: 1" in report["removed"]
    assert any(item.startswith("Frühere Fassungen") for item in report["removed"])
    with pymupdf.open(out) as doc:
        assert not any(v for k, v in doc.metadata.items() if k not in ("format", "encryption"))
        assert doc.embfile_count() == 0 and not doc.get_xml_metadata() and doc.version_count == 1
        assert "Nachtrag" in doc[0].get_text()
    assert b"Erika Muster" not in out.read_bytes()


# ----------------------------------------------------------------- office

def make_xlsx(path, text="Kurs"):
    files = {
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>',
        "_rels/.rels": '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        '<sheet name="Kurs" sheetId="1" r:id="r1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>',
        "xl/worksheets/sheet1.xml": '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{text}</t></is></c><c r="B1"><v>120</v></c></row></sheetData></worksheet>',
    }
    with zipfile.ZipFile(path, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return path


def test_office_kinds_for_spreadsheets_and_slides(tmp_path):
    xlsx = make_xlsx(tmp_path / "a.xlsx")
    assert convert.office_kind_ok(xlsx)
    pptx = tmp_path / "a.pptx"
    pptx.write_bytes(xlsx.read_bytes())
    assert not convert.office_kind_ok(pptx)
    xls = tmp_path / "a.xls"
    xls.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    assert convert.office_kind_ok(xls)


@needs_office
def test_spreadsheet_to_pdf(tmp_path):
    work = tmp_path / "job"
    work.mkdir()
    source = make_xlsx(work / "eingabe-01.xlsx")
    jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10)
    text = " ".join(texts(work / "ergebnis.pdf"))
    assert "Kurs" in text and "120" in text


def test_options_reach_the_process(tmp_path):
    jobs.run(tmp_path, "page-numbers", [FLAT], tmp_path / "ergebnis.pdf", options={"style": "seite-n"}, max_pages=10)
    assert "Seite 2" in texts(tmp_path / "ergebnis.pdf")[1]
    # the job, with its passwords, is never written to a file
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ergebnis.pdf", "home"]


# ------------------------------------------------ text, signature, redaction

def rotated_pdf(tmp_path, rotation=90):
    """One A4 page with a word near the top left of the page as shown, a
    frame along the page edge, and the given rotation."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(5, 5, 590, 837), color=(0, 0, 1))
    page.insert_text((100, 100), "GEHEIM bleibt", fontsize=20)
    page.set_rotation(rotation)
    path = tmp_path / "gedreht.pdf"
    doc.save(path)
    return path


def shown_words(page):
    from pdf_forms.layout import contents_textpage
    return {w[4]: pymupdf.Rect(w[:4]) for w in contents_textpage(page).extractWORDS()}


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_place_writes_upright_into_the_box_shown(tmp_path, rotation):
    source = rotated_pdf(tmp_path, rotation)
    sig = tmp_path / "bild-01.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 50), True)
    pix.clear_with(0)
    pix.set_alpha(bytes([255 if x < 100 else 0 for y in range(50) for x in range(200)]))
    pix.set_rect(pymupdf.IRect(0, 0, 100, 50), (200, 0, 0, 255))
    pix.save(sig)
    items = [{"type": "text", "page": 0, "rect": [0.5, 0.5, 0.9, 0.6], "text": "Ort Datum", "size": 12},
             {"type": "image", "page": 0, "rect": [0.1, 0.7, 0.5, 0.8], "image": 0}]
    convert.place([source, sig], tmp_path / "out.pdf", {"items": items}, 100)
    with pymupdf.open(tmp_path / "out.pdf") as doc:
        page = doc[0]
        width, height = page.rect.width, page.rect.height
        words = shown_words(page)
        box = pymupdf.Rect(0.5 * width, 0.5 * height, 0.9 * width, 0.6 * height) + (-2, -2, 2, 2)
        assert words["Ort"] in box and words["Datum"] in box
        # upright: the words run from left to right on the page as shown
        assert words["Ort"].x1 < words["Datum"].x0 and words["Ort"].height < 20
        pix = page.get_pixmap(dpi=72)
        scale = pix.width / width
        # the red half of the signature is on the left of its box, the
        # transparent half shows the white page
        y = int(0.75 * height * scale)
        left, right = int(0.2 * width * scale), int(0.4 * width * scale)
        assert pix.pixel(left, y)[0] > 150 and pix.pixel(left, y)[1] < 80
        assert pix.pixel(right, y) == (255, 255, 255)
        assert "GEHEIM" in words


def test_place_refuses_text_that_does_not_fit_and_bad_pictures(tmp_path):
    source = rotated_pdf(tmp_path, 0)
    items = [{"type": "text", "page": 0, "rect": [0.1, 0.1, 0.12, 0.105], "text": "Sehr langer Text " * 5, "size": 12}]
    with pytest.raises(errors.AppError) as info:
        convert.place([source], tmp_path / "out.pdf", {"items": items}, 100)
    assert "Seite 1" in info.value.message
    fake = tmp_path / "bild-01.png"
    fake.write_bytes(b"\x89PNG\r\n\x1a\nkaputt")
    items = [{"type": "image", "page": 0, "rect": [0.1, 0.1, 0.3, 0.2], "image": 0}]
    with pytest.raises(errors.AppError) as info:
        convert.place([source, fake], tmp_path / "out.pdf", {"items": items}, 100)
    assert info.value.code == "not_image"


@pytest.mark.parametrize("rotation", [0, 90])
def test_redact_removes_text_fields_and_links_under_the_box_only(tmp_path, rotation):
    doc = pymupdf.open(rotated_pdf(tmp_path, 0))
    page = doc[0]
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(95, 80, 180, 105), "uri": "https://example.org"})
    for name, rect, value in (("geheim", pymupdf.Rect(100, 300, 300, 320), "Kontonummer"),
                              ("offen", pymupdf.Rect(100, 500, 300, 520), "bleibt")):
        widget = pymupdf.Widget()
        widget.field_name, widget.field_type, widget.rect = name, pymupdf.PDF_WIDGET_TYPE_TEXT, rect
        widget.field_value = value
        page.add_widget(widget)
    page.set_rotation(rotation)
    # an earlier version of the page stays in the file with an incremental save
    doc.save(tmp_path / "in.pdf")
    doc.close()
    with pymupdf.open(tmp_path / "in.pdf") as doc:
        page = doc[0]
        width, height = page.rect.width, page.rect.height
        word = shown_words(page)["GEHEIM"]
        field = pymupdf.Rect(100, 300, 300, 320) * page.rotation_matrix
    areas = [{"page": 0, "rect": [r.x0 / width, r.y0 / height, r.x1 / width, r.y1 / height]}
             for r in (word + (-1, -1, 1, 1), field)]
    result = convert.redact([tmp_path / "in.pdf"], tmp_path / "out.pdf", {"areas": areas}, 100)
    assert result["removed"] == ["Seite 1: 2 Bereiche"]
    data = (tmp_path / "out.pdf").read_bytes()
    with pymupdf.open(tmp_path / "out.pdf") as doc:
        page = doc[0]
        assert page.rotation == rotation
        assert "GEHEIM" not in shown_words(page) and "bleibt" in shown_words(page)
        assert [w.field_name for w in page.widgets()] == ["offen"]
        assert not page.get_links()
        # the blue frame along the edge crosses no box completely and stays
        assert any(d["color"] == (0.0, 0.0, 1.0) for d in page.get_drawings())
        assert doc.version_count == 1
        unpacked = doc.tobytes(expand=255)
    assert b"GEHEIM" not in data and b"Kontonummer" not in unpacked


def test_redact_blanks_pixels_of_a_scan(tmp_path):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400), False)
    pix.clear_with(255)
    pix.set_rect(pymupdf.IRect(0, 0, 400, 400), (10, 120, 10))
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(tmp_path / "scan.pdf")
    convert.redact([tmp_path / "scan.pdf"], tmp_path / "out.pdf",
                   {"areas": [{"page": 0, "rect": [0.0, 0.0, 0.5, 0.5]}]}, 100)
    with pymupdf.open(tmp_path / "out.pdf") as out:
        image = pymupdf.Pixmap(out, out[0].get_images()[0][0])
        assert image.pixel(100, 100) != (10, 120, 10) and image.pixel(300, 300) == (10, 120, 10)


def test_redact_and_place_options():
    with pytest.raises(errors.AppError):
        convert.redact_options({"areas": []})
    with pytest.raises(errors.AppError):
        convert.redact_options({"areas": [{"page": 0, "rect": [0.5, 0.5, 0.4, 0.6]}]})
    with pytest.raises(errors.AppError):
        convert.redact_options({"areas": [{"page": True, "rect": [0, 0, 1, 1]}]})
    assert convert.redact_options({"areas": [{"page": 0, "rect": [-1, 0, 2, 0.5]}]}) == {
        "areas": [{"page": 0, "rect": [0.0, 0.0, 1.0, 0.5]}]}
    with pytest.raises(errors.AppError):
        convert.place_options({"items": [{"type": "text", "page": 0, "rect": [0, 0, 1, 1], "text": "x", "size": 100}]})
    with pytest.raises(errors.AppError):
        convert.place_options({"items": [{"type": "skript", "page": 0, "rect": [0, 0, 1, 1]}]})
