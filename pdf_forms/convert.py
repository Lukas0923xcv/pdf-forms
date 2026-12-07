"""Conversions between PDF, Word and images, and page operations.

Each conversion runs in a process of its own, started by jobs.py:

    python -m pdf_forms.convert < job spec as JSON

The process has no network (where the kernel allows it), limits on CPU time
and file size, and is killed after a timeout. A crash or a hostile file
takes down this process and not the web service. The result is one line of
JSON on stdout.

Nothing here rasterizes a page unless the tool is meant to make images.
Merging and page operations copy pages as they are.
"""

from __future__ import annotations

import json
import logging
import os
import resource
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from . import errors

IMAGE_MAX_PIXELS = 100_000_000      # per image put into a PDF
IMAGES_DPI = 150                    # PDF to images
IMAGES_MAX_SIDE = 4000              # longest side of a page image in pixels
MAX_OUTPUT_BYTES = 1024 ** 3
A4 = (595.28, 841.89)
A4_MARGIN = 28.35                   # 1 cm

OFFICE_TYPES = {
    ".docx": "Word-Dokument",
    ".doc": "Word-Dokument (alt)",
    ".odt": "OpenDocument-Text",
    ".rtf": "RTF-Dokument",
    ".xlsx": "Excel-Tabelle",
    ".xls": "Excel-Tabelle (alt)",
    ".ods": "OpenDocument-Tabelle",
    ".pptx": "PowerPoint-Präsentation",
    ".ppt": "PowerPoint-Präsentation (alt)",
    ".odp": "OpenDocument-Präsentation",
}
# Inside the ZIP container: a file that the format must have, or the
# content of «mimetype» for OpenDocument.
_ZIP_MARKERS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}
_ODF_TYPES = {
    ".odt": b"application/vnd.oasis.opendocument.text",
    ".ods": b"application/vnd.oasis.opendocument.spreadsheet",
    ".odp": b"application/vnd.oasis.opendocument.presentation",
}
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
IMAGE_TYPES = (".jpg", ".jpeg", ".png")

# The profile every conversion starts with: no macros, no active content
# (OLE, DDE), no update check, no links to other files or addresses followed
# while loading.
# Links: Writer counts 0 never, 1 on request, 2 always; Calc 0 always,
# 1 never, 2 on request.
_OFFICE_SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableActiveContent" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="UseLocking" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Jobs/Jobs/org.openoffice.Office.Jobs:Job['UpdateCheck']/Arguments"><prop oor:name="AutoCheckEnabled" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


# Seconds LibreOffice may take. jobs.py sets it below its own timeout.
OFFICE_TIMEOUT = 240.0


def office_binary() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def pdf_to_word_available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("pdf2docx") is not None
    except (ImportError, ValueError):
        return False


# ----------------------------------------------------------------- checks

def _open_pdf(path: Path, max_pages: int | None, permission: int, refusal):
    """Open an uploaded PDF and check the permission the tool needs."""
    from . import pdfdoc

    doc = pdfdoc.open_checked(path, max_pages)
    if not doc.permissions & permission:
        doc.close()
        raise refusal()
    return doc


def office_kind_ok(path: Path) -> bool:
    """Whether the file content matches its extension."""
    with open(path, "rb") as fh:
        head = fh.read(8)
    suffix = path.suffix.lower()
    if suffix == ".rtf":
        return head.startswith(b"{\\rtf")
    if suffix in (".doc", ".xls", ".ppt"):
        return head == _OLE
    if not head.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if suffix in _ZIP_MARKERS:
                return _ZIP_MARKERS[suffix] in names
            if suffix in _ODF_TYPES:
                return "mimetype" in names and z.read("mimetype").strip() == _ODF_TYPES[suffix]
    except (zipfile.BadZipFile, OSError, KeyError):
        return False
    return False


def image_size(path: Path) -> tuple[int, int] | None:
    """Width and height in pixels from the header of a PNG or JPEG file,
    None if the file is neither."""
    with open(path, "rb") as fh:
        data = fh.read(64 * 1024)
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    if data.startswith(b"\xff\xd8"):
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                return None
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[i + 5:i + 9])
                return width, height
            i += 2 + length
    return None


# ------------------------------------------------------------------ tools

def pdf_to_word(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    import pymupdf

    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_COPY, errors.copy_not_allowed)
    pages = doc.page_count
    doc.close()
    from pdf2docx import Converter

    converter = Converter(str(inputs[0]))
    try:
        converter.convert(str(output))
    finally:
        converter.close()
    if not output.exists() or output.stat().st_size == 0:
        raise errors.conversion_failed()
    return {"pages": pages}


def office_to_pdf(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    source = inputs[0]
    if source.suffix.lower() not in OFFICE_TYPES or not office_kind_ok(source):
        raise errors.not_office()
    binary = office_binary()
    if not binary:
        raise errors.tool_missing()
    # A profile of its own for every conversion, in a directory that is
    # deleted afterwards. jobs.py deletes the scratch directory around it as
    # well, in case this process does not get that far.
    scratch = Path(tempfile.mkdtemp(prefix="office-"))
    try:
        profile = scratch / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(_OFFICE_SETTINGS, encoding="utf-8")
        outdir = scratch / "out"
        outdir.mkdir()
        returncode = _run_office(
            [binary, "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo",
             f"-env:UserInstallation={profile.as_uri()}",
             "--convert-to", "pdf", "--outdir", str(outdir), str(source)],
            OFFICE_TIMEOUT)
        produced = outdir / (source.stem + ".pdf")
        if returncode != 0 or not produced.exists():
            raise errors.conversion_failed()
        shutil.move(str(produced), output)
    finally:
        _kill_helpers()
        shutil.rmtree(scratch, ignore_errors=True)

    import pymupdf
    try:
        doc = pymupdf.open(output, filetype="pdf")
        pages = doc.page_count
        doc.close()
    except Exception:
        raise errors.conversion_failed() from None
    if pages < 1:
        raise errors.conversion_failed()
    return {"pages": pages}


def _run_office(command: list[str], timeout: float) -> int:
    """Run LibreOffice in this process group. When it takes too long, it and
    every helper it started are killed, and the visitor learns why."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_helpers()
        process.wait()
        raise errors.conversion_timeout() from None


def _kill_helpers() -> None:
    """Kill every other process of this process group. jobs.py starts the
    conversion as a group of its own, so these are LibreOffice and the
    helpers it started; killing the whole group would end this process
    before it can report the error."""
    me, group = os.getpid(), os.getpgrp()
    for _ in range(3):
        found = False
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit() or int(entry.name) == me:
                continue
            try:
                with open(f"/proc/{entry.name}/stat", "rb") as fh:
                    stat = fh.read().decode("ascii", "replace")
                # pid (comm) state ppid pgrp ...: comm may contain spaces
                fields = stat.rsplit(")", 1)[1].split()
                if fields[0] != "Z" and int(fields[2]) == group:
                    os.kill(int(entry.name), signal.SIGKILL)
                    found = True
            except (OSError, IndexError, ValueError):
                continue
        if not found:
            return
        time.sleep(0.05)


def images_to_pdf(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    import pymupdf

    if len(inputs) > max_pages:
        raise errors.too_many_pages(len(inputs), max_pages)
    fit_a4 = options.get("page") != "image"
    out = pymupdf.open()
    for path in inputs:
        size = image_size(path) if path.suffix.lower() in IMAGE_TYPES else None
        if size is None:
            raise errors.not_image()
        width, height = size
        if width < 1 or height < 1 or width * height > IMAGE_MAX_PIXELS:
            raise errors.image_too_large()
        try:
            with pymupdf.open(path) as img:
                natural = img[0].rect
        except Exception:
            raise errors.not_image() from None
        if fit_a4:
            page_w, page_h = A4 if natural.height >= natural.width else (A4[1], A4[0])
            box = pymupdf.Rect(A4_MARGIN, A4_MARGIN, page_w - A4_MARGIN, page_h - A4_MARGIN)
            scale = min(box.width / natural.width, box.height / natural.height, 1.0)
            w, h = natural.width * scale, natural.height * scale
            x, y = (page_w - w) / 2, (page_h - h) / 2
            page = out.new_page(width=page_w, height=page_h)
            target = pymupdf.Rect(x, y, x + w, y + h)
        else:
            page = out.new_page(width=natural.width, height=natural.height)
            target = page.rect
        # JPEG files go in as they are, without being encoded again.
        page.insert_image(target, filename=str(path), keep_proportion=True)
    out.set_metadata({"producer": "PDF-Werkzeuge", "creator": "PDF-Werkzeuge"})
    out.save(output, garbage=1, deflate=True)
    pages = out.page_count
    out.close()
    return {"pages": pages}


def merge(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    import pymupdf

    out = pymupdf.open()
    try:
        for path in inputs:
            doc = _open_pdf(path, max_pages, pymupdf.PDF_PERM_ASSEMBLE, errors.assemble_not_allowed)
            try:
                if out.page_count + doc.page_count > max_pages:
                    raise errors.too_many_pages(out.page_count + doc.page_count, max_pages)
                out.insert_pdf(doc)
            finally:
                doc.close()
        out.save(output, garbage=1, deflate=True)
        return {"pages": out.page_count}
    finally:
        out.close()


def arrange(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Keep, reorder and rotate pages. options["pages"] is a list of
    {"page": index in the original, "rotate": 0, 90, 180 or 270}. A page can
    appear once: copies of a page would share one page object, and turning
    one would turn the others."""
    import pymupdf

    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_ASSEMBLE, errors.assemble_not_allowed)
    try:
        spec = options.get("pages")
        if not isinstance(spec, list) or not spec or len(spec) > max_pages:
            raise errors.invalid_request("Bitte behalten Sie mindestens eine Seite.")
        order, turns = [], []
        for item in spec:
            page, rotate = item.get("page"), item.get("rotate", 0)
            if not isinstance(page, int) or isinstance(page, bool) or not 0 <= page < doc.page_count \
                    or rotate not in (0, 90, 180, 270) or page in order:
                raise errors.invalid_request()
            order.append(page)
            turns.append(rotate)
        doc.select(order)
        for page, rotate in zip(doc, turns):
            if rotate:
                page.set_rotation((page.rotation + rotate) % 360)
        doc.save(output, garbage=1, deflate=True)
        return {"pages": doc.page_count}
    finally:
        doc.close()


def pdf_to_images(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    import pymupdf

    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_COPY, errors.copy_not_allowed)
    try:
        width = len(str(doc.page_count))
        with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as z:
            for number, page in enumerate(doc, start=1):
                longest = max(page.rect.width, page.rect.height, 1.0)
                scale = min(IMAGES_DPI / 72, IMAGES_MAX_SIDE / longest)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False, annots=True)
                z.writestr(f"seite-{number:0{max(width, 2)}d}.png", pix.tobytes("png"))
        return {"pages": doc.page_count}
    finally:
        doc.close()



# ------------------------------------------------------------ page marks

NUMBER_POSITIONS = ("bottom-center", "bottom-right", "bottom-left", "top-center", "top-right", "top-left")
NUMBER_STYLES = ("n", "seite-n", "n-von-m", "seite-n-von-m")
MARK_MARGIN = 24.0      # distance of page numbers from the page edge


def _choice(value, allowed: tuple[str, ...], default: str) -> str:
    return value if value in allowed else default


def _integer(value, low: int, high: int, default: int, message: str) -> int:
    if value in (None, ""):
        return default
    try:
        number = int(str(value).strip())
    except ValueError:
        raise errors.invalid_request(message) from None
    if not low <= number <= high:
        raise errors.invalid_request(message)
    return number


def _flag(value) -> bool:
    return value in (True, "1", "true", "yes", "on")


def page_number_options(form: dict) -> dict:
    return {
        "position": _choice(form.get("position"), NUMBER_POSITIONS, "bottom-center"),
        "style": _choice(form.get("style"), NUMBER_STYLES, "n"),
        "start": _integer(form.get("start"), 0, 99999, 1, "Die erste Seitenzahl muss zwischen 0 und 99999 liegen."),
        "size": _integer(form.get("size"), 6, 24, 10, "Die Schriftgrösse muss zwischen 6 und 24 Punkt liegen."),
        "skip_first": _flag(form.get("skip_first")),
    }


def _number_text(style: str, number: int, last: int) -> str:
    return {
        "n": f"{number}",
        "seite-n": f"Seite {number}",
        "n-von-m": f"{number} / {last}",
        "seite-n-von-m": f"Seite {number} von {last}",
    }[style]


def page_numbers(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Page numbers as real text in Helvetica. The first page can stay
    without a number; counting then starts on the second page."""
    import pymupdf

    from .overlay import Line, PageWriter, measure

    options = page_number_options(options)
    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed)
    try:
        numbered = list(range(1 if options["skip_first"] else 0, doc.page_count))
        last = options["start"] + len(numbered) - 1
        size = float(options["size"])
        vertical, horizontal = options["position"].split("-")
        for offset, index in enumerate(numbered):
            page = doc[index]
            text = _number_text(options["style"], options["start"] + offset, last)
            width, height = page.rect.width, page.rect.height
            text_width = measure(text, size)
            x = {"left": MARK_MARGIN, "center": (width - text_width) / 2,
                 "right": width - MARK_MARGIN - text_width}[horizontal]
            baseline = MARK_MARGIN + size * 0.75 if vertical == "top" else height - MARK_MARGIN
            writer = PageWriter(page)
            writer.lines([Line(text, x, baseline, size)])
            writer.commit()
        doc.save(output, garbage=1, deflate=True)
        return {"pages": doc.page_count}
    finally:
        doc.close()


WATERMARK_POSITIONS = ("diagonal", "top", "bottom")
WATERMARK_STRENGTH = {"light": 0.15, "medium": 0.3, "strong": 0.5}


def watermark_options(form: dict) -> dict:
    text = " ".join(str(form.get("text") or "").split())
    if not text:
        raise errors.invalid_request("Bitte geben Sie den Text für das Wasserzeichen ein.")
    if len(text) > 60:
        raise errors.invalid_request("Der Text darf höchstens 60 Zeichen lang sein.")
    return {
        "text": text,
        "position": _choice(form.get("position"), WATERMARK_POSITIONS, "diagonal"),
        "strength": _choice(form.get("strength"), tuple(WATERMARK_STRENGTH), "medium"),
    }


def watermark(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Grey text across or along the edge of every page, over the content
    and partly transparent."""
    import math

    import pymupdf

    from .overlay import PageWriter, measure

    options = watermark_options(options)
    opacity = WATERMARK_STRENGTH[options["strength"]]
    text = options["text"]
    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed)
    try:
        for page in doc:
            width, height = page.rect.width, page.rect.height
            writer = PageWriter(page)
            if options["position"] == "diagonal":
                angle = math.degrees(math.atan2(height, width))
                diagonal = math.hypot(width, height)
                size = min(96.0, 0.75 * diagonal / max(measure(text, 1.0), 0.01))
                writer.mark(text, width / 2, height / 2, size, angle=angle, opacity=opacity)
            else:
                size = min(28.0, 0.8 * width / max(measure(text, 1.0), 0.01))
                y = 18 + size * 0.7 if options["position"] == "top" else height - 18 - size * 0.25
                writer.mark(text, width / 2, y, size, opacity=opacity)
            writer.commit()
        doc.save(output, garbage=1, deflate=True)
        return {"pages": doc.page_count}
    finally:
        doc.close()


# ------------------------------------------------------------- split

def parse_ranges(text: str, count: int | None = None) -> list[tuple[int, int]]:
    """«1-3, 5, 8-» as page ranges, counted from 1. With count, the ranges
    are checked against the page count and an open end is filled in."""
    ranges = []
    parts = [part.strip() for part in str(text or "").replace(";", ",").split(",") if part.strip()]
    if not parts or len(parts) > 100:
        raise errors.invalid_request("Bitte geben Sie Seitenbereiche an, zum Beispiel «1-3, 5, 8-10».")
    for part in parts:
        first, dash, last = part.replace("–", "-").partition("-")
        try:
            a = int(first.strip()) if first.strip() else 1
            b = (int(last.strip()) if last.strip() else (count or a)) if dash else a
        except ValueError:
            raise errors.invalid_request(f"«{part}» ist kein Seitenbereich.") from None
        if a < 1 or b < a:
            raise errors.invalid_request(f"«{part}» ist kein Seitenbereich.")
        if count is not None and b > count:
            raise errors.invalid_request(f"Das PDF hat nur {count} Seiten, «{part}» geht darüber hinaus.")
        ranges.append((a, b))
    return ranges


SPLIT_MODES = ("ranges", "each", "every")


def split_options(form: dict) -> dict:
    mode = _choice(form.get("mode"), SPLIT_MODES, "ranges")
    options = {"mode": mode, "name": str(form.get("name") or "dokument")[:120]}
    if mode == "ranges":
        parse_ranges(form.get("ranges"))
        options["ranges"] = str(form.get("ranges"))[:500]
    elif mode == "every":
        options["every"] = _integer(form.get("every"), 1, 1000, 1, "Die Anzahl Seiten pro Teil muss zwischen 1 und 1000 liegen.")
    return options


def split_parts(options: dict) -> int | None:
    """How many files the split gives, if that is known before the PDF is
    opened: one range gives a PDF, everything else a ZIP."""
    if options["mode"] == "ranges":
        return len(parse_ranges(options["ranges"]))
    return None


def split(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Pages into several PDFs, zipped. A single range gives one PDF."""
    import pymupdf

    options = split_options(options)
    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_ASSEMBLE, errors.assemble_not_allowed)
    try:
        count = doc.page_count
        if options["mode"] == "ranges":
            ranges = parse_ranges(options["ranges"], count)
        else:
            step = 1 if options["mode"] == "each" else options["every"]
            ranges = [(a, min(a + step - 1, count)) for a in range(1, count + 1, step)]

        def part(a: int, b: int) -> bytes:
            out = pymupdf.open()
            try:
                out.insert_pdf(doc, from_page=a - 1, to_page=b - 1)
                return out.tobytes(garbage=1, deflate=True)
            finally:
                out.close()

        if output.suffix == ".pdf":
            output.write_bytes(part(*ranges[0]))
        else:
            width = len(str(count))
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
                for a, b in ranges:
                    pages = f"{a:0{width}d}" if a == b else f"{a:0{width}d}-{b:0{width}d}"
                    z.writestr(f"{options['name']}_seiten-{pages}.pdf", part(a, b))
        return {"pages": count, "parts": len(ranges)}
    finally:
        doc.close()


# ---------------------------------------------------------- passwords

def protect_options(form: dict) -> dict:
    password = str(form.get("password") or "")
    owner = str(form.get("owner_password") or "")
    if len(password) < 4:
        raise errors.invalid_request("Das Passwort muss mindestens 4 Zeichen lang sein.")
    if len(password) > 100 or len(owner) > 100:
        raise errors.invalid_request("Ein Passwort darf höchstens 100 Zeichen lang sein.")
    return {
        "password": password,
        "owner_password": owner,
        "allow_print": _flag(form.get("allow_print")),
        "allow_copy": _flag(form.get("allow_copy")),
        "allow_forms": _flag(form.get("allow_forms")),
    }


def protect(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """AES-256 with a password to open. Without an owner password of its
    own, the password to open also lifts the restrictions."""
    import pymupdf

    from . import pdfdoc

    options = protect_options(options)
    doc = pdfdoc.open_checked(inputs[0], max_pages)
    try:
        if doc.metadata.get("encryption"):
            raise errors.already_protected()
        permissions = pymupdf.PDF_PERM_ACCESSIBILITY
        if options["allow_print"]:
            permissions |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
        if options["allow_copy"]:
            permissions |= pymupdf.PDF_PERM_COPY
        if options["allow_forms"]:
            permissions |= pymupdf.PDF_PERM_FORM | pymupdf.PDF_PERM_ANNOTATE
        doc.save(output, garbage=1, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 user_pw=options["password"], owner_pw=options["owner_password"] or options["password"],
                 permissions=permissions)
        return {"pages": doc.page_count}
    finally:
        doc.close()



def unlock_options(form: dict) -> dict:
    password = str(form.get("password") or "")
    if not password:
        raise errors.invalid_request("Bitte geben Sie das Passwort ein.")
    if len(password) > 100:
        raise errors.invalid_request("Ein Passwort darf höchstens 100 Zeichen lang sein.")
    return {"password": password}


def unlock(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Remove the protection with the password. Restrictions (no printing,
    no copying) are only lifted with the owner password."""
    import pymupdf

    from . import pdfdoc

    options = unlock_options(options)
    with open(inputs[0], "rb") as fh:
        if not pdfdoc.looks_like_pdf(fh.read(1024)):
            raise errors.not_pdf()
    try:
        doc = pymupdf.open(inputs[0], filetype="pdf")
    except Exception:
        raise errors.damaged_pdf() from None
    try:
        if not doc.needs_pass and not doc.metadata.get("encryption"):
            raise errors.not_protected()
        result = doc.authenticate(options["password"])
        if result == 0:
            raise errors.wrong_password()
        if not result & 4:
            # Only the password to open: lifting restrictions needs the owner's.
            needed = (pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY | pymupdf.PDF_PERM_MODIFY
                      | pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_FORM | pymupdf.PDF_PERM_ASSEMBLE)
            if doc.permissions & needed != needed:
                raise errors.owner_password_needed()
        if doc.page_count < 1:
            raise errors.empty_pdf()
        if doc.page_count > max_pages:
            raise errors.too_many_pages(doc.page_count, max_pages)
        doc.save(output, garbage=1, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
        return {"pages": doc.page_count}
    finally:
        doc.close()


# ------------------------------------------------------------ cleaning

_METADATA_NAMES = {
    "title": "Titel", "author": "Autor", "subject": "Thema", "keywords": "Stichwörter",
    "creator": "Erstellt mit", "producer": "PDF erzeugt mit", "creationDate": "Erstellt am",
    "modDate": "Geändert am", "trapped": "Trapped",
}


def clean(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Remove what a PDF tells about its origin: document information, XMP
    metadata, attached files, JavaScript, thumbnails and earlier versions.
    The page content stays as it is."""
    import pymupdf

    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed)
    try:
        found = []
        for key, label in _METADATA_NAMES.items():
            value = (doc.metadata or {}).get(key) or ""
            if value.strip():
                found.append(f"{label}: {value.strip()[:80]}")
        if doc.get_xml_metadata().strip():
            found.append("XMP-Metadaten")
        if doc.embfile_count():
            found.append(f"Angehängte Dateien: {doc.embfile_count()}")
        if doc.version_count > 1:
            found.append(f"Frühere Fassungen im PDF: {doc.version_count - 1}")
        doc.scrub(attached_files=True, clean_pages=False, embedded_files=True, hidden_text=False,
                  javascript=True, metadata=True, redactions=False, redact_images=0, remove_links=False,
                  reset_fields=False, reset_responses=True, thumbnails=True, xml_metadata=True)
        doc.set_metadata({})
        doc.save(output, garbage=3, deflate=True)
        return {"pages": doc.page_count, "removed": found}
    finally:
        doc.close()


# ------------------------------------------------- text, signatures, redaction

MAX_ITEMS = 300
MAX_PLACED_TEXT = 2000
PLACE_SIZES = (6, 48)
SIGNATURE_MAX_SIDE = 3000
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _area(item, pages: int | None) -> tuple[int, tuple[float, float, float, float]]:
    """Page number and box of one item. The box is given as fractions of the
    page as it is shown (rotation applied): x0, y0, x1, y1 between 0 and 1."""
    if not isinstance(item, dict):
        raise errors.invalid_request()
    page, rect = item.get("page"), item.get("rect")
    if not isinstance(page, int) or isinstance(page, bool) or page < 0 or (pages is not None and page >= pages):
        raise errors.invalid_request()
    if not isinstance(rect, list) or len(rect) != 4 \
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rect):
        raise errors.invalid_request()
    x0, y0, x1, y1 = (min(max(float(v), 0.0), 1.0) for v in rect)
    if x1 - x0 < 0.002 or y1 - y0 < 0.002:
        raise errors.invalid_request()
    return page, (x0, y0, x1, y1)


def _display_rect(page, box):
    import pymupdf

    w, h = page.rect.width, page.rect.height
    return pymupdf.Rect(box[0] * w, box[1] * h, box[2] * w, box[3] * h)


def place_options(form: dict, images: int | None = None, pages: int | None = None) -> dict:
    """Checks the items to write: {"type": "text", "page", "rect", "text",
    "size"} or {"type": "image", "page", "rect", "image": index}."""
    items = form.get("items")
    if not isinstance(items, list) or not items:
        raise errors.invalid_request("Bitte setzen Sie zuerst einen Text oder eine Unterschrift auf eine Seite.")
    if len(items) > MAX_ITEMS:
        raise errors.invalid_request(f"Höchstens {MAX_ITEMS} Einträge pro PDF.")
    checked = []
    for item in items:
        page, box = _area(item, pages)
        kind = item.get("type")
        if kind == "text":
            text = str(item.get("text") or "")
            if not text.strip():
                continue
            if len(text) > MAX_PLACED_TEXT:
                raise errors.invalid_request(f"Ein Text darf höchstens {MAX_PLACED_TEXT} Zeichen lang sein.")
            size = item.get("size")
            if not isinstance(size, (int, float)) or isinstance(size, bool) \
                    or not PLACE_SIZES[0] <= size <= PLACE_SIZES[1]:
                raise errors.invalid_request()
            checked.append({"type": "text", "page": page, "rect": list(box), "text": text, "size": float(size)})
        elif kind == "image":
            index = item.get("image")
            if not isinstance(index, int) or isinstance(index, bool) or index < 0 \
                    or (images is not None and index >= images):
                raise errors.invalid_request()
            checked.append({"type": "image", "page": page, "rect": list(box), "image": index})
        else:
            raise errors.invalid_request()
    if not checked:
        raise errors.invalid_request("Bitte geben Sie den Text ein.")
    return {"items": checked}


def _signature(path: Path):
    import pymupdf

    with open(path, "rb") as fh:
        if fh.read(8) != PNG_MAGIC:
            raise errors.not_image()
    try:
        pix = pymupdf.Pixmap(str(path))
    except Exception:
        raise errors.not_image() from None
    if max(pix.width, pix.height) > SIGNATURE_MAX_SIDE:
        raise errors.image_too_large()
    return pix


def place(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Write text and pictures (signatures) into boxes the visitor drew.
    Text is real text in Helvetica, pictures keep their transparency and
    their proportions. Nothing outside the boxes changes."""
    import pymupdf

    from .overlay import PageWriter, TextError, clean_text, layout_multiline

    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed)
    try:
        images = inputs[1:]
        options = place_options(options, len(images), doc.page_count)
        pictures = [_signature(path) for path in images]
        by_page: dict[int, list[dict]] = {}
        for item in options["items"]:
            by_page.setdefault(item["page"], []).append(item)
        for number, items in sorted(by_page.items()):
            page = doc[number]
            writer = PageWriter(page)
            writer.isolate()
            for item in items:
                rect = _display_rect(page, item["rect"])
                if item["type"] == "text":
                    try:
                        lines = layout_multiline(clean_text(item["text"], multiline=True), rect,
                                                 max_size=item["size"], min_size=min(5.0, item["size"]), pad_x=1.0)
                    except TextError:
                        raise errors.invalid_request(
                            f"Ein Text auf Seite {number + 1} passt nicht in seinen Rahmen. "
                            "Ziehen Sie den Rahmen grösser oder wählen Sie eine kleinere Schrift.") from None
                    writer.lines(lines)
                else:
                    page.insert_image(rect * page.derotation_matrix, pixmap=pictures[item["image"]],
                                      keep_proportion=True, rotate=page.rotation, overlay=True)
            writer.commit()
        doc.save(output, garbage=1, deflate=True)
        return {"pages": doc.page_count}
    finally:
        doc.close()


def redact_options(form: dict, pages: int | None = None) -> dict:
    areas = form.get("areas")
    if not isinstance(areas, list) or not areas:
        raise errors.invalid_request("Bitte markieren Sie zuerst, was geschwärzt werden soll.")
    if len(areas) > MAX_ITEMS:
        raise errors.invalid_request(f"Höchstens {MAX_ITEMS} Bereiche pro PDF.")
    checked = []
    for area in areas:
        page, box = _area(area, pages)
        checked.append({"page": page, "rect": list(box)})
    return {"areas": checked}


def redact(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    """Remove for good what lies under the boxes: text, the covered pixels
    of images, vector graphics that lie completely inside, and form fields,
    annotations and links that touch a box. The boxes are filled black. The
    PDF is written anew, so no earlier version of the page is left in it."""
    import pymupdf

    from .layout import contents_textpage

    doc = _open_pdf(inputs[0], max_pages, pymupdf.PDF_PERM_MODIFY, errors.modify_not_allowed)
    try:
        options = redact_options(options, doc.page_count)
        by_page: dict[int, list] = {}
        for area in options["areas"]:
            by_page.setdefault(area["page"], []).append(area["rect"])
        report = []
        for number, boxes in sorted(by_page.items()):
            page = doc[number]
            shown = [_display_rect(page, box) for box in boxes]
            rects = [r * page.derotation_matrix for r in shown]
            for widget in list(page.widgets()):
                if any(widget.rect.intersects(r) for r in rects):
                    page.delete_widget(widget)
            for annot in list(page.annots()):
                if any(annot.rect.intersects(r) for r in rects):
                    page.delete_annot(annot)
            for link in page.get_links():
                if any(link["from"].intersects(r) for r in rects):
                    page.delete_link(link)
            for rect in rects:
                page.add_redact_annot(rect, fill=(0, 0, 0))
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            # A thumbnail of the page would still show the old content.
            if doc.xref_get_key(page.xref, "Thumb")[0] != "null":
                doc.xref_set_key(page.xref, "Thumb", "null")
            # Check: no character may be left with its middle under a box.
            for word in contents_textpage(page).extractRAWDICT().get("blocks", []):
                for line in word.get("lines", []):
                    for span in line.get("spans", []):
                        for char in span.get("chars", []):
                            x0, y0, x1, y1 = char["bbox"]
                            middle = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
                            if char["c"].strip() and any(middle in r for r in shown):
                                raise errors.conversion_failed()
            report.append(f"Seite {number + 1}: {len(boxes)} {'Bereich' if len(boxes) == 1 else 'Bereiche'}")
        doc.save(output, garbage=3, deflate=True, clean=True)
        return {"pages": doc.page_count, "removed": report}
    finally:
        doc.close()


OPTION_PARSERS = {
    "page-numbers": page_number_options,
    "watermark": watermark_options,
    "split": split_options,
    "protect": protect_options,
    "unlock": unlock_options,
}


TOOLS = {
    "pdf-to-word": pdf_to_word,
    "office-to-pdf": office_to_pdf,
    "images-to-pdf": images_to_pdf,
    "merge": merge,
    "arrange": arrange,
    "pdf-to-images": pdf_to_images,
    "page-numbers": page_numbers,
    "watermark": watermark,
    "split": split,
    "protect": protect,
    "unlock": unlock,
    "clean": clean,
    "place": place,
    "redact": redact,
}


# ---------------------------------------------------------------- process

def isolation_works() -> bool:
    """Whether a conversion process can cut itself off from the network."""
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c", "import os; os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _isolate(cpu_seconds: int) -> bool:
    """No network for this process and its children, where the kernel lets
    an unprivileged process have a network namespace of its own. Limits on
    CPU time and on the size of files written. True if the network is cut."""
    try:
        os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
        cut = True
    except (AttributeError, OSError):
        cut = False
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return cut


def run(spec: dict) -> dict:
    tool = TOOLS[spec["tool"]]
    inputs = [Path(p) for p in spec["inputs"]]
    return tool(inputs, Path(spec["output"]), spec.get("options") or {}, int(spec["max_pages"]))


def main(argv: list[str]) -> int:
    logging.disable(logging.CRITICAL)
    # The job comes on stdin, so that passwords never land in a file.
    spec = json.loads(sys.stdin.read())
    isolated = _isolate(int(spec.get("cpu_seconds", 600)))
    global OFFICE_TIMEOUT
    OFFICE_TIMEOUT = float(spec.get("office_timeout", OFFICE_TIMEOUT))
    from . import pdfdoc  # noqa: F401  (quiets MuPDF's own messages)

    try:
        result = run(spec)
    except errors.AppError as exc:
        print(json.dumps({"error": exc.to_dict(), "status": exc.status}))
        return 3
    print(json.dumps({"ok": True, "isolated": isolated, **result}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
