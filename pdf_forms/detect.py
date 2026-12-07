"""Turn the lines and boxes of a page into fields.

The geometry comes from the page image (raster.py), the labels from the text
of the page. What counts as a field:

- a small empty square or circle: checkbox, or radio option when its
  neighbours on the row read like alternatives (Ja / Nein)
- a row of small equal boxes: one text field with a character per box
- an empty box or table cell, also a box with its label in the top line
- a horizontal line with free room above it and a label next to it
- lines stacked under each other: one multiline field

The result will not be right for every form. «Felder prüfen» is where the
user corrects it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf

from . import labels
from .layout import Phrase
from .model import Field
from .raster import Geometry, HLine, Region

CHECK_MIN = 4.5          # side of the smallest and largest checkbox, in points
CHECK_MAX = 22.0
COMB_MAX_W = 26.0        # widest box of a comb field
BOX_MIN_W = 20.0
BOX_MIN_H = 9.0
MULTILINE_H = 30.0       # a box this high takes several lines of text
WRITE_MIN = 7.5          # least free height above a line that still takes text
WRITE_MAX = 15.0
SIGN_MAX = 40.0
RULE_MIN_GAP = 9.0       # spacing of ruled lines that belong together
RULE_MAX_GAP = 30.0

_EXCLUSIVE = (
    {"ja", "nein"}, {"yes", "no"}, {"oui", "non"}, {"sì", "si", "no"},
    {"herr", "frau", "divers"}, {"männlich", "weiblich", "divers"}, {"m", "w", "d"},
)
_SIGNATURE = re.compile(r"unterschrift|signatur|unterzeichn|\bvisum\b|\bsignature\b", re.IGNORECASE)
_DATE = re.compile(r"datum|\bdate\b|geboren am|\bgeb\.", re.IGNORECASE)
_PLACE = re.compile(r"\bort\b", re.IGNORECASE)


@dataclass
class _Candidate:
    kind: str                         # line, rules, box, cells, check
    rect: pymupdf.Rect                # where the value goes
    type: str = "text"
    label: str = ""
    required: bool = False
    group: str | None = None
    valign: str = "bottom"
    rules: list[tuple[float, float, float]] | None = None
    cells: list[pymupdf.Rect] | None = None
    round: bool = False
    labelled: bool = False
    free: float = 0.0                 # free height above a line
    line: HLine | None = None
    region: Region | None = None
    label_rect: pymupdf.Rect | None = None
    members: list["_Candidate"] = field(default_factory=list)


def _holds(r: Region | pymupdf.Rect, p: Phrase) -> bool:
    return r.x0 <= p.cx <= r.x1 and r.y0 <= p.cy <= r.y1


def _letter_hole(r: Region, phrases: list[Phrase]) -> bool:
    """The inside of an O or a D is an enclosed area as well."""
    cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
    return any(p.x0 - 0.5 <= cx <= p.x1 + 0.5 and p.y0 <= cy <= p.y1 and r.height <= p.size for p in phrases)


def _blank(geo: Geometry, r: Region, phrases: list[Phrase], limit: float = 0.015) -> bool:
    # The corners of a circle's bounding box lie on its outline.
    inset = 0.16 * min(r.width, r.height) if r.fill < 0.9 else min(1.0, r.width / 5, r.height / 5)
    if geo.ink(r.x0 + inset, r.y0 + inset, r.x1 - inset, r.y1 - inset) > limit:
        return False
    return not any(_holds(r, p) for p in phrases)


def _combs(blank_boxes: list[Region]) -> tuple[list[list[Region]], set[int]]:
    """Runs of three or more equal small boxes that touch each other."""
    small = [r for r in blank_boxes if r.width <= COMB_MAX_W and 8.0 <= r.height <= 30.0 and r.fill >= 0.9]
    small.sort(key=lambda r: (round(r.y0 / 2), r.x0))
    runs: list[list[Region]] = []
    current: list[Region] = []
    for r in small:
        last = current[-1] if current else None
        if (last and abs(r.y0 - last.y0) <= 1.2 and abs(r.y1 - last.y1) <= 1.2
                and -0.5 <= r.x0 - last.x1 <= 3.0 and 0.8 <= r.width / last.width <= 1.25):
            current.append(r)
            continue
        if len(current) >= 3:
            runs.append(current)
        current = [r]
    if len(current) >= 3:
        runs.append(current)
    return runs, {id(r) for run in runs for r in run}


def _is_border(line: HLine, regions: list[Region]) -> bool:
    """A line that closes in boxes above or below is the edge of a box or a
    table, not a line to write on."""
    covered = 0.0
    for r in regions:
        if abs(r.y0 - line.bottom) <= 1.6 or abs(r.y1 - line.top) <= 1.6:
            covered += max(0.0, min(line.x1, r.x1) - max(line.x0, r.x0))
    return covered >= 0.6 * line.width


def _line_candidates(geo: Geometry, phrases: list[Phrase], regions: list[Region]) -> list[_Candidate]:
    found: list[_Candidate] = []
    for line in geo.hlines:
        if _is_border(line, regions):
            continue
        cx, cy = (line.x0 + line.x1) / 2, (line.top + line.bottom) / 2
        if any(p.x0 <= cx <= p.x1 and p.y0 <= cy <= p.y1 for p in phrases):
            continue                              # a stroke of a large letter
        free = geo.free_above(line.x0 + 1, line.x1 - 1, line.top, SIGN_MAX + 5)
        if free - 1 < WRITE_MIN:
            continue                              # underlined text, or no room to write
        height = min(free - 1, WRITE_MAX)
        rect = pymupdf.Rect(line.x0, line.top - height, line.x1, line.top)
        found.append(_Candidate("line", rect, free=free, line=line))
    return found


def _box_candidates(geo: Geometry, phrases: list[Phrase], boxes: list[Region],
                    taken: set[int]) -> list[_Candidate]:
    found: list[_Candidate] = []
    for r in boxes:
        if r.width < BOX_MIN_W or r.height < BOX_MIN_H or r.fill < 0.9:
            continue
        inside = [i for i, p in enumerate(phrases) if _holds(r, p)]
        if not inside:
            if geo.ink(r.x0 + 1, r.y0 + 1, r.x1 - 1, r.y1 - 1) > 0.015:
                continue
            rect = pymupdf.Rect(r.x0 + 0.5, r.y0 + 0.5, r.x1 - 0.5, r.y1 - 0.5)
            c = _Candidate("box", rect, region=r)
        else:
            # A box with its label in the top line and room to write below.
            texts = [phrases[i] for i in inside]
            if max(p.y1 for p in texts) - min(p.y0 for p in texts) > 1.3 * max(p.size for p in texts):
                continue
            top = max(p.y1 for p in texts) + 1.0
            if r.y1 - top < 12.0 or geo.ink(r.x0 + 1, top, r.x1 - 1, r.y1 - 1) > 0.01:
                continue
            rect = pymupdf.Rect(r.x0 + 0.5, top, r.x1 - 0.5, r.y1 - 0.5)
            c = _Candidate("box", rect, region=r, labelled=True)
            text = " ".join(p.text for p in sorted(texts, key=lambda p: p.x0))
            c.label, c.required = labels.clean_label(text)
            taken.update(inside)
        if c.rect.height >= MULTILINE_H:
            c.type, c.valign = "multiline", "top"
        else:
            c.valign = "center"
        found.append(c)
    return found


def _column_header(c: _Candidate, regions: list[Region], phrases: list[Phrase]) -> str:
    """Label for an empty table cell: the text of the nearest filled cell
    above it in the same column, with the row number."""
    r = c.region
    column = [o for o in regions if o is not r and abs(o.x0 - r.x0) <= 2 and abs(o.x1 - r.x1) <= 2 and o.y1 <= r.y0 + 1]
    column.sort(key=lambda o: -o.y1)
    edge = r.y0
    row = 1
    for o in column:
        if edge - o.y1 > 4:
            break
        texts = sorted((p for p in phrases if _holds(o, p)), key=lambda p: (round(p.y0), p.x0))
        if texts:
            head, _ = labels.clean_label(" ".join(p.text for p in texts))
            return f"{head} ({row})" if head and row > 1 else head
        edge = o.y0
        row += 1
    return ""


def _merge_rules(lines: list[_Candidate]) -> list[_Candidate]:
    """Lines stacked under each other with the same right end are one area
    for several lines of text. Only the first one carries a label."""
    lines = sorted(lines, key=lambda c: (c.rect.y1, c.rect.x0))
    merged: list[_Candidate] = []
    used: set[int] = set()
    for i, first in enumerate(lines):
        if i in used:
            continue
        group = [first]
        spacing = None
        for j in range(i + 1, len(lines)):
            nxt = lines[j]
            if j in used or nxt.labelled:
                continue
            last = group[-1]
            gap = nxt.rect.y1 - last.rect.y1
            if gap < RULE_MIN_GAP:
                continue
            if gap > RULE_MAX_GAP or (spacing and abs(gap - spacing) > 0.25 * spacing):
                break
            if abs(nxt.rect.x1 - first.rect.x1) > 2.5 or nxt.rect.x0 > first.rect.x0 + 2.5:
                continue
            spacing = spacing or gap
            group.append(nxt)
            used.add(j)
        if len(group) == 1:
            merged.append(first)
            continue
        rect = pymupdf.Rect(min(c.rect.x0 for c in group), first.rect.y0,
                            max(c.rect.x1 for c in group), group[-1].rect.y1)
        both = _Candidate("rules", rect, type="multiline", label=first.label, required=first.required,
                          labelled=first.labelled, valign="top")
        both.rules = [(c.rect.x0, c.rect.x1, c.rect.y1) for c in group]
        merged.append(both)
    return merged


def _radio_groups(checks: list[_Candidate], phrases: list[Phrase], taken: set[int]) -> None:
    """Checkboxes next to each other on a row become one radio group when
    their labels are alternatives or when they are round."""
    rows: list[list[_Candidate]] = []
    for c in sorted(checks, key=lambda c: (c.rect.y0, c.rect.x0)):
        for row in rows:
            first = row[0].rect
            if min(first.y1, c.rect.y1) - max(first.y0, c.rect.y0) >= 0.5 * min(first.height, c.rect.height):
                row.append(c)
                break
        else:
            rows.append([c])
    names: set[str] = set()
    for row in rows:
        row.sort(key=lambda c: c.rect.x0)
        runs: list[list[_Candidate]] = [[row[0]]]
        for c in row[1:]:
            if c.rect.x0 - runs[-1][-1].rect.x1 <= 160:
                runs[-1].append(c)
            else:
                runs.append([c])
        for run in runs:
            if len(run) < 2:
                continue
            words = [c.label.lower() for c in run]
            alternatives = len(set(words)) == len(words) and any(set(words) <= s for s in _EXCLUSIVE)
            if not alternatives and not all(c.round for c in run):
                continue
            area = pymupdf.Rect(run[0].rect)
            for c in run:
                area |= c.rect
                if c.label_rect:
                    area |= c.label_rect
            first = pymupdf.Rect(run[0].rect)
            if run[0].label_rect:
                first |= run[0].label_rect
            legend = labels.find_legend(area, first, phrases, taken)
            name, required = "", any(c.required for c in run)
            if legend is not None:
                taken.add(legend)
                name, starred = labels.clean_label(phrases[legend].text)
                required = required or starred
            name = name or " / ".join(c.label for c in run if c.label) or "Auswahl"
            base, n = name, 2
            while name in names:
                name = f"{base} ({n})"
                n += 1
            names.add(name)
            for c in run:
                c.type, c.group, c.required = "radio", name, required


def _text_type(c: _Candidate, geo: Geometry) -> None:
    """Dates and signatures are recognised by their label."""
    if c.type != "text" or c.kind == "cells":
        return
    label = c.label
    place = bool(_PLACE.search(label))
    if _SIGNATURE.search(label) and not place and not _DATE.search(label):
        c.type = "signature"
        if c.kind == "line":
            c.rect.y0 = c.rect.y1 - min(c.free - 1, SIGN_MAX)
    elif _DATE.search(label) and not place:
        c.type = "date"


def build(geo: Geometry, phrases: list[Phrase], page_no: int, width: float, height: float) -> list[Field]:
    """The fields of one page, with boxes normalized to the page size."""
    regions = [r for r in geo.regions if not _letter_hole(r, phrases)]
    blank = [r for r in regions if _blank(geo, r, phrases)]
    comb_runs, in_comb = _combs(blank)

    checks: list[_Candidate] = []
    boxes: list[Region] = []
    is_check: set[int] = set()
    for r in blank:
        if id(r) in in_comb:
            continue
        if CHECK_MIN <= r.width <= CHECK_MAX and CHECK_MIN <= r.height <= CHECK_MAX and 0.75 <= r.width / r.height <= 1.33:
            checks.append(_Candidate("check", r.rect, type="checkbox", round=r.fill < 0.9, region=r))
            is_check.add(id(r))
    for r in regions:
        if id(r) not in in_comb and id(r) not in is_check:
            boxes.append(r)

    taken: set[int] = set()
    candidates: list[_Candidate] = list(checks)
    for run in comb_runs:
        rect = pymupdf.Rect(run[0].x0, min(r.y0 for r in run), run[-1].x1, max(r.y1 for r in run))
        candidates.append(_Candidate("cells", rect, cells=[r.rect for r in run], valign="center"))
    candidates.extend(_box_candidates(geo, phrases, boxes, taken))
    candidates.extend(_line_candidates(geo, phrases, regions))

    # One assignment for the whole page: a phrase labels at most one field.
    open_ = [c for c in candidates if not c.labelled]
    free_phrases = [i for i in range(len(phrases)) if i not in taken]
    targets = [labels.Target(c.rect, "check" if c.kind == "check" else "text") for c in open_]
    matches = labels.match_labels(targets, [phrases[i] for i in free_phrases])
    for c, match in zip(open_, matches):
        if match is None:
            continue
        index = free_phrases[match.phrase]
        taken.add(index)
        c.label, c.required = labels.clean_label(phrases[index].text)
        c.label_rect = phrases[index].rect
        c.labelled = True

    lines = _merge_rules([c for c in candidates if c.kind == "line"])
    # A single line without any text near it is a separator.
    lines = [c for c in lines if c.labelled or c.kind == "rules"]
    candidates = [c for c in candidates if c.kind != "line"] + lines

    _radio_groups([c for c in candidates if c.kind == "check"], phrases, taken)

    fields: list[Field] = []
    candidates.sort(key=lambda c: (round(c.rect.y0 / 4), c.rect.x0))
    for c in candidates:
        if c.kind == "box" and not c.labelled:
            c.label = _column_header(c, regions, phrases)
        _text_type(c, geo)

        def norm(x0: float, y0: float, x1: float, y1: float) -> list[float]:
            box = [x0 / width, y0 / height, x1 / width, y1 / height]
            return [round(min(max(v, 0.0), 1.0), 5) for v in box]

        f = Field(
            id=f"d{page_no}_{len(fields) + 1}",
            page=page_no,
            type=c.type,
            label=c.label or ("Kästchen" if c.kind == "check" else "Feld"),
            bbox=norm(*c.rect),
            required=c.required,
            source="detected",
            group=c.group,
            valign=c.valign,
        )
        if c.rules:
            f.rules = [[round(x0 / width, 5), round(x1 / width, 5), round(y / height, 5)] for x0, x1, y in c.rules]
        if c.cells:
            f.cells = [norm(*cell) for cell in c.cells]
        fields.append(f)
    return fields
