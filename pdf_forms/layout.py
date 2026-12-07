"""Text of a page as phrases with positions, in display coordinates.

A phrase is a run of words that belong together: a label such as
"Geburtsdatum:" or a sentence. Blanks that were typed as characters
("______" or ".........") are returned separately as fillers, because they
mark places to write on, not text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf
from pymupdf import mupdf

# Share of the font size that Helvetica-like glyphs reach above and below the
# baseline. MuPDF's character boxes are much taller than the ink.
ASCENT = 0.78
DESCENT = 0.22

_UNDERSCORES = set("_＿")
_DOTS = set(".…·․‥")

# Checkboxes are often set as characters: a box from a symbol font, or one
# of these. They are not text. The image of the page shows them as boxes.
_SYMBOL_FONT = re.compile(r"dingbat|wingding|webding|symbol", re.IGNORECASE)
_BOX_CHARS = set("☐☑☒□■▢▣◻◼◽◾❏❐❑❒⬜⬛○◯●❍")
_BREAK = "\x00"


@dataclass
class Phrase:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    baseline: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def rect(self) -> pymupdf.Rect:
        return pymupdf.Rect(self.x0, self.y0, self.x1, self.y1)


@dataclass
class Filler:
    """A blank made of underscore or dot characters."""

    x0: float
    x1: float
    y: float
    size: float
    kind: str  # "underscore" or "dots"


@dataclass
class _Char:
    c: str
    x0: float
    x1: float
    baseline: float
    size: float


def _filler_class(ch: str) -> str | None:
    if ch in _UNDERSCORES:
        return "underscore"
    if ch in _DOTS:
        return "dots"
    return None


def _line_chars(line: dict) -> list[_Char]:
    chars: list[_Char] = []
    for span in line["spans"]:
        size = float(span["size"])
        symbols = bool(_SYMBOL_FONT.search(span.get("font", "")))
        for ch in span["chars"]:
            x0, _, x1, _ = ch["bbox"]
            c = _BREAK if symbols or ch["c"] in _BOX_CHARS else ch["c"]
            chars.append(_Char(c, min(x0, x1), max(x0, x1), ch["origin"][1], size))
    chars.sort(key=lambda k: (k.x0, k.x1))
    return chars


def _is_horizontal(line: dict) -> bool:
    dx, dy = line.get("dir", (1.0, 0.0))
    return dx > 0.9 and abs(dy) < 0.2


def _split_line(chars: list[_Char]) -> tuple[list[Phrase], list[Filler]]:
    phrases: list[Phrase] = []
    fillers: list[Filler] = []
    n = len(chars)
    i = 0
    current: list[_Char] = []

    def flush() -> None:
        nonlocal current
        while current and current[-1].c.isspace():
            current.pop()
        while current and current[0].c.isspace():
            current.pop(0)
        if current:
            text = "".join(k.c for k in current)
            text = " ".join(text.split())
            if text:
                size = sorted(k.size for k in current)[len(current) // 2]
                base = sorted(k.baseline for k in current)[len(current) // 2]
                phrases.append(Phrase(
                    text=text,
                    x0=current[0].x0,
                    x1=max(k.x1 for k in current),
                    y0=base - ASCENT * size,
                    y1=base + DESCENT * size,
                    size=size,
                    baseline=base,
                ))
        current = []

    while i < n:
        ch = chars[i]
        if ch.c == _BREAK:
            flush()
            i += 1
            continue
        cls = _filler_class(ch.c)
        if cls:
            # Collect the run. Dot leaders are sometimes typed ". . . . .".
            j = i
            count = 0
            last = i
            while j < n:
                cj = chars[j]
                if _filler_class(cj.c) == cls:
                    count += 2 if cj.c == "…" else 1
                    last = j
                    j += 1
                elif cls == "dots" and cj.c == " " and j + 1 < n and _filler_class(chars[j + 1].c) == cls:
                    j += 1
                else:
                    break
            need = 3 if cls == "underscore" else 5
            if count >= need:
                flush()
                run = chars[i:last + 1]
                size = run[0].size
                base = run[0].baseline
                # Underscores hang slightly below the baseline, dots sit on it.
                y = base + 0.07 * size if cls == "underscore" else base - 0.10 * size
                fillers.append(Filler(run[0].x0, run[-1].x1, y, size, cls))
                i = last + 1
                continue
        if current:
            prev = current[-1]
            gap = ch.x0 - prev.x1
            if gap > 0.8 * max(ch.size, prev.size):
                flush()
            elif ch.c == " " and prev.c == " " and len(current) >= 2 and current[-2].c == " ":
                # Three spaces in a row separate columns typed with the space bar.
                flush()
        current.append(ch)
        i += 1
    flush()
    return phrases, fillers


_TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_MEDIABOX_CLIP


def contents_textpage(page: pymupdf.Page, flags: int = _TEXT_FLAGS) -> pymupdf.TextPage:
    """The text of the page contents alone, in display coordinates.

    page.get_text() is not used for two reasons: it includes the values of
    form fields and the text of annotations, and on rotated pages it resets
    the rotation while it runs, which marks the document as changed.
    """
    fz = page.this
    if isinstance(fz, mupdf.PdfPage):
        fz = fz.super()
    stext = mupdf.FzStextPage(mupdf.fz_bound_page(fz))
    device = mupdf.fz_new_stext_device(stext, mupdf.FzStextOptions(flags))
    mupdf.fz_run_page_contents(fz, device, mupdf.FzMatrix(), mupdf.FzCookie())
    mupdf.fz_close_device(device)
    return pymupdf.TextPage(stext)


def plain_text(page: pymupdf.Page) -> str:
    """The words of the page contents, without form field values."""
    words = contents_textpage(page).extractWORDS()
    return " ".join(w[4] for w in words)


def page_text(page: pymupdf.Page) -> tuple[list[Phrase], list[Filler]]:
    """Phrases and fillers of a page that has a text layer."""
    data = contents_textpage(page).extractRAWDICT()
    phrases: list[Phrase] = []
    fillers: list[Filler] = []
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            if not _is_horizontal(line):
                continue
            chars = _line_chars(line)
            if not chars:
                continue
            p, f = _split_line(chars)
            phrases.extend(p)
            fillers.extend(f)
    return phrases, fillers


def phrases_from_words(words: list[tuple]) -> list[Phrase]:
    """Group OCR words (x0, y0, x1, y1, text, block, line, ...) into phrases.

    OCR boxes hug the ink, so the baseline is estimated from the box.
    """
    lines: dict[tuple, list[tuple]] = {}
    for w in words:
        text = str(w[4]).strip()
        if not text:
            continue
        key = (w[5], w[6]) if len(w) >= 7 else (0, round((w[1] + w[3]) / 2 / 6))
        lines.setdefault(key, []).append(w)
    phrases: list[Phrase] = []
    for items in lines.values():
        items.sort(key=lambda w: w[0])
        heights = sorted(w[3] - w[1] for w in items)
        line_h = heights[len(heights) // 2]
        group: list[tuple] = []

        def flush() -> None:
            if not group:
                return
            y0 = min(w[1] for w in group)
            y1 = max(w[3] for w in group)
            size = max(line_h / 0.72, 4.0)
            phrases.append(Phrase(
                text=" ".join(str(w[4]).strip() for w in group),
                x0=group[0][0],
                x1=max(w[2] for w in group),
                y0=y0,
                y1=y1,
                size=size,
                baseline=y1 - 0.12 * (y1 - y0),
            ))
            group.clear()

        for w in items:
            if group and w[0] - group[-1][2] > 1.1 * max(line_h, 5.0):
                flush()
            group.append(w)
        flush()
    return phrases
