"""Runs a conversion from convert.py in a process of its own and waits for it.

Each run gets a scratch directory of its own inside the document's
directory. It is HOME and TMPDIR of the process, LibreOffice keeps its
profile there, and it is deleted when the run ends, whether the process
finished, failed, crashed or was killed after the timeout.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from . import errors

log = logging.getLogger("pdf_forms")

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_SECONDS = 300
# LibreOffice gets less than the whole run, so that it is stopped before
# the process around it and the visitor learns that it took too long.
OFFICE_SHARE = 0.8
_EXCEPTION_NAME = re.compile(r"^[A-Za-z_][\w.]{0,79}$")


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
        "office_timeout": max(1.0, timeout * OFFICE_SHARE),
    }
    scratch = Path(tempfile.mkdtemp(prefix="tmp-", dir=work))
    try:
        stdout, stderr, returncode = _start(spec, scratch, timeout, started)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return _result(tool, stdout, stderr, returncode)


def _start(spec: dict, scratch: Path, timeout: float, started) -> tuple[bytes, bytes, int]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(scratch),
        "TMPDIR": str(scratch),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    process = subprocess.Popen(
        [sys.executable, "-E", "-s", "-m", "pdf_forms.convert"],
        cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True)
    if started:
        started(process)
    try:
        stdout, stderr = process.communicate(json.dumps(spec).encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(process)
        process.communicate()
        raise errors.conversion_timeout() from None
    finally:
        # Also when the process ended by itself: helpers it left behind in
        # its process group are stopped before the scratch directory goes.
        _kill(process)
    return stdout, stderr, process.returncode


def _result(tool: str, stdout: bytes, stderr: bytes, returncode: int) -> dict:
    lines = stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        report = json.loads(lines[-1]) if lines else {}
    except ValueError:
        report = {}
    if returncode == 0 and report.get("ok"):
        if report.pop("isolated", None) is False:
            log.warning("Umwandlung %s lief ohne eigenes Netzwerk (Namespace nicht erlaubt)", tool)
        return report
    if returncode == 3 and isinstance(report.get("error"), dict):
        error = report["error"]
        status = report.get("status")
        raise errors.AppError(str(error.get("code", "conversion_failed")), str(error.get("message", "")),
                              status=status if isinstance(status, int) and 400 <= status < 600 else 422)
    if returncode < 0:
        log.warning("Umwandlung %s durch Signal %d beendet", tool, -returncode)
    else:
        # Only the name of the exception: its message could quote the
        # document or a file name.
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        kind = lines[-1].split(":", 1)[0].strip() if lines else ""
        kind = kind if _EXCEPTION_NAME.match(kind) else "unbekannt"
        log.warning("Umwandlung %s fehlgeschlagen (Code %d): %s", tool, returncode, kind)
    raise errors.conversion_failed()
