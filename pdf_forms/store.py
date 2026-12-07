"""Sessions and their documents.

Everything lives in memory and in the work directory. The work directory is
emptied when the service starts and stops; a session's files are deleted when
the visitor ends the session and after a period without activity.

The sweep also looks at the disk itself: a directory that no document in
memory accounts for, and a temporary file older than the idle time, are
deleted as well. So nothing outlives the idle time by more than one sweep,
even after an error.

A session only exists on the server once it has uploaded a file. Visitors
who only look at the page leave nothing behind.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import errors
from .analyze import Analysis

_ID = re.compile(r"^[A-Za-z0-9_-]{20,40}$")
MAX_DOCUMENTS_PER_SESSION = 5
MIN_FREE_BYTES = 512 * 1024 * 1024
TMP_DIR = "tmp"                 # temporary files of the web process
ORPHAN_GRACE_SECONDS = 60       # a directory being created is not yet in memory


@dataclass
class Entry:
    id: str
    owner: str
    name: str                     # file name as uploaded, cleaned
    dir: Path
    kind: str = "form"            # form, job (a conversion) or pages (page editor)
    state: str = "analyzing"      # analyzing, working, ready, error
    progress: tuple[int, int] = (0, 0)
    error: dict | None = None
    analysis: Analysis | None = None
    filled_name: str = ""
    page_sizes: list[dict] = field(default_factory=list)   # page editor
    purpose: str = ""             # page editor: arrange, place or redact
    result: Path | None = None    # file to download, other than filled.pdf
    report: dict = field(default_factory=dict)   # what a conversion has to tell
    process: subprocess.Popen | None = None
    created: float = field(default_factory=time.monotonic)
    lock: threading.RLock = field(default_factory=threading.RLock)

    @property
    def original(self) -> Path:
        return self.dir / "original.pdf"

    @property
    def filled(self) -> Path:
        return self.dir / "filled.pdf"


class Store:
    def __init__(self, work_dir: str | Path, idle_seconds: float, max_documents: int = 30,
                 min_free_bytes: int = MIN_FREE_BYTES):
        self.work_dir = Path(work_dir).resolve()
        self.idle_seconds = idle_seconds
        self.max_documents = max_documents
        self.min_free_bytes = min_free_bytes
        self._lock = threading.RLock()
        self._sessions: dict[str, float] = {}
        self._entries: dict[str, Entry] = {}
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir = self.work_dir / TMP_DIR
        self.clear()

    # ---------------------------------------------------------------- sessions

    def touch(self, sid: str | None) -> bool:
        """Record activity. False if the session is unknown or has expired."""
        now = time.monotonic()
        with self._lock:
            seen = self._sessions.get(sid) if sid else None
            if seen is None:
                return False
            if now - seen > self.idle_seconds:
                self.end_session(sid)
                return False
            self._sessions[sid] = now
            return True

    def end_session(self, sid: str | None) -> None:
        with self._lock:
            self._sessions.pop(sid, None)
            for entry in [e for e in self._entries.values() if e.owner == sid]:
                self._remove(entry)

    # --------------------------------------------------------------- documents

    def create(self, owner: str, name: str, kind: str = "form") -> Entry:
        """A new document. Removes the oldest of the session beyond its limit,
        and refuses when all visitors together hold the most documents allowed
        or the disk is nearly full."""
        with self._lock:
            mine = sorted((e for e in self._entries.values() if e.owner == owner), key=lambda e: e.created)
            while len(mine) >= MAX_DOCUMENTS_PER_SESSION:
                self._remove(mine.pop(0))
            if len(self._entries) >= self.max_documents:
                raise errors.busy()
            if shutil.disk_usage(self.work_dir).free < self.min_free_bytes:
                raise errors.busy()
            doc_id = secrets.token_urlsafe(18)
            entry = Entry(id=doc_id, owner=owner, name=name, dir=self.work_dir / doc_id, kind=kind)
            entry.dir.mkdir()
            self._entries[doc_id] = entry
            # The first document starts the session on the server.
            self._sessions[owner] = time.monotonic()
            return entry

    def get(self, owner: str, doc_id: str) -> Entry:
        with self._lock:
            entry = self._entries.get(doc_id)
            # Somebody else's document looks exactly like a missing one.
            if entry is None or entry.owner != owner:
                raise errors.not_found()
            return entry

    def count(self, owner: str | None) -> int:
        with self._lock:
            return sum(1 for e in self._entries.values() if owner and e.owner == owner)

    def remove(self, entry: Entry) -> None:
        with self._lock:
            self._remove(entry)

    def _remove(self, entry: Entry) -> None:
        self._entries.pop(entry.id, None)
        # A conversion still running for deleted files is stopped.
        process = entry.process
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        shutil.rmtree(entry.dir, ignore_errors=True)

    # ------------------------------------------------------------------ expiry

    def sweep(self) -> None:
        """Delete the files of sessions without recent activity, and
        whatever lies on disk without a document in memory."""
        now = time.monotonic()
        with self._lock:
            for sid, seen in list(self._sessions.items()):
                if now - seen > self.idle_seconds:
                    self.end_session(sid)
            known = set(self._entries)
        wall = time.time()
        for child in self._own_dirs():
            if child.name in known:
                continue
            try:
                age = wall - child.stat().st_mtime
            except OSError:
                continue
            if age > ORPHAN_GRACE_SECONDS:
                shutil.rmtree(child, ignore_errors=True)
        self._sweep_tmp(wall - self.idle_seconds)

    def _own_dirs(self) -> list[Path]:
        # Only directories this store names itself, in case the work
        # directory points at something else by mistake.
        try:
            return [c for c in self.work_dir.iterdir()
                    if c.is_dir() and not c.is_symlink() and _ID.match(c.name)]
        except OSError:
            return []

    def _sweep_tmp(self, older_than: float) -> None:
        try:
            children = list(self.tmp_dir.iterdir())
        except OSError:
            return
        for child in children:
            try:
                if child.lstat().st_mtime > older_than:
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
            except OSError:
                continue

    def clear(self) -> None:
        """Forget every session and delete everything this store has written."""
        with self._lock:
            self._sessions.clear()
            self._entries.clear()
            for child in self._own_dirs():
                shutil.rmtree(child, ignore_errors=True)
            if self.tmp_dir.is_symlink():
                self.tmp_dir.unlink()
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
            self.tmp_dir.mkdir(mode=0o700, exist_ok=True)

    def stats(self) -> dict:
        with self._lock:
            return {"sessions": len(self._sessions), "documents": len(self._entries)}
