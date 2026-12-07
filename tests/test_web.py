"""The web application, driven through its HTTP interface."""

from __future__ import annotations

import io
import tarfile
import time
from importlib import metadata

import pymupdf
import pytest

from helpers import FIXTURES, ROOT
from pdf_forms.config import Config
from pdf_forms.web import RateLimiter, clean_filename, create_app

SRC = FIXTURES / "acroform.pdf"
SAMPLES = ROOT / "pdf_forms" / "static" / "beispiele"


def make_config(tmp_path, **changes) -> Config:
    settings = dict(secret_key="test-key", work_dir=str(tmp_path / "work"), max_upload_mb=2, max_pages=5,
                    operator_name="Erika Muster", operator_address="Musterweg 1, 8000 Zürich",
                    operator_email="kontakt@example.org")
    settings.update(changes)
    return Config(**settings)


def make_app(tmp_path, **changes):
    app = create_app(make_config(tmp_path, **changes), sweeper=False)
    app.extensions["pdf_forms"]["store"].min_free_bytes = 0
    return app


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    yield app
    app.extensions["pdf_forms"]["store"].clear()


@pytest.fixture
def store(app):
    return app.extensions["pdf_forms"]["store"]


class Browser:
    """A test client that handles the CSRF token like the page does."""

    def __init__(self, app, base_url=None, address="192.0.2.10"):
        self.client = app.test_client()
        self.client.environ_base["REMOTE_ADDR"] = address
        if base_url:
            self.client.environ_base["wsgi.url_scheme"] = "https"
        self.base_url = base_url
        self.first = self.client.get("/api/session", base_url=base_url)
        self.csrf = self.first.get_json()["csrf"]

    def _headers(self):
        return {"X-CSRF-Token": self.csrf}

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
    return Browser(app)


def ids(doc):
    return {f["label"]: f["id"] for f in doc["fields"]}


# ------------------------------------------------------------------- access

def test_page_and_health_are_public(app):
    client = app.test_client()
    page = client.get("/")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "PDF-Werkzeuge" in html
    for link in ("/impressum", "/datenschutz", "/nutzungsbedingungen", "/lizenzen"):
        assert f'href="{link}" target="_blank" rel="noopener"' in html
    assert client.get("/healthz").get_json() == {"status": "ok"}
    assert client.get("/static/js/app.js").status_code == 200


def test_no_login_but_documents_need_the_session_of_their_upload(app):
    b = Browser(app)
    for response in (b.get("/api/documents/abc"), b.post("/api/documents/abc/fill", json={})):
        assert response.status_code == 401
        assert response.get_json()["error"]["code"] == "session_expired"
    assert b.upload(SRC.read_bytes()).status_code == 201


def test_visitors_who_only_look_leave_nothing_on_the_server(app, store):
    for _ in range(3):
        b = Browser(app)
        assert b.first.get_json()["documents"] == 0
    assert store.stats() == {"sessions": 0, "documents": 0}


def test_uploads_are_limited_per_address(tmp_path):
    app = make_app(tmp_path, limit_per_hour=2)
    b = Browser(app)
    # a file that is not a PDF counts as well
    assert b.upload(b"kein PDF").get_json()["error"]["code"] == "not_pdf"
    assert b.upload(SRC.read_bytes()).status_code == 201
    blocked = b.upload(SRC.read_bytes())
    assert blocked.status_code == 429 and blocked.get_json()["error"]["code"] == "too_many_requests"
    # another address is not affected
    assert Browser(app, address="198.51.100.7").upload(SRC.read_bytes()).status_code == 201


def test_limit_counts_uploads_and_successful_fills(tmp_path):
    app = make_app(tmp_path, limit_per_hour=2)
    b = Browser(app)
    doc = b.document(SAMPLES.joinpath("beispiel-mit-formularfeldern.pdf").read_bytes())
    # a fill that fails validation does not count
    assert b.post(f"/api/documents/{doc['id']}/fill", json={"values": {}}).status_code == 422
    ids = {f["label"]: f["id"] for f in doc["fields"]}
    values = {ids["Vorname"]: "Jürg", ids["Nachname"]: "Müller", ids["Ich akzeptiere die Kursbedingungen"]: True}
    assert b.post(f"/api/documents/{doc['id']}/fill", json={"values": values}).status_code == 200
    blocked = b.post(f"/api/documents/{doc['id']}/fill", json={"values": values})
    assert blocked.status_code == 429 and "2 Uploads" in blocked.get_json()["error"]["message"]
    assert b.upload(SRC.read_bytes()).status_code == 429


def test_limiter_forgets_addresses():
    limiter = RateLimiter(2, window=0.05)
    limiter.add("a")
    limiter.add("a")
    assert not limiter.allowed("a") and limiter.allowed("b")
    time.sleep(0.1)
    assert limiter.allowed("a")
    limiter.add("b")
    assert len(limiter) == 1


def test_all_visitors_together_have_a_limit(tmp_path):
    app = make_app(tmp_path, max_documents=1)
    first, second = Browser(app), Browser(app, address="198.51.100.7")
    assert first.document()["state"] == "ready"
    busy = second.upload(SRC.read_bytes())
    assert busy.status_code == 503 and busy.get_json()["error"]["code"] == "busy"
    assert first.post("/api/session/end", json={}).status_code == 200
    assert second.upload(SRC.read_bytes()).status_code == 201


def test_uploads_stop_when_the_disk_is_nearly_full(app, browser, store):
    store.min_free_bytes = 1 << 62
    response = browser.upload(SRC.read_bytes())
    assert response.status_code == 503 and response.get_json()["error"]["code"] == "busy"
    assert [p for p in store.work_dir.iterdir() if p.name != "tmp"] == []


def test_changing_requests_need_the_csrf_token(app, browser):
    response = browser.client.post("/api/documents", data={"file": (io.BytesIO(SRC.read_bytes()), "a.pdf")},
                                   content_type="multipart/form-data")
    assert response.status_code == 403 and response.get_json()["error"]["code"] == "bad_csrf"
    # without any cookie the session has expired
    fresh = app.test_client().post("/api/session/end", json={})
    assert fresh.status_code == 401 and fresh.get_json()["error"]["code"] == "session_expired"


def test_session_cookie_and_security_headers(app):
    b = Browser(app)
    cookie = b.first.headers["Set-Cookie"]
    assert cookie.startswith("pdf_forms=")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" not in cookie and "Expires=" in cookie
    page = b.get("/")
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert page.headers["X-Frame-Options"] == "DENY"
    assert "script-src 'self'" in page.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in page.headers["Content-Security-Policy"]
    assert b.get("/api/session").headers["Cache-Control"] == "no-store"


def test_secure_cookie_when_served_over_https(tmp_path):
    app = make_app(tmp_path, https=True)
    url = "https://formulare.example"
    b = Browser(app, base_url=url)
    assert "Secure" in b.first.headers["Set-Cookie"]
    assert "max-age" in b.client.get("/", base_url=url).headers["Strict-Transport-Security"]


# ------------------------------------------------------------- legal pages

def test_legal_notice_names_the_operator_and_escapes_it(tmp_path):
    app = make_app(tmp_path, operator_name="Erika <b>Muster</b>")
    html = app.test_client().get("/impressum").get_data(as_text=True)
    assert "Erika &lt;b&gt;Muster&lt;/b&gt;" in html and "<b>Muster" not in html
    assert "Musterweg 1, 8000 Zürich" in html and 'href="mailto:kontakt@example.org"' in html


def test_legal_pages_work_without_a_postal_address(tmp_path):
    client = make_app(tmp_path, operator_address="").test_client()
    for path in ("/impressum", "/datenschutz"):
        html = client.get(path).get_data(as_text=True)
        assert "Erika Muster<br>" in html and 'href="mailto:kontakt@example.org"' in html
        assert "Musterweg" not in html and "<br>\n  <br>" not in html


def test_privacy_policy_matches_the_settings(tmp_path):
    app = make_app(tmp_path, session_minutes=45, limit_per_hour=20)
    html = app.test_client().get("/datenschutz").get_data(as_text=True)
    assert "Erika Muster" in html and "spätestens 45 Minuten" in html and "höchstens 20 pro Stunde" in html
    # the cookie named in the text is the one the app sets
    assert f"«{app.config['SESSION_COOKIE_NAME']}»" in html
    assert "Cloudflare" not in html
    with_cdn = make_app(tmp_path, cloudflare=True).test_client().get("/datenschutz").get_data(as_text=True)
    assert "Cloudflare, Inc. (USA)" in with_cdn and "ausser an Cloudflare" in with_cdn
    assert "Swiss-U.S. Data Privacy Framework und dem EU-U.S. Data Privacy Framework" in with_cdn
    assert "Standardvertragsklauseln" in with_cdn
    # the reverse proxy's logs: a fixed period, as the operator set it
    assert "werden nach 14 Tagen gelöscht" in html and "nicht mehr gebraucht" not in html
    other = make_app(tmp_path, proxy_log_days=7).test_client().get("/datenschutz").get_data(as_text=True)
    assert "werden nach 7 Tagen gelöscht" in other


def test_licence_page_names_the_installed_commit(tmp_path, monkeypatch):
    from pdf_forms import web
    revision = tmp_path / "REVISION"
    monkeypatch.setattr(web, "REVISION_FILE", revision)
    client = make_app(tmp_path).test_client()
    assert "Commit" not in client.get("/lizenzen").get_data(as_text=True)
    revision.write_text("7464c74d0c0ffee0123456789abcdef012345678 (geändert)\n")
    page = client.get("/lizenzen").get_data(as_text=True)
    assert "Commit 7464c74d0c0ffee0123456789abcdef012345678 (geändert)" in page
    revision.write_text("<script>alert(1)</script>")
    assert "Commit" not in client.get("/lizenzen").get_data(as_text=True)


def test_terms_and_licences(app):
    client = app.test_client()
    terms = client.get("/nutzungsbedingungen").get_data(as_text=True)
    assert "Erika Muster" in terms and "grobfahrlässig" in terms
    licences = client.get("/lizenzen").get_data(as_text=True)
    assert "GNU Affero General Public License" in licences and 'href="/quellcode.tar.gz"' in licences
    assert f"<td>{metadata.version('pymupdf')}</td>" in licences
    text = client.get("/lizenz.txt")
    assert text.mimetype == "text/plain" and "GNU AFFERO GENERAL PUBLIC LICENSE" in text.get_data(as_text=True)


def test_source_archive_holds_the_running_code(app):
    response = app.test_client().get("/quellcode.tar.gz")
    assert response.status_code == 200 and "attachment" in response.headers["Content-Disposition"]
    with tarfile.open(fileobj=io.BytesIO(response.data), mode="r:gz") as tar:
        names = tar.getnames()
        assert tar.extractfile("pdf-forms/pdf_forms/web.py").read() == (ROOT / "pdf_forms" / "web.py").read_bytes()
    for needed in ("pdf-forms/LICENSE", "pdf-forms/deploy/install.sh", "pdf-forms/requirements.txt",
                   "pdf-forms/pdf_forms/templates/datenschutz.html", "pdf-forms/pdf_forms/static/js/app.js",
                   "pdf-forms/scripts/make_samples.py", "pdf-forms/tests/fixtures/make_fixtures.py"):
        assert needed in names
    assert not [n for n in names if "__pycache__" in n or "pytest_cache" in n or n.endswith((".pyc", "config.json"))]


def test_sample_pdfs_can_be_downloaded_and_filled(browser):
    for name in ("beispiel-mit-formularfeldern.pdf", "beispiel-ohne-formularfelder.pdf"):
        response = browser.get(f"/static/beispiele/{name}")
        assert response.status_code == 200 and response.mimetype == "application/pdf"
        doc = browser.document(response.data, name)
        assert doc["state"] == "ready" and len(doc["fields"]) >= 10
        response.close()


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
    assert [p for p in store.work_dir.iterdir() if p.name != "tmp"] == []


def test_pdf_without_fields_is_ready_with_a_notice(browser):
    blank = pymupdf.open()
    blank.new_page().insert_text((72, 100), "Nur Text, kein Formular.")
    doc = browser.document(blank.tobytes(), "text.pdf")
    assert doc["state"] == "ready" and doc["fields"] == []
    assert doc["needs_review"] is True and "keine Felder gefunden" in doc["notice"]


def test_documents_belong_to_one_session(app, browser):
    doc = browser.document()
    other = Browser(app)
    other.document()
    for response in (
        other.get(f"/api/documents/{doc['id']}"),
        other.get(f"/api/documents/{doc['id']}/pages/0"),
        other.post(f"/api/documents/{doc['id']}/fill", json={"values": {}}),
        other.delete(f"/api/documents/{doc['id']}"),
    ):
        assert response.status_code == 404
        assert response.get_json()["error"]["code"] == "not_found"
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 200


def test_ending_the_session_deletes_the_files(browser, store):
    doc = browser.document()
    assert (store.work_dir / doc["id"] / "original.pdf").exists()
    assert browser.get("/api/session").get_json()["documents"] == 1
    assert browser.post("/api/session/end", json={}).status_code == 200
    assert [p for p in store.work_dir.iterdir() if p.name != "tmp"] == []
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 401
    assert browser.get("/api/session").get_json()["documents"] == 0


def test_idle_sessions_expire_and_their_files_are_deleted(browser, store):
    doc = browser.document()
    store.idle_seconds = 0.01
    time.sleep(0.05)
    store.sweep()
    assert [p for p in store.work_dir.iterdir() if p.name != "tmp"] == []
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 401


def test_deleting_a_document(browser, store):
    doc = browser.document()
    assert browser.delete(f"/api/documents/{doc['id']}").status_code == 200
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 404
    assert [p for p in store.work_dir.iterdir() if p.name != "tmp"] == []


def test_work_directory_is_emptied_on_start(tmp_path):
    work = tmp_path / "work"
    stale = work / "abcdefghijklmnopqrstuvwx"
    stale.mkdir(parents=True)
    (stale / "original.pdf").write_bytes(b"x")
    (work / "keep.txt").write_text("not ours")
    create_app(make_config(tmp_path, work_dir=str(work)), sweeper=False)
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


def test_request_without_a_session_cookie_reports_the_expiry(app):
    response = app.test_client().post("/api/documents/abc/fill", json={"values": {}})
    assert response.status_code == 401 and response.get_json()["error"]["code"] == "session_expired"


def test_session_reports_its_expiry_once(browser, store):
    browser.document()
    store.idle_seconds = 0.01
    time.sleep(0.05)
    first = browser.get("/api/session").get_json()
    assert first["expired"] is True and first["documents"] == 0
    assert browser.get("/api/session").get_json()["expired"] is False


def test_csrf_token_outside_ascii_is_refused_not_a_crash(browser):
    response = browser.client.post("/api/session/end", json={}, headers={"X-CSRF-Token": "schlüssel"})
    assert response.status_code == 403 and response.get_json()["error"]["code"] == "bad_csrf"


def test_asking_for_the_session_keeps_it_alive(browser, store):
    doc = browser.document()
    store.idle_seconds = 0.5
    for _ in range(4):
        time.sleep(0.2)
        state = browser.get("/api/session").get_json()
        assert state["expired"] is False and state["documents"] == 1
    store.sweep()
    assert browser.get(f"/api/documents/{doc['id']}").status_code == 200
