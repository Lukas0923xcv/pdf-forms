"""The web application: login, upload, field list, filling, download.

The browser talks to a small JSON API under /api. Nothing here makes a
network request of its own; every file stays in the work directory until it
is deleted.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
import unicodedata
from collections import deque
from datetime import timedelta
from pathlib import Path

import pymupdf
from flask import Flask, jsonify, request, send_file, session
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge
from werkzeug.security import check_password_hash

from . import analyze, errors, fill, pdfdoc
from .config import Config
from .model import merge_client_fields
from .store import Entry, Store

log = logging.getLogger("pdf_forms")

PREVIEW_DPI = 120
PREVIEW_MAX_PIXELS = 2600          # longest side of a preview image
LOGIN_ATTEMPTS = 5
LOGIN_WINDOW = 300.0               # seconds
STATIC = Path(__file__).resolve().parent / "static"

_OPEN_PATHS = ("/api/session", "/api/login")


class LoginLimiter:
    """Allows a handful of wrong passwords per address, then makes it wait."""

    def __init__(self, attempts: int = LOGIN_ATTEMPTS, window: float = LOGIN_WINDOW):
        self.attempts = attempts
        self.window = window
        self._failures: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque:
        items = self._failures.setdefault(key, deque())
        while items and now - items[0] > self.window:
            items.popleft()
        return items

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key, time.monotonic())) >= self.attempts

    def fail(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._recent(key, now).append(now)
            for other in [k for k, v in self._failures.items() if not v or now - v[-1] > self.window]:
                del self._failures[other]

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


def clean_filename(name: str) -> str:
    """The name of the uploaded file without directory, extension and
    characters that are not safe in a download name."""
    name = unicodedata.normalize("NFC", name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r'[<>:"|?*]', "_", name).strip()
    if name.lower().endswith(".pdf"):
        name = name[:-4]
    return name.strip(" .")[:120] or "formular"


def describe(entry: Entry) -> dict:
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
        raise RuntimeError("configuration has no password hash or secret key")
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
    store = Store(config.work_dir, config.session_minutes * 60)
    limiter = LoginLimiter()
    analysis_slots = threading.BoundedSemaphore(2)
    stop = threading.Event()
    app.extensions["pdf_forms"] = {"store": store, "limiter": limiter, "stop": stop, "config": config}

    if sweeper:
        def sweep_loop() -> None:
            while not stop.wait(60):
                try:
                    store.sweep()
                except Exception:
                    log.exception("Aufräumen fehlgeschlagen")

        threading.Thread(target=sweep_loop, name="sweeper", daemon=True).start()

    # ------------------------------------------------------------ helpers

    def sid() -> str:
        return session.get("sid", "")

    def payload() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise errors.invalid_request()
        return data

    def entry_for(doc_id: str, *, ready: bool = True) -> Entry:
        entry = store.get(sid(), doc_id)
        if ready and entry.state == "analyzing":
            raise errors.not_ready()
        if ready and entry.state != "ready":
            raise errors.not_found()
        return entry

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
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            token = session.get("csrf")
            sent = request.headers.get("X-CSRF-Token", "")
            # Compared as bytes: compare_digest() refuses text outside ASCII.
            if not token or not secrets.compare_digest(token.encode(), sent.encode()):
                # No session at all means the cookie has expired. Saying so
                # takes the page to the login instead of showing an error.
                if not session and path not in _OPEN_PATHS:
                    raise errors.unauthenticated()
                raise errors.bad_csrf()
        if path in _OPEN_PATHS:
            return None
        if not store.touch(session.get("sid")):
            session.pop("sid", None)
            raise errors.unauthenticated()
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
        return send_file(STATIC / "index.html", mimetype="text/html", max_age=0)

    @app.get("/healthz")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/api/session")
    def get_session():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        authenticated = store.touch(session.get("sid"))
        if not authenticated:
            session.pop("sid", None)
        return jsonify({
            "authenticated": authenticated,
            "csrf": session["csrf"],
            "limits": {"upload_mb": config.max_upload_mb, "pages": config.max_pages, "minutes": config.session_minutes},
        })

    @app.post("/api/login")
    def login():
        key = request.remote_addr or "unknown"
        if limiter.blocked(key):
            raise errors.too_many_attempts()
        password = payload().get("password")
        if not isinstance(password, str) or not check_password_hash(config.password_hash, password):
            limiter.fail(key)
            raise errors.bad_password()
        limiter.reset(key)
        store.end_session(session.get("sid"))
        session.clear()
        session.permanent = True
        session["sid"] = store.new_session()
        session["csrf"] = secrets.token_urlsafe(24)
        return jsonify({"authenticated": True, "csrf": session["csrf"]})

    @app.post("/api/logout")
    def logout():
        store.end_session(session.get("sid"))
        session.clear()
        session["csrf"] = secrets.token_urlsafe(24)
        return jsonify({"authenticated": False, "csrf": session["csrf"]})

    @app.post("/api/documents")
    def upload():
        file = request.files.get("file")
        if file is None or not file.filename:
            raise errors.no_file()
        entry = store.create(sid(), clean_filename(file.filename))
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

    @app.get("/api/documents/<doc_id>")
    def document(doc_id: str):
        return jsonify(describe(entry_for(doc_id, ready=False)))

    @app.delete("/api/documents/<doc_id>")
    def delete_document(doc_id: str):
        store.remove(entry_for(doc_id, ready=False))
        return jsonify({"deleted": True})

    @app.get("/api/documents/<doc_id>/pages/<int:number>")
    def page_image(doc_id: str, number: int):
        entry = entry_for(doc_id)
        if not 0 <= number < len(entry.analysis.pages):
            raise errors.not_found()
        cached = entry.dir / f"page-{number}.png"
        with entry.lock:
            if not cached.exists():
                with pdfdoc.PDF_LOCK:
                    doc = pdfdoc.open_checked(entry.original)
                    try:
                        page = doc[number]
                        longest = max(page.rect.width, page.rect.height, 1.0)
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
            entry.filled_name = f"{entry.name}_ausgefuellt.pdf"
            return jsonify({"name": entry.filled_name, "url": f"/api/documents/{entry.id}/download"})

    @app.get("/api/documents/<doc_id>/download")
    def download(doc_id: str):
        entry = entry_for(doc_id)
        if not entry.filled_name or not entry.filled.exists():
            raise errors.not_found()
        return send_file(entry.filled, mimetype="application/pdf", as_attachment=True,
                         download_name=entry.filled_name, max_age=0)

    return app
