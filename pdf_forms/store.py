"""Sessions and their documents.

Everything lives in memory and in the work directory. The work directory is
emptied when the service starts and stops; a session's files are deleted on
logout and after a period without activity.
"""

from __future__ import annotations

import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import errors
from .analyze import Analysis

_ID = re.compile(r"^[A-Za-z0-9_-]{20,40}$")
MAX_DOCUMENTS_PER_SESSION = 5


@dataclass
class Entry:
    id: str
    owner: str
    name: str                     # file name as uploaded, cleaned
    dir: Path
    state: str = "analyzing"      # analyzing, ready, error
    progress: tuple[int, int] = (0, 0)
    error: dict | None = None
    analysis: Analysis | None = None
    filled_name: str = ""
    created: float = field(default_factory=time.monotonic)
    lock: threading.RLock = field(default_factory=threading.RLock)

    @property
    def original(self) -> Path:
        return self.dir / "original.pdf"

    @property
    def filled(self) -> Path:
        return self.dir / "filled.pdf"


class Store:
    def __init__(self, work_dir: str | Path, idle_seconds: float):
        self.work_dir = Path(work_dir).resolve()
        self.idle_seconds = idle_seconds
        self._lock = threading.RLock()
        self._sessions: dict[str, float] = {}
        self._entries: dict[str, Entry] = {}
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.clear()

    # ---------------------------------------------------------------- sessions

    def new_session(self) -> str:
        sid = secrets.token_urlsafe(24)
        with self._lock:
            self._sessions[sid] = time.monotonic()
        return sid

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

    def create(self, owner: str, name: str) -> Entry:
        with self._lock:
            mine = sorted((e for e in self._entries.values() if e.owner == owner), key=lambda e: e.created)
            while len(mine) >= MAX_DOCUMENTS_PER_SESSION:
                self._remove(mine.pop(0))
            doc_id = secrets.token_urlsafe(18)
            entry = Entry(id=doc_id, owner=owner, name=name, dir=self.work_dir / doc_id)
            entry.dir.mkdir()
            self._entries[doc_id] = entry
            return entry

    def get(self, owner: str, doc_id: str) -> Entry:
        with self._lock:
            entry = self._entries.get(doc_id)
            # Somebody else's document looks exactly like a missing one.
            if entry is None or entry.owner != owner:
                raise errors.not_found()
            return entry

    def remove(self, entry: Entry) -> None:
        with self._lock:
            self._remove(entry)

    def _remove(self, entry: Entry) -> None:
        self._entries.pop(entry.id, None)
        shutil.rmtree(entry.dir, ignore_errors=True)

    # ------------------------------------------------------------------ expiry

    def sweep(self) -> None:
        """Delete the files of sessions without recent activity."""
        now = time.monotonic()
        with self._lock:
            for sid, seen in list(self._sessions.items()):
                if now - seen > self.idle_seconds:
                    self.end_session(sid)

    def clear(self) -> None:
        """Forget every session and delete everything this store has written."""
        with self._lock:
            self._sessions.clear()
            self._entries.clear()
            for child in self.work_dir.iterdir():
                # Only directories this store names itself are removed, in
                # case the work directory points at something else by mistake.
                if child.is_dir() and not child.is_symlink() and _ID.match(child.name):
                    shutil.rmtree(child, ignore_errors=True)

    def stats(self) -> dict:
        with self._lock:
            return {"sessions": len(self._sessions), "documents": len(self._entries)}
