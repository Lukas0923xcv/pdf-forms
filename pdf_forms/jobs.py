"""Runs a conversion from convert.py in a process of its own and waits for it."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path

from . import errors

log = logging.getLogger("pdf_forms")

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_SECONDS = 300


def _kill(process: subprocess.Popen) -> None:
    # LibreOffice starts helper processes. They share the process group.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run(work: Path, tool: str, inputs: list[Path], output: Path, *, options: dict | None = None,
        max_pages: int, timeout: float = TIMEOUT_SECONDS, started=None) -> dict:
    """Convert and return what the conversion reports, such as the page
    count. Raises AppError with a message for the user when it fails.

    started(process) is called once the process runs, so that the caller
    can kill it when the files are deleted early."""
    spec = {
        "tool": tool,
        "inputs": [str(p) for p in inputs],
        "output": str(output),
        "options": options or {},
        "max_pages": max_pages,
        "cpu_seconds": int(timeout) + 30,
    }
    spec_path = work / "job.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    home = work / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(home),
        "TMPDIR": str(work),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    process = subprocess.Popen(
        [sys.executable, "-E", "-s", "-m", "pdf_forms.convert", str(spec_path)],
        cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True)
    if started:
        started(process)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(process)
        process.communicate()
        raise errors.conversion_timeout() from None
    finally:
        _kill(process)
    lines = stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        report = json.loads(lines[-1]) if lines else {}
    except ValueError:
        report = {}
    if process.returncode == 0 and report.get("ok"):
        return report
    if process.returncode == 3 and isinstance(report.get("error"), dict):
        error = report["error"]
        status = report.get("status")
        raise errors.AppError(str(error.get("code", "conversion_failed")), str(error.get("message", "")),
                              status=status if isinstance(status, int) and 400 <= status < 600 else 422)
    if process.returncode < 0:
        log.warning("Umwandlung %s durch Signal %d beendet", tool, -process.returncode)
    else:
        # Only the kind of exception: its message could quote the document.
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        kind = lines[-1].split(":", 1)[0][:80] if lines else "keine Ausgabe"
        log.warning("Umwandlung %s fehlgeschlagen (Code %d): %s", tool, process.returncode, kind)
    raise errors.conversion_failed()
