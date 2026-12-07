"""The tools besides filling forms, driven through the HTTP interface."""

from __future__ import annotations

import io
import time
import zipfile

import pymupdf
import pytest

from test_web import SAMPLES, Browser, make_app
from pdf_forms import convert

FLAT = SAMPLES / "beispiel-ohne-formularfelder.pdf"
WITH_FIELDS = SAMPLES / "beispiel-mit-formularfeldern.pdf"


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    yield app
    app.extensions["pdf_forms"]["store"].clear()


@pytest.fixture
def browser(app):
    return Browser(app)


def files(*items):
    return [(io.BytesIO(data), name) for data, name in items]


def start(browser, tool, *items, **form):
    return browser.post(f"/api/jobs/{tool}", data={"file": files(*items), **form}, content_type="multipart/form-data")


def finished(browser, job):
    for _ in range(600):
        job = browser.get(f"/api/documents/{job['id']}").get_json()
        if job["state"] != "working":
            return job
        time.sleep(0.05)
    raise AssertionError("the conversion did not finish")


def run(browser, tool, *items, **form):
    response = start(browser, tool, *items, **form)
    assert response.status_code == 201, response.get_json()
    assert response.get_json()["state"] == "working"
    return finished(browser, response.get_json())


def test_session_names_the_tools_this_server_has(browser):
    tools = browser.first.get_json()["tools"]
    assert tools == {"pdf-to-word": convert.pdf_to_word_available(), "word-to-pdf": convert.office_binary() is not None}


def test_merge_and_download(browser, app):
    job = run(browser, "merge", (FLAT.read_bytes(), "Kurs.pdf"), (WITH_FIELDS.read_bytes(), "Velo.pdf"))
    assert job["state"] == "ready" and job["name"] == "Kurs"
    assert job["result"] == {"name": "Kurs_zusammengefuegt.pdf", "url": f"/api/documents/{job['id']}/download"}
    response = browser.get(job["result"]["url"])
    assert response.mimetype == "application/pdf"
    assert response.headers["Content-Disposition"] == "attachment; filename=Kurs_zusammengefuegt.pdf"
    with pymupdf.open(stream=response.data, filetype="pdf") as doc:
        assert doc.page_count == 3
    # an upload counts against the limit per address
    assert len(app.extensions["pdf_forms"]["limiter"]._events["192.0.2.10"]) == 1


def test_pdf_to_images_gives_a_zip(browser):
    job = run(browser, "pdf-to-images", (FLAT.read_bytes(), "Kurs.pdf"))
    response = browser.get(job["result"]["url"])
    assert response.mimetype == "application/zip" and job["result"]["name"] == "Kurs_seiten.zip"
    assert zipfile.ZipFile(io.BytesIO(response.data)).namelist() == ["seite-01.png", "seite-02.png"]


def test_images_to_pdf_with_options(browser, tmp_path):
    with pymupdf.open(FLAT) as doc:
        picture = doc[0].get_pixmap(dpi=20).tobytes("jpeg")
    job = run(browser, "images-to-pdf", (picture, "Foto.JPG"), (picture, "Foto2.jpeg"), page="image")
    assert job["state"] == "ready" and job["result"]["name"] == "Foto.pdf"
    with pymupdf.open(stream=browser.get(job["result"]["url"]).data, filetype="pdf") as doc:
        assert doc.page_count == 2 and doc[0].rect.width < 200


def test_pdf_to_word(browser):
    if not convert.pdf_to_word_available():
        pytest.skip("pdf2docx is not installed")
    job = run(browser, "pdf-to-word", (FLAT.read_bytes(), "Kurs.pdf"))
    response = browser.get(job["result"]["url"])
    assert response.mimetype.endswith("wordprocessingml.document") and job["result"]["name"] == "Kurs.docx"
    assert response.data.startswith(b"PK")


@pytest.mark.skipif(convert.office_binary() is None, reason="LibreOffice is not installed")
def test_word_to_pdf(browser):
    docx = pytest.importorskip("docx")
    buffer = io.BytesIO()
    document = docx.Document()
    document.add_paragraph("Anmeldung zum Velokurs")
    document.save(buffer)
    job = run(browser, "word-to-pdf", (buffer.getvalue(), "Brief.docx"))
    assert job["state"] == "ready" and job["result"]["name"] == "Brief.pdf"
    with pymupdf.open(stream=browser.get(job["result"]["url"]).data, filetype="pdf") as doc:
        assert "Anmeldung zum Velokurs" in doc[0].get_text()


def test_conversion_errors_reach_the_page(browser):
    job = run(browser, "pdf-to-images", (b"kein PDF", "Kurs.pdf"))
    assert job["state"] == "error" and job["error"]["code"] == "not_pdf" and "result" not in job
    assert browser.get(f"/api/documents/{job['id']}/download").status_code == 404


@pytest.mark.parametrize("tool, items, code", [
    ("merge", [(b"%PDF-", "a.pdf")], "invalid_request"),
    ("merge", [(b"%PDF-", f"{n}.pdf") for n in range(21)], "too_many_files"),
    ("pdf-to-images", [(b"%PDF-", "a.pdf"), (b"%PDF-", "b.pdf")], "too_many_files"),
    ("images-to-pdf", [(b"GIF89a", "bild.gif")], "not_image"),
    ("word-to-pdf", [(b"PK\x03\x04", "tabelle.xlsx")], "not_office"),
])
def test_requests_that_do_not_fit_the_tool(browser, app, tool, items, code):
    if tool == "word-to-pdf" and convert.office_binary() is None:
        pytest.skip("LibreOffice is not installed")
    response = start(browser, tool, *items)
    assert response.status_code == 400 and response.get_json()["error"]["code"] == code
    assert app.extensions["pdf_forms"]["store"].stats()["documents"] == 0


def test_unknown_tool_and_missing_file(browser):
    assert browser.post("/api/jobs/format-c", data={}).status_code == 404
    response = browser.post("/api/jobs/merge", data={}, content_type="multipart/form-data")
    assert response.get_json()["error"]["code"] == "no_file"


def test_tool_missing_on_this_server(tmp_path, monkeypatch):
    monkeypatch.setattr(convert, "office_binary", lambda: None)
    browser = Browser(make_app(tmp_path))
    assert browser.first.get_json()["tools"]["word-to-pdf"] is False
    response = start(browser, "word-to-pdf", (b"{\\rtf1 x}", "a.rtf"))
    assert response.status_code == 503 and response.get_json()["error"]["code"] == "tool_missing"


def test_other_visitors_cannot_see_a_conversion(app, browser):
    job = run(browser, "pdf-to-images", (FLAT.read_bytes(), "Kurs.pdf"))
    other = Browser(app, address="192.0.2.99")
    run(other, "pdf-to-images", (FLAT.read_bytes(), "Mein.pdf"))
    assert other.get(f"/api/documents/{job['id']}").status_code == 404
    assert other.get(job["result"]["url"]).status_code == 404


def test_ending_the_session_deletes_conversions(app, browser, tmp_path):
    job = run(browser, "pdf-to-images", (FLAT.read_bytes(), "Kurs.pdf"))
    assert any((tmp_path / "work").iterdir())
    browser.post("/api/session/end", json={})
    assert not any((tmp_path / "work").iterdir())
    assert browser.get(f"/api/documents/{job['id']}").status_code == 401


# ------------------------------------------------------------ page editor

def test_page_editor(browser):
    response = browser.post("/api/pages", data={"file": (io.BytesIO(FLAT.read_bytes()), "Kurs.pdf")},
                            content_type="multipart/form-data")
    assert response.status_code == 201
    doc = response.get_json()
    assert doc["kind"] == "pages" and doc["state"] == "ready" and doc["name"] == "Kurs"
    assert doc["pages"] == [{"width": 595.0, "height": 842.0}, {"width": 842.0, "height": 595.0}]
    thumb = browser.get(f"/api/documents/{doc['id']}/pages/0")
    pix = pymupdf.Pixmap(thumb.data)
    assert thumb.mimetype == "image/png" and max(pix.width, pix.height) <= 360
    # the form routes do not apply
    assert browser.post(f"/api/documents/{doc['id']}/fill", json={"values": {}}).status_code == 404

    result = browser.post(f"/api/documents/{doc['id']}/arrange", json={"pages": [{"page": 1, "rotate": 90}]})
    assert result.status_code == 200, result.get_json()
    assert result.get_json()["name"] == "Kurs_bearbeitet.pdf"
    with pymupdf.open(stream=browser.get(result.get_json()["url"]).data, filetype="pdf") as out:
        assert out.page_count == 1 and out[0].rotation == 180

    bad = browser.post(f"/api/documents/{doc['id']}/arrange", json={"pages": [{"page": 7}]})
    assert bad.status_code == 400
    assert browser.post(f"/api/documents/{doc['id']}/arrange", json={"pages": "alle"}).status_code == 400


def test_page_editor_refuses_protected_pdf(browser):
    buffer = io.BytesIO()
    with pymupdf.open(FLAT) as doc:
        doc.save(buffer, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="x", user_pw="",
                 permissions=pymupdf.PDF_PERM_PRINT)
    response = browser.post("/api/pages", data={"file": (io.BytesIO(buffer.getvalue()), "a.pdf")},
                            content_type="multipart/form-data")
    assert response.status_code == 400 and response.get_json()["error"]["code"] == "assemble_not_allowed"


def test_clean_filename_drops_known_extensions():
    from pdf_forms.web import clean_filename
    assert clean_filename("Brief.DOCX") == "Brief"
    assert clean_filename("Foto.jpeg") == "Foto"
    assert clean_filename("archiv.tar.gz") == "archiv.tar.gz"
    assert clean_filename(".docx", "dokument") == "dokument"
