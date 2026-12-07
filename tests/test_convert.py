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
        convert.word_to_pdf([renamed], tmp_path / "out.pdf", {}, 10)
    assert info.value.code == "not_office"


needs_office = pytest.mark.skipif(convert.office_binary() is None, reason="LibreOffice is not installed")


@needs_office
def test_word_to_pdf(tmp_path):
    work = tmp_path / "job"
    work.mkdir()
    source = make_docx(work / "eingabe-01.docx")
    result = jobs.run(work, "word-to-pdf", [source], work / "ergebnis.pdf", max_pages=10)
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
