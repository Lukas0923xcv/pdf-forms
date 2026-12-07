"""The web application, driven through its HTTP interface."""

from __future__ import annotations

import io
import time

import pymupdf
import pytest
from werkzeug.security import generate_password_hash

from helpers import FIXTURES
from pdf_forms.config import Config
from pdf_forms.web import clean_filename, create_app

PASSWORD = "ein gutes Passwort"
SRC = FIXTURES / "acroform.pdf"


@pytest.fixture
def app(tmp_path):
    config = Config(password_hash=generate_password_hash(PASSWORD), secret_key="test-key",
                    work_dir=str(tmp_path / "work"), max_upload_mb=2, max_pages=5)
    app = create_app(config, sweeper=False)
    yield app
    app.extensions["pdf_forms"]["store"].clear()


@pytest.fixture
def store(app):
    return app.extensions["pdf_forms"]["store"]


class Browser:
    """A test client that handles the CSRF token like the page does."""

    def __init__(self, app, base_url=None):
        self.client = app.test_client()
        if base_url:
            self.client.environ_base["wsgi.url_scheme"] = "https"
        self.base_url = base_url
        self.csrf = self.client.get("/api/session", base_url=base_url).get_json()["csrf"]

    def _headers(self):
        return {"X-CSRF-Token": self.csrf}

    def login(self, password=PASSWORD):
        response = self.client.post("/api/login", json={"password": password}, headers=self._headers())
        if response.status_code == 200:
            self.csrf = response.get_json()["csrf"]
        return response

    def get(self, url):
        return self.client.get(url)

    def post(self, url, **kwargs):
        return self.client.post(url, headers=self._headers(), **kwargs)

    def put(self, url, **kwargs):
        return self.client.put(url, headers=self._headers(), **kwargs)

    def delete(self, url):
        return self.client.delete(url, headers=self._headers())

    def upload(self, data: bytes, name="Anmeldung.pdf"):
        return self.post("/api/documents", data={"file": (io.BytesIO(data), name)},
                         content_type="multipart/form-data")

    def ready(self, doc_id):
        for _ in range(200):
            doc = self.get(f"/api/documents/{doc_id}").get_json()
            if doc["state"] != "analyzing":
                return doc
            time.sleep(0.02)
        raise AssertionError("analysis did not finish")

    def document(self, data: bytes | None = None, name="Anmeldung.pdf"):
        response = self.upload(SRC.read_bytes() if data is None else data, name)
        assert response.status_code == 201, response.get_json()
        return self.ready(response.get_json()["id"])


@pytest.fixture
def browser(app):
    b = Browser(app)
    assert b.login().status_code == 200
    return b


def ids(doc):
    return {f["label"]: f["id"] for f in doc["fields"]}


# ------------------------------------------------------------------- access

def test_page_and_health_are_public(app):
    client = app.test_client()
    page = client.get("/")
    assert page.status_code == 200 and "PDF-Formulare ausfüllen" in page.get_data(as_text=True)
    assert client.get("/healthz").get_json() == {"status": "ok"}
    assert client.get("/static/js/app.js").status_code == 200


def test_api_needs_a_login(app):
    b = Browser(app)
    for response in (b.get("/api/documents/abc"), b.upload(SRC.read_bytes()), b.post("/api/documents/abc/fill", json={})):
        assert response.status_code == 401
        assert response.get_json()["error"] == {"code": "unauthenticated", "message": "Bitte melden Sie sich an."}


def test_wrong_password_and_rate_limit(app):
    b = Browser(app)
    for _ in range(5):
        response = b.login("falsch")
        assert response.status_code == 401
        assert response.get_json()["error"]["message"] == "Das Passwort ist falsch."
    blocked = b.login(PASSWORD)
    assert blocked.status_code == 429
    assert blocked.get_json()["error"]["code"] == "too_many_attempts"
    assert not b.get("/api/session").get_json()["authenticated"]


def test_changing_requests_need_the_csrf_token(app, browser):
    response = browser.client.post("/api/documents", data={"file": (io.BytesIO(SRC.read_bytes()), "a.pdf")},
                                   content_type="multipart/form-data")
    assert response.status_code == 403 and response.get_json()["error"]["code"] == "bad_csrf"
    fresh = app.test_client()
    assert fresh.post("/api/login", json={"password": PASSWORD}).status_code == 403


def test_session_cookie_and_security_headers(app):
    b = Browser(app)
    response = b.login()
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" not in cookie
    assert PASSWORD not in cookie
    page = b.get("/")
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert page.headers["X-Frame-Options"] == "DENY"
    assert "script-src 'self'" in page.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in page.headers["Content-Security-Policy"]
    assert b.get("/api/session").headers["Cache-Control"] == "no-store"


def test_secure_cookie_when_served_over_https(tmp_path):
    config = Config(password_hash=generate_password_hash(PASSWORD), secret_key="k", work_dir=str(tmp_path / "w"),
                    https=True)
    app = create_app(config, sweeper=False)
    url = "https://formulare.example"
    b = Browser(app, base_url=url)
    response = b.client.post("/api/login", json={"password": PASSWORD}, headers=b._headers(), base_url=url)
    assert response.status_code == 200
    assert "Secure" in response.headers["Set-Cookie"]
    assert "max-age" in b.client.get("/", base_url=url).headers["Strict-Transport-Security"]


# ---------------------------------------------------------------- documents

def test_upload_fill_and_download(browser):
    doc = browser.document()
    assert doc["state"] == "ready" and doc["name"] == "Anmeldung.pdf"
    assert [p["kind"] for p in doc["pages"]] == ["acroform", "acroform"]
    assert doc["needs_review"] is False and doc["has_form"] is True and doc["can_draw"] is True
    f = ids(doc)
    assert doc["initial"] == {f["Ort"]: "Bern", f["Eintritt"]: "2020-02-01"}

    preview = browser.get(f"/api/documents/{doc['id']}/pages/0")
    assert preview.status_code == 200 and preview.mimetype == "image/png"
    assert preview.data.startswith(b"\x89PNG") and preview.headers["Cache-Control"] == "no-store"
    assert browser.get(f"/api/documents/{doc['id']}/pages/2").status_code == 404
    assert browser.get(f"/api/documents/{doc['id']}/download").status_code == 404

    values = {**doc["initial"], f["Nachname"]: "Müller", f["Statuten gelesen"]: True, f["Geburtsdatum"]: "1988-03-07",
              f["Frau"]: True, f["Kanton"]: "LU"}
    result = browser.post(f"/api/documents/{doc['id']}/fill", json={"values": values, "flatten": False})
    assert result.status_code == 200, result.get_json()
    assert result.get_json()["name"] == "Anmeldung_ausgefuellt.pdf"

    download = browser.get(result.get_json()["url"])
    assert download.status_code == 200 and download.mimetype == "application/pdf"
    assert "attachment" in download.headers["Content-Disposition"]
    assert "Anmeldung_ausgefuellt.pdf" in download.headers["Content-Disposition"]
    assert download.data.startswith(SRC.read_bytes())
    with pymupdf.open(stream=download.data, filetype="pdf") as pdf:
        got = {w.field_name: w.field_value for page in pdf for w in page.widgets()}
    assert got["f1_02[0]"] == "Müller" and got["f1_03[0]"] == "07.03.1988" and got["dd_kanton"] == "LU"


def test_validation_errors_come_back_per_field(browser):
    doc = browser.document()
    f = ids(doc)
    response = browser.post(f"/api/documents/{doc['id']}/fill", json={"values": {f["PLZ"]: "123456"}})
    assert response.status_code == 422
    error = response.get_json()["error"]
    assert error["code"] == "validation" and error["message"] == "Bitte prüfen Sie die markierten Felder."
    assert error["details"]["fields"][f["Nachname"]] == "Bitte ausfüllen."
    assert error["details"]["fields"][f["PLZ"]] == "Höchstens 4 Zeichen."


def test_field_list_can_be_edited(browser):
    doc = browser.document()
    fields = doc["fields"]
    by = {x["label"]: x for x in fields}
    by["Nachname"]["required"] = False
    by["Statuten gelesen"]["enabled"] = False
    by["Vorname"]["label"] = "Rufname"
    response = browser.put(f"/api/documents/{doc['id']}/fields", json={"fields": fields})
    assert response.status_code == 200
    saved = {x["label"]: x for x in response.get_json()["fields"]}
    assert "Rufname" in saved and saved["Statuten gelesen"]["enabled"] is False
    assert browser.post(f"/api/documents/{doc['id']}/fill", json={"values": {}}).status_code == 200
    assert browser.put(f"/api/documents/{doc['id']}/fields", json={"fields": "x"}).status_code == 400


def test_download_name_follows_the_uploaded_name(browser):
    doc = browser.document(name="Antrag Zürich (2).PDF")
    f = ids(doc)
    values = {f["Nachname"]: "M", f["Statuten gelesen"]: True}
    result = browser.post(f"/api/documents/{doc['id']}/fill", json={"values": values}).get_json()
    assert result["name"] == "Antrag Zürich (2)_ausgefuellt.pdf"


def test_file_names_are_cleaned():
    assert clean_filename("C:\\Users\\x\\Antrag.pdf") == "Antrag"
    assert clean_filename("../../etc/passwd") == "passwd"
    assert clean_filename("a\x00b\n.pdf") == "ab"
    assert clean_filename("") == "formular" and clean_filename(".pdf") == "formular"


def test_rejected_uploads_leave_nothing_behind(browser, store):
    not_pdf = browser.upload(b"Sehr geehrte Damen und Herren", "brief.pdf")
    assert not_pdf.status_code == 400
    assert not_pdf.get_json()["error"] == {"code": "not_pdf", "message": "Die Datei ist kein PDF."}

    big = browser.upload(b"%PDF-1.7\n" + b"0" * (3 * 1024 * 1024), "gross.pdf")
    assert big.status_code == 413
    assert big.get_json()["error"]["message"] == "Die Datei ist zu gross. Erlaubt sind höchstens 2 MB."

    long = pymupdf.open()
    for _ in range(6):
        long.new_page()
    many = browser.upload(long.tobytes(), "lang.pdf")
    assert many.status_code == 400
    assert many.get_json()["error"]["message"] == "Das PDF hat 6 Seiten. Erlaubt sind höchstens 5."

    locked = pymupdf.open(SRC)
    data = locked.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    assert browser.upload(data, "zu.pdf").get_json()["error"]["code"] == "encrypted_pdf"

    assert browser.post("/api/documents", data={}, content_type="multipart/form-data").get_json()["error"]["code"] == "no_file"
    assert list(store.work_dir.iterdir()) == []


def test_pdf_without_fields_is_ready_with_a_notice(browser):
    blank = pymupdf.open()
    blank.new_page().insert_text((72, 100), "Nur Text, kein Formular.")
    doc = browser.document(blank.tobytes(), "text.pdf")
    assert doc["state"] == "ready" and doc["fields"] == []
    assert doc["needs_review"] is True and "keine Felder gefunden" in doc["notice"]


def test_documents_belong_to_one_session(app, browser):
    doc = browser.document()
    other = Browser(app)
    assert other.login().status_code == 200
    for response in (
        other.get(f"/api/documents/{doc['id']}"),
        other.get(f"/api/documents/{doc['id']}/pages/0"),
        other.post(f"/api/documents/{doc['id']}/fill", json={"values": {}}),
        other.delete(f"/api/documents/{doc['id']}"),
    ):
        assert response.status_code == 404
        assert response.get_json()["error"]["code"] == "not_found"
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 200


def test_logout_deletes_the_files(browser, store):
    doc = browser.document()
    assert (store.work_dir / doc["id"] / "original.pdf").exists()
    assert browser.post("/api/logout", json={}).status_code == 200
    assert list(store.work_dir.iterdir()) == []
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 401


def test_idle_sessions_expire_and_their_files_are_deleted(browser, store):
    doc = browser.document()
    store.idle_seconds = 0.01
    time.sleep(0.05)
    store.sweep()
    assert list(store.work_dir.iterdir()) == []
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 401


def test_deleting_a_document(browser, store):
    doc = browser.document()
    assert browser.delete(f"/api/documents/{doc['id']}").status_code == 200
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 404
    assert list(store.work_dir.iterdir()) == []


def test_work_directory_is_emptied_on_start(tmp_path):
    work = tmp_path / "work"
    stale = work / "abcdefghijklmnopqrstuvwx"
    stale.mkdir(parents=True)
    (stale / "original.pdf").write_bytes(b"x")
    (work / "keep.txt").write_text("not ours")
    create_app(Config(password_hash="x", secret_key="k", work_dir=str(work)), sweeper=False)
    assert not stale.exists() and (work / "keep.txt").exists()


# ------------------------------------------------- findings from the review

def test_preview_of_a_huge_page_stays_small(browser):
    src = pymupdf.open()
    src.new_page(width=14_400, height=200).insert_text((100, 100), "Sehr breite Seite")
    doc = browser.document(src.tobytes())
    response = browser.get(f"/api/documents/{doc['id']}/pages/0")
    assert response.status_code == 200
    pix = pymupdf.Pixmap(response.data)
    assert 2000 < pix.width <= 2600


def test_positions_that_are_not_numbers_are_refused(browser):
    doc = browser.document()
    body = ('{"fields": [{"id": "m1", "page": 0, "type": "text", "label": "Neu", '
            '"bbox": [0.1, 0.1, NaN, 0.2]}]}')
    response = browser.put(f"/api/documents/{doc['id']}/fields", data=body, content_type="application/json")
    assert response.status_code == 400


def test_request_without_a_session_cookie_asks_for_a_login(app):
    response = app.test_client().post("/api/documents/abc/fill", json={"values": {}})
    assert response.status_code == 401 and response.get_json()["error"]["code"] == "unauthenticated"


def test_csrf_token_outside_ascii_is_refused_not_a_crash(browser):
    response = browser.client.post("/api/logout", json={}, headers={"X-CSRF-Token": "schlüssel"})
    assert response.status_code == 403 and response.get_json()["error"]["code"] == "bad_csrf"


def test_asking_for_the_session_keeps_it_alive(browser, store):
    doc = browser.document()
    store.idle_seconds = 0.5
    for _ in range(4):
        time.sleep(0.2)
        assert browser.get("/api/session").get_json()["authenticated"]
    store.sweep()
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 200
