"""Write values onto a page as real text and vector marks.

Text is set in Helvetica. Values that only use Latin-1 characters reference
the standard, non-embedded Helvetica. Anything else (€, Ł, Č, Greek,
Cyrillic) uses the Helvetica-compatible Nimbus Sans that ships with MuPDF
and is embedded into the PDF. CJK text falls back to Droid Sans Fallback.

All positions are display coordinates. The writer converts them to the
unrotated page space that PyMuPDF expects and rotates the text so that it
reads upright on rotated pages.
"""

from __future__ import annotations

import datetime
import functools
import re
import unicodedata
from dataclasses import dataclass

import pymupdf
from pymupdf import mupdf

FONT_MAX = 11.0
FONT_MIN = 5.0
PAD_X = 2.0
LINE_GAP = 0.6          # distance kept between descenders and the line below
LINE_HEIGHT = 1.2

# Extents of Helvetica relative to the font size.
CAP_ASCENT = 0.93       # capitals with diacritics (Ä, Ö, Ü)
X_CENTER = 0.26         # baseline offset that centers cap height and descender
DESCENT = 0.21

EMBEDDED_HELV = "pfnimbus"
EMBEDDED_CJK = "pfcjk"

_font_cache: dict[str, pymupdf.Font] = {}


def font(key: str) -> pymupdf.Font:
    """key is "helv" or "cjk"."""
    if key not in _font_cache:
        _font_cache[key] = pymupdf.Font(key)
    return _font_cache[key]


class TextError(Exception):
    """The value cannot be written into its box. `reason` is a German sentence fragment."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def clean_text(text: str, multiline: bool = False) -> str:
    """Normalize a value before layout: composed characters, no control codes."""
    text = unicodedata.normalize("NFC", str(text))
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    if not multiline:
        text = text.replace("\n", " ")
    kept = []
    for ch in text:
        if ch == "\n" or unicodedata.category(ch)[0] != "C":
            kept.append(ch)
    text = "".join(kept)
    if multiline:
        return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
    return text.strip()


def is_plain(text: str) -> bool:
    """True if the standard Helvetica with WinAnsi encoding can show the text
    the way PyMuPDF writes it (Latin-1 only)."""
    return all(ord(ch) < 256 for ch in text)


def split_runs(text: str) -> list[tuple[str, str]]:
    """Split text into runs by the font that has the glyphs: ("helv" | "cjk", run)."""
    runs: list[tuple[str, str]] = []
    missing: list[str] = []
    helv = font("helv")
    for ch in text:
        if ch == " " or ord(ch) < 256 or helv.has_glyph(ord(ch)):
            key = "helv"
        elif font("cjk").has_glyph(ord(ch)):
            key = "cjk"
        else:
            if ch not in missing:
                missing.append(ch)
            continue
        if runs and runs[-1][0] == key:
            runs[-1] = (key, runs[-1][1] + ch)
        else:
            runs.append((key, ch))
    if missing:
        shown = " ".join(missing[:8])
        raise TextError(f"enthält Zeichen, die nicht dargestellt werden können: {shown}")
    return runs


@functools.lru_cache(maxsize=8192)
def _advance(key: str, ch: str) -> float:
    """Width of one character at font size 1. Text has no kerning here, so
    the width of a text is the sum of its characters times the font size."""
    return font(key).text_length(ch, fontsize=1)


def _char_widths(text: str, size: float) -> list[float]:
    return [_advance(key, ch) * size for key, run in split_runs(text) for ch in run]


def measure(text: str, size: float) -> float:
    return sum(_char_widths(text, size))


@dataclass
class Line:
    text: str
    x: float
    baseline: float
    size: float


def _wrap(text: str, width, size: float) -> list[str]:
    """Break text into lines. `width` is a number, or a function that gives
    the width of line n for boxes whose lines differ in length."""
    width_of = width if callable(width) else (lambda _n: width)
    lines: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        current = ""
        for word in words:
            trial = word if not current else current + " " + word
            if measure(trial, size) <= width_of(len(lines)):
                current = trial
                continue
            if current:
                lines.append(current)
                current = ""
            # A single word wider than the box is broken between characters.
            # The widths are added up once: measuring every prefix again makes
            # a long word without spaces take minutes.
            if word and measure(word, size) > width_of(len(lines)):
                widths = _char_widths(word, size)
                start = 0
                while True:
                    limit = width_of(len(lines))
                    end, used = start, 0.0
                    while end < len(word) and (end == start or used + widths[end] <= limit):
                        used += widths[end]
                        end += 1
                    if end == len(word):
                        break                 # the rest fits on a line
                    lines.append(word[start:end])
                    start = end
                word = word[start:]
            current = word
        lines.append(current)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def layout_single(text: str, rect: pymupdf.Rect, *, valign: str = "bottom", max_size: float = FONT_MAX,
                  min_size: float = FONT_MIN, pad_x: float = PAD_X, align: int = 0) -> list[Line]:
    """Fit one line of text into the box. The size follows the box height up
    to max_size and shrinks if the text is too wide."""
    if not text:
        return []
    avail_w = max(rect.width - 2 * pad_x, 1.0)
    size = min(max_size, rect.height / (CAP_ASCENT + DESCENT + 0.05))
    if size < min(min_size, 4.0):
        raise TextError("passt nicht hinein, weil das Feld zu niedrig ist")
    width = measure(text, size)
    if width > avail_w:
        size = size * avail_w / width
        if size < min_size:
            raise TextError("ist zu lang für das Feld")
        width = measure(text, size)
    if valign == "center":
        baseline = (rect.y0 + rect.y1) / 2 + X_CENTER * size
    elif valign == "top":
        baseline = rect.y0 + 1.0 + CAP_ASCENT * size
    else:
        baseline = rect.y1 - DESCENT * size - LINE_GAP
    if align == 1:
        x = rect.x0 + (rect.width - width) / 2
    elif align == 2:
        x = rect.x1 - pad_x - width
    else:
        x = rect.x0 + pad_x
    return [Line(text, x, baseline, size)]


def layout_multiline(text: str, rect: pymupdf.Rect, *, rules: list[tuple[float, float, float]] | None = None,
                     max_size: float = FONT_MAX, min_size: float = FONT_MIN, pad_x: float = PAD_X) -> list[Line]:
    """Wrap text into the box. With `rules` (the ruled lines of the area as
    x0, x1, y) every text line sits on one rule and is as long as that rule:
    the first one is often shorter because a label stands in front of it.
    The size shrinks until all of the text fits."""
    if not text:
        return []
    avail_w = max(rect.width - 2 * pad_x, 1.0)
    if rules:
        rules = sorted(rules, key=lambda r: r[2])
        ys = [r[2] for r in rules]
        spacing = min([b - a for a, b in zip(ys, ys[1:])] + [ys[0] - rect.y0])
        size = min(max_size, spacing / (CAP_ASCENT + DESCENT + 0.05))
        size = max(size, min_size)

        def width_of(n: int) -> float:
            x0, x1, _ = rules[min(n, len(rules) - 1)]
            return max(x1 - x0 - 2 * pad_x, 1.0)

        while True:
            lines = _wrap(text, width_of, size)
            if len(lines) <= len(rules):
                return [Line(t, rules[i][0] + pad_x, rules[i][2] - DESCENT * size - LINE_GAP, size)
                        for i, t in enumerate(lines) if t]
            if size <= min_size:
                raise TextError("ist zu lang für das Feld")
            size = max(min_size, size - 0.5)
    size = min(max_size, max(min_size, (rect.height - 2.0) / (CAP_ASCENT + DESCENT)))
    while True:
        lines = _wrap(text, avail_w, size)
        step = LINE_HEIGHT * size
        needed = CAP_ASCENT * size + (len(lines) - 1) * step + DESCENT * size + 2.0
        if needed <= rect.height + 0.01:
            first = rect.y0 + 1.0 + CAP_ASCENT * size
            return [Line(t, rect.x0 + pad_x, first + i * step, size) for i, t in enumerate(lines) if t]
        if size <= min_size:
            raise TextError("ist zu lang für das Feld")
        size = max(min_size, size - 0.5)


_SEPARATORS = set(" .-/:")


def layout_cells(text: str, cells: list[pymupdf.Rect], *, max_size: float = FONT_MAX) -> list[Line]:
    """One character per cell, centered, for comb fields such as IBAN boxes."""
    chars = list(text)
    if len(chars) > len(cells):
        chars = [c for c in chars if c not in _SEPARATORS]
    if len(chars) > len(cells):
        raise TextError(f"hat mehr Zeichen als Kästchen ({len(cells)})")
    lines: list[Line] = []
    height = min(c.height for c in cells)
    width = min(c.width for c in cells)
    size = max(FONT_MIN, min(max_size, height / (CAP_ASCENT + DESCENT + 0.05), width / 0.8))
    for ch, cell in zip(chars, cells):
        if ch == " ":
            continue
        w = measure(ch, size)
        baseline = (cell.y0 + cell.y1) / 2 + X_CENTER * size
        lines.append(Line(ch, cell.x0 + (cell.width - w) / 2, baseline, size))
    return lines


_ISO_DATE = re.compile(r"^(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})$")
_SWISS_DATE = re.compile(r"^(?P<d>\d{1,2})\.\s?(?P<m>\d{1,2})\.\s?(?P<y>\d{4})$")
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_MONTHS_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                "October", "November", "December"]


def parse_date(text: str, pattern: str | None = None) -> str | None:
    """The reverse of format_date: the ISO date for a formatted value, or
    None if the value does not round-trip through the pattern."""
    text = str(text).strip()
    if not pattern:
        m = _SWISS_DATE.match(text) or _ISO_DATE.match(text)
        candidates = [(int(m.group("y")), int(m.group("m")), int(m.group("d")))] if m else []
    else:
        numbers = [int(n) for n in re.findall(r"\d+", text)]
        names = [i + 1 for i, name in enumerate(_MONTHS) if name.lower() in text.lower()]
        order = [ch for ch, _ in re.findall(r"((d|m|y))\2*", pattern)]
        candidates = []
        if sorted(order) == ["d", "m", "y"]:
            if len(numbers) == 3:
                got = dict(zip(order, numbers))
                candidates.append((got["y"], got["m"], got["d"]))
            elif len(numbers) == 2 and len(names) == 1:
                got = dict(zip([o for o in order if o != "m"], numbers))
                candidates.append((got["y"], names[0], got["d"]))
        # A two-digit year is ambiguous. Prefer the century that does not put
        # the date far into the future.
        soon = datetime.date.today().year + 10
        candidates = [(y + c, m, d) for y, m, d in candidates
                      for c in (((2000, 1900) if 2000 + y <= soon else (1900, 2000)) if y < 100 else (0,))]
    for year, month, day in candidates:
        iso = f"{year:04d}-{month:02d}-{day:02d}"
        try:
            if format_date(iso, pattern) == text or (not pattern and _ISO_DATE.match(text)):
                return iso
        except TextError:
            continue
    return None


def format_date(value: str, pattern: str | None = None) -> str:
    """Turn the ISO date of an <input type="date"> into DD.MM.YYYY, or into
    the pattern of an Acrobat date field (d, dd, m, mm, yy, yyyy)."""
    value = str(value).strip()
    m = _ISO_DATE.match(value) or _SWISS_DATE.match(value)
    if not m:
        raise TextError("ist kein gültiges Datum")
    year, month, day = int(m.group("y")), int(m.group("m")), int(m.group("d"))
    try:
        datetime.date(year, month, day)
    except ValueError:
        raise TextError("ist kein gültiges Datum") from None
    if not pattern:
        return f"{day:02d}.{month:02d}.{year:04d}"
    months, full = _MONTHS, _MONTHS_FULL
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        j = i
        while j < len(pattern) and pattern[j] == ch:
            j += 1
        n = j - i
        if ch == "d":
            out.append(f"{day:02d}" if n >= 2 else str(day))
        elif ch == "m":
            out.append(full[month - 1] if n >= 4 else months[month - 1] if n == 3 else f"{month:02d}" if n == 2 else str(month))
        elif ch == "y":
            out.append(f"{year:04d}" if n >= 4 else f"{year % 100:02d}")
        else:
            out.append(pattern[i:j])
        i = j
    return "".join(out)


class PageWriter:
    """Collects everything written to one page and commits it as one content stream."""

    def __init__(self, page: pymupdf.Page):
        self.page = page
        self.rotation = page.rotation
        self.derotation = page.derotation_matrix
        self.shape = page.new_shape()
        self._fonts: set[str] = set()
        self._helv: bool | None = None
        self.dirty = False
        self._isolated = False

    def isolate(self) -> None:
        """Enclose the existing page contents in q ... Q, so that what is
        added afterwards starts from the default graphics state. Content
        streams may leave a scaled coordinate system or a clip path behind."""
        if self._isolated:
            return
        self._isolated = True
        if self.page.get_contents():
            pymupdf.TOOLS._insert_contents(self.page, b"q\n", False)
            pymupdf.TOOLS._insert_contents(self.page, b"\nQ\n", True)

    def _point(self, x: float, y: float) -> pymupdf.Point:
        return pymupdf.Point(x, y) * self.derotation

    def _register(self, name: str, xref: int) -> None:
        """List the font in the resources of the page itself. PyMuPDF skips
        that when a form XObject on the page already uses a font under the
        same name, and the text would point at a font the page does not
        have."""
        obj = pymupdf._as_pdf_page(self.page).obj()
        resources = mupdf.pdf_dict_get_inheritable(obj, pymupdf.PDF_NAME("Resources"))
        if not mupdf.pdf_is_dict(resources):
            resources = mupdf.pdf_dict_put_dict(obj, pymupdf.PDF_NAME("Resources"), 2)
        fonts = mupdf.pdf_dict_get(resources, pymupdf.PDF_NAME("Font"))
        if not mupdf.pdf_is_dict(fonts):
            fonts = mupdf.pdf_dict_put_dict(resources, pymupdf.PDF_NAME("Font"), 2)
        if not mupdf.pdf_dict_gets(fonts, name).m_internal:
            pdf = pymupdf._as_pdf_document(self.page.parent)
            mupdf.pdf_dict_puts(fonts, name, mupdf.pdf_new_indirect(pdf, xref, 0))

    def _standard_helvetica(self) -> bool:
        """Whether the name «helv» stands for the standard Helvetica on this
        page. PyMuPDF reuses a font the page already has under that name,
        whatever it is. If it is something else, all text is set in the
        embedded font instead."""
        if self._helv is None:
            doc = self.page.parent
            xref = self.page.insert_font(fontname="helv")
            self._helv = (doc.xref_get_key(xref, "BaseFont")[1] == "/Helvetica"
                          and doc.xref_get_key(xref, "Encoding")[1] == "/WinAnsiEncoding"
                          and doc.xref_get_key(xref, "FontDescriptor")[0] == "null")
            if self._helv:
                self._register("helv", xref)
        return self._helv

    def _fontname(self, key: str, plain: bool) -> str:
        if key == "helv" and plain and self._standard_helvetica():
            return "helv"
        name = EMBEDDED_HELV if key == "helv" else EMBEDDED_CJK
        if name not in self._fonts:
            xref = self.page.insert_font(fontname=name, fontbuffer=font(key).buffer)
            self._register(name, xref)
            self._fonts.add(name)
        return name

    def lines(self, lines: list[Line]) -> None:
        for line in lines:
            plain = is_plain(line.text)
            x = line.x
            for key, run in split_runs(line.text):
                self.shape.insert_text(
                    self._point(x, line.baseline),
                    run,
                    fontname=self._fontname(key, plain),
                    fontsize=line.size,
                    color=(0, 0, 0),
                    rotate=self.rotation,
                )
                x += font(key).text_length(run, fontsize=line.size)
                self.dirty = True

    def mark(self, text: str, cx: float, cy: float, size: float, *, angle: float = 0.0, opacity: float = 1.0,
             color: tuple[float, float, float] = (0.45, 0.45, 0.45)) -> None:
        """One line centered on (cx, cy), turned by `angle` degrees so that
        it rises to the right, partly transparent. For watermarks."""
        text = clean_text(text)
        plain = is_plain(text)
        x = cx - measure(text, size) / 2
        baseline = cy + X_CENTER * size
        # A rotation reads the same in display and in page space.
        morph = (self._point(cx, cy), pymupdf.Matrix(angle)) if angle else None
        for key, run in split_runs(text):
            self.shape.insert_text(
                self._point(x, baseline), run, fontname=self._fontname(key, plain), fontsize=size,
                color=color, fill_opacity=opacity, rotate=self.rotation, morph=morph)
            x += font(key).text_length(run, fontsize=size)
            self.dirty = True

    def cross(self, rect: pymupdf.Rect) -> None:
        """A centered X inside the box."""
        side = min(rect.width, rect.height)
        half = side * 0.32
        cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
        self.shape.draw_line(self._point(cx - half, cy - half), self._point(cx + half, cy + half))
        self.shape.draw_line(self._point(cx - half, cy + half), self._point(cx + half, cy - half))
        self.shape.finish(color=(0, 0, 0), width=max(0.7, side * 0.11), lineCap=1, closePath=False)
        self.dirty = True

    def commit(self) -> None:
        if self.dirty:
            self.isolate()
            self.shape.commit(overlay=True)
            self.dirty = False
