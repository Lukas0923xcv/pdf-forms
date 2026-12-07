"""What the privacy policy promises about deleting files, and that nothing
of a conversion stays behind: not after a timeout, not after a crash."""

from __future__ import annotations

import io
import logging
import os
import sys
import time
import zipfile
from pathlib import Path

import pymupdf
import pytest

from pdf_forms import convert, errors, jobs, logs
from pdf_forms.store import Store

ID = "abcdefghijklmnopqrstuvwx"


# ------------------------------------------------------------ the store

def test_start_empties_documents_and_temporary_files(tmp_path):
    work = tmp_path / "work"
    (work / ID).mkdir(parents=True)
    (work / ID / "original.pdf").write_bytes(b"x")
    (work / "tmp" / "tmp-alt").mkdir(parents=True)
    (work / "tmp" / "upload.part").write_bytes(b"x")
    (work / "notizen.txt").write_text("nicht von uns")
    (work / "fremd").mkdir()
    store = Store(work, idle_seconds=3600)
    assert sorted(p.name for p in work.iterdir()) == ["fremd", "notizen.txt", "tmp"]
    assert list(store.tmp_dir.iterdir()) == []
    assert store.tmp_dir.stat().st_mode & 0o777 == 0o700


def test_sweep_deletes_what_no_document_in_memory_accounts_for(tmp_path):
    store = Store(tmp_path / "work", idle_seconds=3600)
    entry = store.create("sitzung-" + "x" * 20, "Kurs")
    orphan = store.work_dir / ID
    orphan.mkdir()
    fresh = store.work_dir / ("b" * 24)
    fresh.mkdir()
    old_tmp = store.tmp_dir / "alt.part"
    old_tmp.write_bytes(b"x")
    new_tmp = store.tmp_dir / "neu.part"
    new_tmp.write_bytes(b"x")
    hours_ago = time.time() - 2 * 3600
    for path in (orphan, old_tmp):
        os.utime(path, (hours_ago, hours_ago))
    store.sweep()
    assert entry.dir.exists() and fresh.exists() and new_tmp.exists()
    assert not orphan.exists() and not old_tmp.exists()


def test_sweep_deletes_files_of_idle_sessions_from_disk(tmp_path):
    store = Store(tmp_path / "work", idle_seconds=0.05)
    entry = store.create("sitzung-" + "x" * 20, "Kurs")
    (entry.dir / "original.pdf").write_bytes(b"%PDF-")
    time.sleep(0.1)
    store.sweep()
    assert not entry.dir.exists() and store.stats() == {"sessions": 0, "documents": 0}


# ----------------------------------------------------- conversion processes

def fake_office(tmp_path, monkeypatch, body: str) -> Path:
    """A soffice in PATH that starts a helper and then does `body`. The
    process ids go to a file outside the job, to check they are gone."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pids = tmp_path / "pids"
    script = bin_dir / "soffice"
    script.write_text(f"""#!/bin/sh
sleep 300 &
echo $! >> {pids}
echo $$ >> {pids}
{body}
""")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return pids


def gone(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            return fh.read().rsplit(b")", 1)[1].split()[0] == b"Z"
    except FileNotFoundError:
        return True


def assert_all_gone(pids: Path) -> None:
    numbers = [int(line) for line in pids.read_text().split()]
    assert numbers
    deadline = time.monotonic() + 5
    while not all(gone(pid) for pid in numbers) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert all(gone(pid) for pid in numbers), numbers


def rtf_job(tmp_path) -> tuple[Path, Path]:
    work = tmp_path / "job"
    work.mkdir()
    source = work / "eingabe-01.rtf"
    source.write_text("{\\rtf1 Hallo}")
    return work, source


def test_office_timeout_kills_libreoffice_and_its_helpers(tmp_path, monkeypatch):
    pids = fake_office(tmp_path, monkeypatch, "wait")
    work, source = rtf_job(tmp_path)
    started = time.monotonic()
    with pytest.raises(errors.AppError) as info:
        jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10, timeout=5)
    # LibreOffice is stopped first (at 80 % of the time), so the visitor
    # learns that it took too long
    assert info.value.code == "conversion_timeout"
    assert time.monotonic() - started < 15
    assert_all_gone(pids)
    assert sorted(p.name for p in work.iterdir()) == ["eingabe-01.rtf"]


def test_runner_timeout_kills_the_whole_process_group(tmp_path, monkeypatch):
    pids = fake_office(tmp_path, monkeypatch, "wait")
    work, source = rtf_job(tmp_path)
    monkeypatch.setattr(jobs, "OFFICE_SHARE", 10.0)     # LibreOffice would get longer than the run
    with pytest.raises(errors.AppError) as info:
        jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10, timeout=3)
    assert info.value.code == "conversion_timeout"
    assert_all_gone(pids)
    assert sorted(p.name for p in work.iterdir()) == ["eingabe-01.rtf"]


def test_crashed_conversion_leaves_nothing_behind(tmp_path, monkeypatch):
    # LibreOffice takes the conversion process down with it; its helper
    # keeps running until the runner kills the process group.
    pids = fake_office(tmp_path, monkeypatch, "kill -9 $PPID\nwait")
    work, source = rtf_job(tmp_path)
    with pytest.raises(errors.AppError) as info:
        jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10, timeout=20)
    assert info.value.code == "conversion_failed"
    assert_all_gone(pids)
    assert sorted(p.name for p in work.iterdir()) == ["eingabe-01.rtf"]


def test_failed_conversion_leaves_only_the_input(tmp_path, monkeypatch):
    pids = fake_office(tmp_path, monkeypatch, "exit 1")
    work, source = rtf_job(tmp_path)
    with pytest.raises(errors.AppError) as info:
        jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10, timeout=20)
    assert info.value.code == "conversion_failed"
    assert_all_gone(pids)
    assert sorted(p.name for p in work.iterdir()) == ["eingabe-01.rtf"]


def linked_odt(path: Path, target: Path) -> Path:
    """An OpenDocument text with a section that links to another file."""
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:xlink="http://www.w3.org/1999/xlink"
 office:version="1.3"><office:body><office:text>
<text:p>Vorher</text:p>
<text:section text:name="S1"><text:section-source xlink:href="{target.as_uri()}" xlink:type="simple"
 text:filter-name="writer8"/><text:p>Platzhalter</text:p></text:section>
<text:p>Nachher</text:p>
</office:text></office:body></office:document-content>"""
    manifest = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3">
<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>
<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", content, zipfile.ZIP_DEFLATED)
        z.writestr("META-INF/manifest.xml", manifest, zipfile.ZIP_DEFLATED)
    return path


@pytest.mark.skipif(convert.office_binary() is None, reason="LibreOffice is not installed")
def test_linked_files_on_the_server_do_not_end_up_in_the_pdf(tmp_path):
    work = tmp_path / "job"
    work.mkdir()
    secret = linked_odt(tmp_path / "geheim.odt", tmp_path / "nichts.odt")
    # the linked file: an OpenDocument text with a secret word
    with zipfile.ZipFile(secret, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.3">
<office:body><office:text><text:p>GEHEIMNIS4711</text:p></office:text></office:body></office:document-content>""")
    source = linked_odt(work / "eingabe-01.odt", secret)
    jobs.run(work, "office-to-pdf", [source], work / "ergebnis.pdf", max_pages=10)
    with pymupdf.open(work / "ergebnis.pdf") as doc:
        text = doc[0].get_text()
    assert "Vorher" in text and "GEHEIMNIS4711" not in text
    assert sorted(p.name for p in work.iterdir()) == ["eingabe-01.odt", "ergebnis.pdf"]


# ------------------------------------------------------------------ logs

def test_log_keeps_messages_of_exceptions_and_addresses_out():
    formatter = logs.PrivateFormatter(logs.FORMAT)
    # The traceback shows source lines, which hold code and never data.
    name = "Steuererklärung Muster.pdf"
    try:
        raise ValueError(f"kann /var/lib/pdf-forms/x/{name} nicht lesen")
    except ValueError:
        record = logging.LogRecord("pdf_forms", logging.ERROR, __file__, 1, "Analyse fehlgeschlagen", None,
                                   sys.exc_info())
    text = formatter.format(record)
    assert "Analyse fehlgeschlagen" in text and "builtins.ValueError (Meldung ausgeblendet)" in text
    assert "Steuererklärung" not in text and "test_cleanup.py" in text
    record = logging.LogRecord("waitress", logging.WARNING, __file__, 1, "Verbindung von %s und %s um 12:30:15",
                               ("192.0.2.44", "2001:db8::7"), None)
    text = formatter.format(record)
    assert "192.0.2.44" not in text and "2001:db8::7" not in text and "12:30:15" in text
    assert text.count("[Adresse]") == 2


def test_application_log_never_names_files_or_addresses(tmp_path, caplog):
    """A whole upload, conversion and failure, with everything the app logs."""
    sys.path.insert(0, str(Path(__file__).parent))
    from test_web import Browser, make_app
    app = make_app(tmp_path)
    browser = Browser(app, address="192.0.2.77")
    caplog.set_level(logging.DEBUG)
    for name, data in (("Privat Muster.pdf", b"kein PDF"), ("Privat Muster.docx", b"PK\x03\x04kaputt")):
        browser.post("/api/jobs/pdf-to-images" if name.endswith(".pdf") else "/api/jobs/office-to-pdf",
                     data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")
    time.sleep(1.5)
    app.extensions["pdf_forms"]["store"].clear()
    text = "\n".join(logs.PrivateFormatter(logs.FORMAT).format(r) for r in caplog.records)
    assert "Privat" not in text and "Muster" not in text and "192.0.2.77" not in text
