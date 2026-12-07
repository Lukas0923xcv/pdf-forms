"""The web application: filling forms, the other PDF tools, download, and
the pages on the operator, privacy, terms and licences.

The browser talks to a small JSON API under /api. Nothing here makes a
network request of its own; every file stays in the work directory until it
is deleted. The site is open to everyone: limits per address and for all
visitors together keep one visitor from using it up.
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import re
import secrets
import subprocess
import tarfile
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from datetime import timedelta
from importlib import metadata
from pathlib import Path

import pymupdf
from flask import Flask, Response, jsonify, render_template, request, send_file, session
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from . import __version__, analyze, convert, errors, fill, jobs, layout, pdfdoc
from .config import Config
from .model import merge_client_fields
from .store import Entry, Store

log = logging.getLogger("pdf_forms")

PREVIEW_DPI = 120
PREVIEW_MAX_PIXELS = 2600          # longest side of a preview image
THUMB_MAX_PIXELS = 360             # longest side of a page in the page editor
SIGNATURE_MAX_BYTES = 2 * 1024 * 1024
MAX_SIGNATURES = 10
# What a PDF uploaded for one of the page tools must allow.
PAGE_PURPOSES = {
    "arrange": (pymupdf.PDF_PERM_ASSEMBLE, errors.assemble_not_allowed),
    "place": (pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed),
    "redact": (pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed),
}
PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent
STATIC = PACKAGE / "static"
LICENSE = ROOT / "LICENSE"
REPOSITORY = "https://github.com/Lukas0923xcv/pdf-forms"

# What the source archive holds: everything the installer puts on the server.
SOURCE_ITEMS = ("LICENSE", "README.md", "REVISION", "pyproject.toml", "requirements.txt", "requirements-dev.txt",
                "pdf_forms", "deploy", "scripts", "tests")
# Written by the installer: the commit the installed files come from.
REVISION_FILE = ROOT / "REVISION"

# Third-party software in the running service, for the licence page.
COMPONENTS = (
    ("PyMuPDF mit MuPDF", "pymupdf", "GNU AGPL 3.0", "https://github.com/pymupdf/PyMuPDF"),
    ("Flask", "flask", "BSD-3-Clause", "https://github.com/pallets/flask"),
    ("Werkzeug", "werkzeug", "BSD-3-Clause", "https://github.com/pallets/werkzeug"),
    ("Jinja", "jinja2", "BSD-3-Clause", "https://github.com/pallets/jinja"),
    ("MarkupSafe", "markupsafe", "BSD-3-Clause", "https://github.com/pallets/markupsafe"),
    ("itsdangerous", "itsdangerous", "BSD-3-Clause", "https://github.com/pallets/itsdangerous"),
    ("Click", "click", "BSD-3-Clause", "https://github.com/pallets/click"),
    ("Blinker", "blinker", "MIT", "https://github.com/pallets-eco/blinker"),
    ("Waitress", "waitress", "ZPL-2.1", "https://github.com/Pylons/waitress"),
    ("NumPy", "numpy", "BSD-3-Clause und weitere", "https://github.com/numpy/numpy"),
    ("OpenCV (opencv-python-headless)", "opencv-python-headless", "Apache-2.0", "https://github.com/opencv/opencv-python"),
    ("pdf2docx", "pdf2docx", "MIT", "https://github.com/ArtifexSoftware/pdf2docx"),
    ("python-docx", "python-docx", "MIT", "https://github.com/python-openxml/python-docx"),
    ("fontTools", "fonttools", "MIT", "https://github.com/fonttools/fonttools"),
    ("lxml", "lxml", "BSD-3-Clause", "https://github.com/lxml/lxml"),
    ("Python Fire", "fire", "Apache-2.0", "https://github.com/google/python-fire"),
    ("termcolor", "termcolor", "MIT", "https://github.com/termcolor/termcolor"),
    ("typing_extensions", "typing_extensions", "PSF-2.0", "https://github.com/python/typing_extensions"),
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MIMETYPES = {".pdf": "application/pdf", ".docx": DOCX, ".zip": "application/zip"}


@dataclass(frozen=True)
class Tool:
    accept: tuple[str, ...]        # file extensions; for PDFs the content decides
    result: str                    # appended to the name of the first file
    max_files: int = 1
    min_files: int = 1


TOOLS = {
    "pdf-to-word": Tool((".pdf",), ".docx"),
    "office-to-pdf": Tool(tuple(convert.OFFICE_TYPES), ".pdf"),
    "images-to-pdf": Tool(convert.IMAGE_TYPES, ".pdf", max_files=50),
    "merge": Tool((".pdf",), "_zusammengefuegt.pdf", max_files=20, min_files=2),
    "pdf-to-images": Tool((".pdf",), "_seiten.zip"),
    "page-numbers": Tool((".pdf",), "_nummeriert.pdf"),
    "watermark": Tool((".pdf",), "_wasserzeichen.pdf"),
    "split": Tool((".pdf",), "_teile.zip"),
    "protect": Tool((".pdf",), "_geschuetzt.pdf"),
    "unlock": Tool((".pdf",), "_entsperrt.pdf"),
    "clean": Tool((".pdf",), "_bereinigt.pdf"),
}

_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class RateLimiter:
    """Counts uploads and created PDFs per address over the last hour.

    Addresses live in memory only and are forgotten once their last event is
    older than the window."""

    def __init__(self, limit: int, window: float = 3600.0):
        self.limit = limit
        self.window = window
        self._events: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque:
        items = self._events.setdefault(key, deque())
        while items and now - items[0] > self.window:
            items.popleft()
        return items

    def allowed(self, key: str) -> bool:
        with self._lock:
            now = time.monotonic()
            allowed = len(self._recent(key, now)) < self.limit
            if not self._events[key]:
                del self._events[key]
            return allowed

    def add(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._recent(key, now).append(now)
            for other in [k for k, v in self._events.items() if not v or now - v[-1] > self.window]:
                del self._events[other]

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)


_source_lock = threading.Lock()
_source_cache: list[bytes] = []


def source_archive() -> bytes:
    """The source code of this installation as a tar.gz, built once from the
    files the service runs from."""
    with _source_lock:
        if not _source_cache:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                for item in SOURCE_ITEMS:
                    path = ROOT / item
                    if path.is_symlink() or not path.exists():
                        continue
                    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
                    for file in files:
                        rel = file.relative_to(ROOT)
                        if file.is_symlink() or "__pycache__" in rel.parts or file.suffix in (".pyc", ".pyo"):
                            continue
                        info = tar.gettarinfo(str(file), arcname=f"pdf-forms/{rel.as_posix()}")
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                        with file.open("rb") as fh:
                            tar.addfile(info, fh)
            _source_cache.append(buf.getvalue())
        return _source_cache[0]


def source_revision() -> str:
    """The commit the running code was installed from, as the installer
    recorded it. Empty when it is not known (for example in development)."""
    try:
        text = REVISION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return text if re.fullmatch(r"[0-9a-f]{7,40}( \(geändert\))?", text) else ""


def _office_version() -> str:
    for package in ("libreoffice-core-nogui", "libreoffice-core"):
        try:
            result = subprocess.run(["dpkg-query", "-W", "-f=${Version}", package], capture_output=True,
                                    text=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return ""
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    return ""


def components() -> list[dict]:
    result = []
    for name, dist, licence, url in COMPONENTS:
        try:
            version = metadata.version(dist)
        except metadata.PackageNotFoundError:
            continue
        result.append({"name": name, "version": version, "licence": licence, "url": url})
    if convert.office_binary():
        result.append({"name": "LibreOffice (Systempaket)", "version": _office_version(),
                       "licence": "MPL-2.0", "url": "https://www.libreoffice.org/about-us/source-code/"})
    return result


_KNOWN_SUFFIXES = (".pdf", *convert.OFFICE_TYPES, *convert.IMAGE_TYPES)


def clean_filename(name: str, fallback: str = "formular") -> str:
    """The name of the uploaded file without directory, extension and
    characters that are not safe in a download name."""
    name = unicodedata.normalize("NFC", name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r'[<>:"|?*]', "_", name).strip()
    for suffix in _KNOWN_SUFFIXES:
        if name.lower().endswith(suffix):
            name = name[:-len(suffix)]
            break
    return name.strip(" .")[:120] or fallback


def suffix_of(name: str) -> str:
    name = (name or "").lower()
    return name[name.rfind("."):] if "." in name else ""


def describe(entry: Entry) -> dict:
    if entry.kind != "form":
        data = {"id": entry.id, "kind": entry.kind, "name": entry.name, "state": entry.state}
        if entry.state == "error":
            data["error"] = entry.error
        elif entry.state == "ready" and entry.kind == "job":
            data["result"] = {"name": entry.filled_name, "url": f"/api/documents/{entry.id}/download"}
            if entry.report:
                data["report"] = entry.report
        elif entry.state == "ready" and entry.kind == "pages":
            data["pages"] = entry.page_sizes
            data["purpose"] = entry.purpose
        return data
    done, total = entry.progress
    data: dict = {
        "id": entry.id,
        "name": entry.name + ".pdf",
        "state": entry.state,
        "progress": {"done": done, "total": total},
    }
    if entry.state == "error":
        data["error"] = entry.error
    elif entry.state == "ready":
        a = entry.analysis
        data.update(
            pages=a.pages,
            fields=[f.to_dict() for f in a.fields],
            initial=a.initial,
            can_draw=a.can_draw,
            # Detected fields have to be checked by a person. Real form fields do not.
            needs_review=any(p["kind"] != analyze.ACROFORM for p in a.pages),
            has_form=any(p["kind"] == analyze.ACROFORM for p in a.pages),
        )
        if not a.fields:
            data["notice"] = errors.no_fields().message
    return data


def create_app(config: Config, *, sweeper: bool = True) -> Flask:
    if not config.ready:
        raise RuntimeError("configuration is missing: " + ", ".join(config.missing))
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    app.config.update(
        SECRET_KEY=config.secret_key,
        MAX_CONTENT_LENGTH=config.max_upload_mb * 1024 * 1024,
        MAX_FORM_MEMORY_SIZE=config.max_upload_mb * 1024 * 1024,
        SESSION_COOKIE_NAME="pdf_forms",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.https,
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=config.session_minutes),
        JSON_AS_ASCII=False,
    )
    store = Store(config.work_dir, config.session_minutes * 60, max_documents=config.max_documents)
    limiter = RateLimiter(config.limit_per_hour)
    analysis_slots = threading.BoundedSemaphore(2)
    job_slots = threading.BoundedSemaphore(2)
    available = {
        "pdf-to-word": convert.pdf_to_word_available(),
        "office-to-pdf": convert.office_binary() is not None,
    }
    stop = threading.Event()
    app.extensions["pdf_forms"] = {"store": store, "limiter": limiter, "stop": stop, "config": config}

    if sweeper:
        def sweep_loop() -> None:
            # Often enough that files go at most a quarter of a minute
            # after the idle time the privacy policy names.
            while not stop.wait(15):
                try:
                    store.sweep()
                except Exception:
                    log.exception("Aufräumen fehlgeschlagen")

        threading.Thread(target=sweep_loop, name="sweeper", daemon=True).start()

    # ------------------------------------------------------------ helpers

    def sid() -> str:
        return session.get("sid", "")

    def client() -> str:
        # Behind a trusted proxy, waitress has already put the visitor's
        # address here. It is used for the limits and nothing else.
        return request.remote_addr or "unbekannt"

    def check_limit() -> None:
        if not limiter.allowed(client()):
            raise errors.too_many_requests(config.limit_per_hour)

    def legal(**extra) -> dict:
        return {
            "operator": {"name": config.operator_name, "address": config.operator_address,
                         "email": config.operator_email},
            "cloudflare": config.cloudflare,
            "minutes": config.session_minutes,
            "limit_per_hour": config.limit_per_hour,
            "max_upload_mb": config.max_upload_mb,
            "max_pages": config.max_pages,
            "version": __version__,
            "revision": source_revision(),
            "proxy_log_days": config.proxy_log_days,
            "repository": REPOSITORY,
            **extra,
        }

    def payload() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise errors.invalid_request()
        return data

    def entry_for(doc_id: str, *, ready: bool = True, kind: str | None = "form") -> Entry:
        entry = store.get(sid(), doc_id)
        if kind and entry.kind != kind:
            raise errors.not_found()
        if ready and entry.state in ("analyzing", "working"):
            raise errors.not_ready()
        if ready and entry.state != "ready":
            raise errors.not_found()
        return entry

    def new_entry(filename: str, kind: str, fallback: str) -> Entry:
        """A new document for the current session, which starts with it if
        it does not exist yet. Counts towards the limit per address."""
        owner = sid() if store.touch(sid()) else secrets.token_urlsafe(24)
        entry = store.create(owner, clean_filename(filename, fallback), kind=kind)
        session["sid"] = owner
        session.permanent = True
        limiter.add(client())
        return entry

    def convert_now(entry: Entry, tool: str, inputs: list[Path], options: dict | None = None) -> dict:
        with job_slots:
            if not entry.dir.exists():
                return {}   # deleted while waiting
            return jobs.run(entry.dir, tool, inputs, entry.result, options=options, max_pages=config.max_pages,
                            started=lambda process: setattr(entry, "process", process))

    def run_job(entry: Entry, tool: str, inputs: list[Path], options: dict) -> None:
        try:
            report = convert_now(entry, tool, inputs, options)
            if report.get("removed") is not None:
                entry.report = {"removed": report["removed"]}
            entry.state = "ready" if entry.result and entry.result.exists() else "error"
            if entry.state == "error":
                entry.error = errors.conversion_failed().to_dict()
        except errors.AppError as exc:
            entry.error = exc.to_dict()
            entry.state = "error"
        except Exception:
            if entry.dir.exists():
                log.exception("Umwandlung fehlgeschlagen")
            entry.error = errors.conversion_failed().to_dict()
            entry.state = "error"

    def run_analysis(entry: Entry) -> None:
        with analysis_slots:
            try:
                with pdfdoc.PDF_LOCK:
                    doc = pdfdoc.open_checked(entry.original, config.max_pages)
                try:
                    def progress(done: int, total: int) -> None:
                        entry.progress = (done, total)

                    result = analyze.analyze(doc, progress)
                finally:
                    with pdfdoc.PDF_LOCK:
                        doc.close()
                entry.analysis = result
                entry.state = "ready"
            except errors.AppError as exc:
                entry.error = exc.to_dict()
                entry.state = "error"
            except Exception:
                # The file name is not logged: it can be personal data.
                log.exception("Analyse eines Dokuments fehlgeschlagen")
                entry.error = errors.unreadable_pdf().to_dict()
                entry.state = "error"

    # -------------------------------------------------------------- hooks

    @app.before_request
    def guard():
        path = request.path
        if not path.startswith("/api/"):
            return None
        if request.method not in _SAFE_METHODS:
            token = session.get("csrf")
            if not token:
                # The cookie expired together with the session.
                raise errors.session_expired()
            sent = request.headers.get("X-CSRF-Token", "")
            # Compared as bytes: compare_digest() refuses text outside ASCII.
            if not secrets.compare_digest(token.encode(), sent.encode()):
                raise errors.bad_csrf()
        if path.startswith("/api/documents/") and not store.touch(session.get("sid")):
            session.pop("sid", None)
            raise errors.session_expired()
        return None

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
            "connect-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        )
        if config.https:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.path.startswith("/api/") or request.path == "/":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(errors.AppError)
    def app_error(exc: errors.AppError):
        return jsonify({"error": exc.to_dict()}), exc.status

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_exc):
        exc = errors.too_large(config.max_upload_mb)
        return jsonify({"error": exc.to_dict()}), exc.status

    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException):
        if request.path.startswith("/api/"):
            if exc.code == 404:
                return app_error(errors.not_found())
            return jsonify({"error": {"code": "http_error", "message": "Die Anfrage ist ungültig."}}), exc.code or 400
        return exc

    @app.errorhandler(Exception)
    def unexpected(_exc: Exception):
        log.exception("Unerwarteter Fehler")
        return app_error(errors.internal())

    # ------------------------------------------------------------- routes

    @app.get("/")
    def index():
        return render_template("index.html", new_tab=True)

    @app.get("/healthz")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/impressum")
    def imprint():
        return render_template("impressum.html", **legal(page="impressum"))

    @app.get("/datenschutz")
    def privacy():
        return render_template("datenschutz.html", **legal(page="datenschutz"))

    @app.get("/nutzungsbedingungen")
    def terms():
        return render_template("nutzungsbedingungen.html", **legal(page="nutzungsbedingungen"))

    @app.get("/lizenzen")
    def licences():
        return render_template("lizenzen.html", **legal(page="lizenzen", components=components()))

    @app.get("/lizenz.txt")
    def licence_text():
        return send_file(LICENSE, mimetype="text/plain", max_age=3600)

    @app.get("/quellcode.tar.gz")
    def source():
        return Response(source_archive(), mimetype="application/gzip", headers={
            "Content-Disposition": f'attachment; filename="pdf-forms-{__version__}-quellcode.tar.gz"'})

    @app.get("/api/session")
    def get_session():
        # A cookie with the CSRF token and, after the first upload, the
        # session id. The session itself starts with the first upload.
        session.permanent = True
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        expired = "sid" in session and not store.touch(session["sid"])
        if expired:
            session.pop("sid", None)
        return jsonify({
            "csrf": session["csrf"],
            "expired": expired,
            "documents": store.count(session.get("sid")),
            "limits": {"upload_mb": config.max_upload_mb, "pages": config.max_pages, "minutes": config.session_minutes},
            "tools": available,
        })

    @app.post("/api/session/end")
    def end_session():
        store.end_session(session.pop("sid", None))
        return jsonify({"ended": True})

    @app.post("/api/documents")
    def upload():
        check_limit()
        file = request.files.get("file")
        if file is None or not file.filename:
            raise errors.no_file()
        entry = new_entry(file.filename, "form", "formular")
        try:
            file.save(entry.original)
            with pdfdoc.PDF_LOCK:
                doc = pdfdoc.open_checked(entry.original, config.max_pages)
                entry.progress = (0, doc.page_count)
                doc.close()
        except BaseException:
            store.remove(entry)
            raise
        threading.Thread(target=run_analysis, args=(entry,), name="analysis", daemon=True).start()
        return jsonify(describe(entry)), 201

    @app.post("/api/jobs/<tool>")
    def start_job(tool: str):
        spec = TOOLS.get(tool)
        if spec is None:
            raise errors.not_found()
        if available.get(tool) is False:
            raise errors.tool_missing()
        check_limit()
        files = [f for f in request.files.getlist("file") if f and f.filename]
        if not files:
            raise errors.no_file()
        if len(files) > spec.max_files:
            raise errors.too_many_files(spec.max_files)
        if len(files) < spec.min_files:
            raise errors.invalid_request("Bitte mindestens zwei PDFs auswählen.")
        suffixes = []
        for file in files:
            suffix = suffix_of(file.filename)
            if spec.accept == (".pdf",):
                suffix = ".pdf"     # the content is checked, not the name
            elif suffix not in spec.accept:
                raise errors.not_office() if tool == "office-to-pdf" else errors.not_image()
            suffixes.append(suffix)
        options = {}
        if tool == "images-to-pdf":
            options["page"] = "image" if request.form.get("page") == "image" else "a4"
        name = clean_filename(files[0].filename, "dokument")
        result = spec.result
        if tool in convert.OPTION_PARSERS:
            form = request.form.to_dict()
            form["name"] = name
            options = convert.OPTION_PARSERS[tool](form)
        if tool == "split" and convert.split_parts(options) == 1:
            result = "_auszug.pdf"
        entry = new_entry(files[0].filename, "job", "dokument")
        entry.state = "working"
        try:
            inputs = []
            for number, (file, suffix) in enumerate(zip(files, suffixes), start=1):
                path = entry.dir / f"eingabe-{number:02d}{suffix}"
                file.save(path)
                inputs.append(path)
        except BaseException:
            store.remove(entry)
            raise
        entry.result = entry.dir / ("ergebnis" + suffix_of(result))
        entry.filled_name = entry.name + result
        threading.Thread(target=run_job, args=(entry, tool, inputs, options), name="job", daemon=True).start()
        return jsonify(describe(entry)), 201

    @app.post("/api/pages")
    def upload_for_pages():
        check_limit()
        file = request.files.get("file")
        if file is None or not file.filename:
            raise errors.no_file()
        purpose = request.form.get("purpose") or "arrange"
        if purpose not in PAGE_PURPOSES:
            raise errors.invalid_request()
        permission, refusal = PAGE_PURPOSES[purpose]
        entry = new_entry(file.filename, "pages", "dokument")
        entry.purpose = purpose
        try:
            file.save(entry.original)
            with pdfdoc.PDF_LOCK:
                doc = pdfdoc.open_checked(entry.original, config.max_pages)
                try:
                    if not doc.permissions & permission:
                        raise refusal()
                    entry.page_sizes = [{"width": round(p.rect.width, 2), "height": round(p.rect.height, 2)}
                                        for p in doc]
                finally:
                    doc.close()
        except BaseException:
            store.remove(entry)
            raise
        entry.state = "ready"
        return jsonify(describe(entry)), 201

    def pages_entry(doc_id: str, purpose: str) -> Entry:
        entry = entry_for(doc_id, kind="pages")
        if entry.purpose != purpose:
            raise errors.not_found()
        return entry

    def signatures(data: dict, entry: Entry) -> list[Path]:
        """The signature pictures as PNG files. The browser sends them as
        data URLs; the conversion checks that they are real images."""
        images = data.get("images") or []
        if not isinstance(images, list) or len(images) > MAX_SIGNATURES:
            raise errors.invalid_request()
        paths = []
        for number, image in enumerate(images, start=1):
            prefix = "data:image/png;base64,"
            if not isinstance(image, str) or not image.startswith(prefix):
                raise errors.not_image()
            try:
                raw = base64.b64decode(image[len(prefix):], validate=True)
            except (ValueError, binascii.Error):
                raise errors.not_image() from None
            if len(raw) > SIGNATURE_MAX_BYTES:
                raise errors.image_too_large()
            if not raw.startswith(convert.PNG_MAGIC):
                raise errors.not_image()
            path = entry.dir / f"bild-{number:02d}.png"
            path.write_bytes(raw)
            paths.append(path)
        return paths

    @app.post("/api/documents/<doc_id>/place")
    def place_on_pages(doc_id: str):
        entry = pages_entry(doc_id, "place")
        check_limit()
        data = payload()
        with entry.lock:
            images = data.get("images") if isinstance(data.get("images"), list) else []
            options = convert.place_options(data, len(images), len(entry.page_sizes))
            inputs = [entry.original, *signatures(data, entry)]
            entry.result = entry.dir / "ergebnis.pdf"
            entry.filled_name = ""
            try:
                convert_now(entry, "place", inputs, options)
            finally:
                for path in inputs[1:]:
                    path.unlink(missing_ok=True)
            limiter.add(client())
            entry.filled_name = f"{entry.name}_ergaenzt.pdf"
            return jsonify({"name": entry.filled_name, "url": f"/api/documents/{entry.id}/download"})

    @app.post("/api/documents/<doc_id>/redact")
    def redact_pages(doc_id: str):
        entry = pages_entry(doc_id, "redact")
        check_limit()
        options = convert.redact_options(payload(), len(entry.page_sizes))
        with entry.lock:
            entry.result = entry.dir / "ergebnis.pdf"
            entry.filled_name = ""
            report = convert_now(entry, "redact", [entry.original], options)
            limiter.add(client())
            entry.filled_name = f"{entry.name}_geschwaerzt.pdf"
            return jsonify({"name": entry.filled_name, "url": f"/api/documents/{entry.id}/download",
                            "removed": report.get("removed", [])})

    @app.post("/api/documents/<doc_id>/search")
    def search_pages(doc_id: str):
        """Where a word or phrase stands in the text of the PDF, as boxes to
        redact. Scanned pages have no text and give no hits."""
        entry = pages_entry(doc_id, "redact")
        needle = " ".join(str(payload().get("text") or "").split())
        if not needle:
            raise errors.invalid_request("Bitte geben Sie einen Suchbegriff ein.")
        if len(needle) > 200:
            raise errors.invalid_request("Der Suchbegriff darf höchstens 200 Zeichen lang sein.")
        hits = []
        with entry.lock, pdfdoc.PDF_LOCK:
            doc = pdfdoc.open_checked(entry.original)
            try:
                for number, page in enumerate(doc):
                    width, height = page.rect.width, page.rect.height
                    for quad in layout.contents_textpage(page).search(needle, quads=True):
                        r = quad.rect
                        hits.append({"page": number, "rect": [
                            round(max(r.x0 - 1, 0) / width, 5), round(max(r.y0 - 1, 0) / height, 5),
                            round(min(r.x1 + 1, width) / width, 5), round(min(r.y1 + 1, height) / height, 5)]})
                        if len(hits) >= convert.MAX_ITEMS:
                            break
                    page = None
                    if len(hits) >= convert.MAX_ITEMS:
                        break
            finally:
                doc.close()
        return jsonify({"hits": hits})

    @app.post("/api/documents/<doc_id>/arrange")
    def arrange_pages(doc_id: str):
        entry = pages_entry(doc_id, "arrange")
        check_limit()
        pages = payload().get("pages")
        if not isinstance(pages, list) or not all(isinstance(p, dict) for p in pages):
            raise errors.invalid_request()
        with entry.lock:
            entry.result = entry.dir / "ergebnis.pdf"
            entry.filled_name = ""
            convert_now(entry, "arrange", [entry.original], {"pages": pages})
            limiter.add(client())
            entry.filled_name = f"{entry.name}_bearbeitet.pdf"
            return jsonify({"name": entry.filled_name, "url": f"/api/documents/{entry.id}/download"})

    @app.get("/api/documents/<doc_id>")
    def document(doc_id: str):
        return jsonify(describe(entry_for(doc_id, ready=False, kind=None)))

    @app.delete("/api/documents/<doc_id>")
    def delete_document(doc_id: str):
        store.remove(entry_for(doc_id, ready=False, kind=None))
        return jsonify({"deleted": True})

    @app.get("/api/documents/<doc_id>/pages/<int:number>")
    def page_image(doc_id: str, number: int):
        entry = entry_for(doc_id, kind=None)
        if entry.kind == "job":
            raise errors.not_found()
        count = len(entry.analysis.pages) if entry.kind == "form" else len(entry.page_sizes)
        if not 0 <= number < count:
            raise errors.not_found()
        small = entry.kind == "pages" and entry.purpose == "arrange"
        cached = entry.dir / f"page-{number}{'-klein' if small else ''}.png"
        with entry.lock:
            if not cached.exists():
                with pdfdoc.PDF_LOCK:
                    doc = pdfdoc.open_checked(entry.original)
                    try:
                        page = doc[number]
                        longest = max(page.rect.width, page.rect.height, 1.0)
                        if small:
                            scale = min(PREVIEW_DPI / 72, THUMB_MAX_PIXELS / longest)
                        else:
                            scale = min(PREVIEW_DPI / 72, PREVIEW_MAX_PIXELS / longest)
                        cached.write_bytes(pdfdoc.render_png(page, scale))
                        page = None
                    finally:
                        doc.close()
        return send_file(cached, mimetype="image/png", max_age=0)

    @app.put("/api/documents/<doc_id>/fields")
    def put_fields(doc_id: str):
        entry = entry_for(doc_id)
        incoming = payload().get("fields")
        with entry.lock:
            a = entry.analysis
            merged = merge_client_fields(a.fields, incoming, len(a.pages))
            if not a.can_draw and any(not f.is_acroform for f in merged):
                raise errors.restricted_pdf()
            a.fields = analyze.reading_order(merged)
            return jsonify({"fields": [f.to_dict() for f in a.fields]})

    @app.post("/api/documents/<doc_id>/fill")
    def fill_document(doc_id: str):
        entry = entry_for(doc_id)
        check_limit()
        data = payload()
        with entry.lock:
            values = fill.prepare(entry.analysis.fields, data.get("values") or {})
            try:
                fill.fill_pdf(entry.original, entry.filled, entry.analysis.fields, values,
                              flatten=data.get("flatten") is True)
            except errors.AppError:
                raise
            except (pymupdf.FileDataError, pymupdf.mupdf.FzErrorBase, RuntimeError, ValueError):
                log.exception("Ausfüllen eines Dokuments fehlgeschlagen")
                raise errors.unreadable_pdf() from None
            limiter.add(client())
            entry.filled_name = f"{entry.name}_ausgefuellt.pdf"
            return jsonify({"name": entry.filled_name, "url": f"/api/documents/{entry.id}/download"})

    @app.get("/api/documents/<doc_id>/download")
    def download(doc_id: str):
        entry = entry_for(doc_id, kind=None)
        path = entry.result or entry.filled
        if not entry.filled_name or not path.exists():
            raise errors.not_found()
        return send_file(path, mimetype=MIMETYPES.get(path.suffix, "application/octet-stream"), as_attachment=True,
                         download_name=entry.filled_name, max_age=0)

    return app
