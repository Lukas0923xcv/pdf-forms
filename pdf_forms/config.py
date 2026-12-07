"""Configuration, read from a JSON file.

The file holds the key that signs session cookies. It is listed in
.gitignore and must never be committed or logged.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, fields
from pathlib import Path

ENV_VAR = "PDF_FORMS_CONFIG"
DEFAULT_FILE = "config.json"


@dataclass
class Config:
    secret_key: str = ""
    # uploaded and generated PDFs; emptied when the service starts and stops
    work_dir: str = "work"
    host: str = "127.0.0.1"
    port: int = 8000
    # the site is reached over HTTPS: cookies get the Secure flag
    https: bool = False
    # address of the reverse proxy whose X-Forwarded-* headers are trusted
    trusted_proxy: str = ""
    # proxies in a row that add to X-Forwarded-For, e.g. 2 for Cloudflare
    # in front of an own reverse proxy
    trusted_proxy_count: int = 1
    max_upload_mb: int = 50
    max_pages: int = 100
    # files are deleted after this many minutes without activity
    session_minutes: int = 60
    # uploads and created PDFs per IP address and hour
    limit_per_hour: int = 60
    # documents kept at the same time, all visitors together
    max_documents: int = 30
    # shown in the legal notice and the privacy policy
    operator_name: str = ""
    operator_address: str = ""
    operator_email: str = ""
    # the site is reached through Cloudflare: named in the privacy policy
    cloudflare: bool = False
    # days the reverse proxy keeps its access logs, as the privacy policy
    # states; the proxy's log rotation has to match (see README)
    proxy_log_days: int = 14

    @property
    def missing(self) -> list[str]:
        """Settings the server cannot run without."""
        names = ("secret_key", "operator_name", "operator_email")
        return [name for name in names if not getattr(self, name).strip()]

    @property
    def ready(self) -> bool:
        return not self.missing


def default_path() -> Path:
    return Path(os.environ.get(ENV_VAR) or DEFAULT_FILE)


def load(path: str | Path | None = None) -> Config:
    path = Path(path) if path else default_path()
    config = Config()
    if not path.exists():
        return config
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: muss ein JSON-Objekt enthalten")
    for item in fields(Config):
        if item.name not in data:
            continue
        value = data[item.name]
        expected = type(getattr(config, item.name))
        if expected is int and isinstance(value, bool) or not isinstance(value, expected):
            raise ValueError(f"{path}: «{item.name}» hat den falschen Typ")
        setattr(config, item.name, value)
    for name in ("port", "max_upload_mb", "max_pages", "session_minutes", "limit_per_hour", "max_documents",
                 "trusted_proxy_count", "proxy_log_days"):
        if getattr(config, name) < 1:
            raise ValueError(f"{path}: «{name}» muss grösser als 0 sein")
    return config


def save(config: Config, path: str | Path | None = None) -> Path:
    """Write the file so that only its owner and group can read it."""
    path = Path(path) if path else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(asdict(config), fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    if path.exists():
        # keep owner and mode the administrator has set
        st = path.stat()
        os.chmod(tmp, st.st_mode & 0o777)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    os.replace(tmp, path)
    return path


def ensure_secret_key(config: Config) -> bool:
    """Create the key that signs the session cookies. True if it was missing."""
    if config.secret_key:
        return False
    config.secret_key = secrets.token_hex(32)
    return True
