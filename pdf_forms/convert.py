"""Conversions between PDF, Word and images, and page operations.

Each conversion runs in a process of its own, started by jobs.py:

    python -m pdf_forms.convert job.json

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
import struct
import subprocess
import sys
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
}
IMAGE_TYPES = (".jpg", ".jpeg", ".png")

# LibreOffice settings for every conversion: no macros, no update check, no
# loading of linked content from elsewhere.
_OFFICE_SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="UseLocking" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Jobs/Jobs/org.openoffice.Office.Jobs:Job['UpdateCheck']/Arguments"><prop oor:name="AutoCheckEnabled" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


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
    if suffix == ".doc":
        return head == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    if not head.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if suffix == ".docx":
                return "word/document.xml" in names
            if suffix == ".odt":
                return "mimetype" in names and z.read("mimetype").strip() == b"application/vnd.oasis.opendocument.text"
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


def word_to_pdf(inputs: list[Path], output: Path, options: dict, max_pages: int) -> dict:
    source = inputs[0]
    if source.suffix.lower() not in OFFICE_TYPES or not office_kind_ok(source):
        raise errors.not_office()
    binary = office_binary()
    if not binary:
        raise errors.tool_missing()
    work = output.parent
    profile = work / "office-profile"
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(_OFFICE_SETTINGS, encoding="utf-8")
    outdir = work / "office-out"
    outdir.mkdir(exist_ok=True)
    result = subprocess.run(
        [binary, "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo",
         f"-env:UserInstallation={profile.as_uri()}",
         "--convert-to", "pdf:writer_pdf_Export", "--outdir", str(outdir), str(source)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    produced = outdir / (source.stem + ".pdf")
    if result.returncode != 0 or not produced.exists():
        raise errors.conversion_failed()
    produced.replace(output)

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


TOOLS = {
    "pdf-to-word": pdf_to_word,
    "word-to-pdf": word_to_pdf,
    "images-to-pdf": images_to_pdf,
    "merge": merge,
    "arrange": arrange,
    "pdf-to-images": pdf_to_images,
}


# ---------------------------------------------------------------- process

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
    spec = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    _isolate(int(spec.get("cpu_seconds", 600)))
    from . import pdfdoc  # noqa: F401  (quiets MuPDF's own messages)

    try:
        result = run(spec)
    except errors.AppError as exc:
        print(json.dumps({"error": exc.to_dict(), "status": exc.status}))
        return 3
    print(json.dumps({"ok": True, **result}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
