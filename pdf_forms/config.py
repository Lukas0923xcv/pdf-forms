"""Configuration, read from a JSON file.

The file holds the password hash and the key that signs session cookies. It
is listed in .gitignore and must never be committed or logged.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from werkzeug.security import generate_password_hash

ENV_VAR = "PDF_FORMS_CONFIG"
DEFAULT_FILE = "config.json"


@dataclass
class Config:
    password_hash: str = ""
    secret_key: str = ""
    # uploaded and generated PDFs; emptied when the service starts and stops
    work_dir: str = "work"
    host: str = "127.0.0.1"
    port: int = 8000
    # the site is reached over HTTPS: cookies get the Secure flag
    https: bool = False
    # address of the reverse proxy whose X-Forwarded-* headers are trusted
    trusted_proxy: str = ""
    max_upload_mb: int = 50
    max_pages: int = 100
    # files are deleted after this many minutes without activity
    session_minutes: int = 60
    ocr_languages: str = "deu+fra+ita+eng"

    @property
    def ready(self) -> bool:
        return bool(self.password_hash and self.secret_key)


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
    for name in ("port", "max_upload_mb", "max_pages", "session_minutes"):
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


def set_password(password: str, path: str | Path | None = None) -> Path:
    """Store the hash of the login password. Creates the file and the cookie
    key if they do not exist yet."""
    if len(password) < 8:
        raise ValueError("Das Passwort muss mindestens 8 Zeichen haben.")
    config = load(path)
    config.password_hash = generate_password_hash(password)
    if not config.secret_key:
        config.secret_key = secrets.token_hex(32)
    return save(config, path)
