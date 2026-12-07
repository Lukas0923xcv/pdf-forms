"""Find the text that labels a field.

Every field gets candidate phrases with a score that depends on where the
phrase sits (left on the same row, above, below, inside, right of a
checkbox). A phrase labels at most one field, so the candidates are resolved
together as an assignment problem: that is what keeps "Ja [ ] Nein [ ]" and
"[ ] Ja [ ] Nein" apart, and stacked "label above line" forms from
"caption below line" forms.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

from .layout import Phrase


@dataclass
class Target:
    rect: pymupdf.Rect
    kind: str  # "text" or "check"


@dataclass
class Match:
    phrase: int
    relation: str  # left, right, above, below, inside
    score: float


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return min(a1, b1) - max(a0, b0)


def _score(t: Target, p: Phrase) -> tuple[float, str] | None:
    r = t.rect
    th, ph = max(r.height, 1.0), max(p.height, 1.0)
    v_ov = _overlap(r.y0, r.y1, p.y0, p.y1)
    same_row = v_ov >= 0.4 * min(th, ph)
    h_ov = _overlap(r.x0, r.x1, p.x0, p.x1)
    best: tuple[float, str] | None = None

    def offer(score: float, relation: str) -> None:
        nonlocal best
        if score > 0.05 and (best is None or score > best[0]):
            best = (score, relation)

    if t.kind == "check":
        if same_row and p.x0 >= r.x1 - 2:
            gap = p.x0 - r.x1
            if gap <= 40:
                offer(1.05 - gap / 80, "right")
        if same_row and p.x1 <= r.x0 + 2:
            gap = r.x0 - p.x1
            if gap <= 40:
                offer(0.8 - gap / 80, "left")
        return best

    if same_row and p.x1 <= r.x0 + 3:
        gap = max(0.0, r.x0 - p.x1)
        if gap <= 220:
            offer(1.0 - gap / 300, "left")
    inside = r.x0 - 1 <= p.cx <= r.x1 + 1 and r.y0 - 1 <= p.cy <= r.y1 + 1
    if inside:
        offer(0.9, "inside")
    aligned = h_ov >= 0.3 * min(r.width, p.width) or abs(p.x0 - r.x0) <= 12
    if not inside and aligned and p.y1 <= r.y0 + 3:
        gap = max(0.0, r.y0 - p.y1)
        if gap <= 16:
            offer(0.7 - gap / 50 - min(abs(p.x0 - r.x0), 100) / 500, "above")
    if not inside and aligned and p.y0 >= r.y1 - 3:
        gap = max(0.0, p.y0 - r.y1)
        if gap <= 9:
            offer(0.6 - gap / 30 - min(abs(p.x0 - r.x0), 100) / 500, "below")
    return best


def _hungarian(cost: list[list[float]]) -> list[int]:
    """Minimum cost assignment for a matrix with at least as many columns as rows."""
    n, m = len(cost), len(cost[0])
    inf = float("inf")
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)
    way = [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = inf
            j1 = 0
            row = cost[i0 - 1]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    result = [-1] * n
    for j in range(1, m + 1):
        if p[j]:
            result[p[j] - 1] = j - 1
    return result


def match_labels(targets: list[Target], phrases: list[Phrase]) -> list[Match | None]:
    """Assign at most one phrase to every target, maximizing the total score."""
    edges: dict[tuple[int, int], tuple[float, str]] = {}
    for ti, t in enumerate(targets):
        for pi, p in enumerate(phrases):
            # Cheap rejection before scoring.
            if p.y1 < t.rect.y0 - 25 or p.y0 > t.rect.y1 + 20:
                continue
            if p.x1 < t.rect.x0 - 230 or p.x0 > t.rect.x1 + 60:
                continue
            s = _score(t, p)
            if s:
                edges[(ti, pi)] = s

    # Split into connected components so each assignment problem stays small.
    parent: dict[tuple[str, int], tuple[str, int]] = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for ti, pi in edges:
        a, b = find(("t", ti)), find(("p", pi))
        if a != b:
            parent[a] = b
    groups: dict[tuple[str, int], tuple[list[int], list[int]]] = {}
    for ti, pi in edges:
        root = find(("t", ti))
        rows, cols = groups.setdefault(root, ([], []))
        if ti not in rows:
            rows.append(ti)
        if pi not in cols:
            cols.append(pi)

    result: list[Match | None] = [None] * len(targets)
    big = 1e6
    for rows, cols in groups.values():
        # One dummy column per row means "no label".
        matrix = []
        for ti in rows:
            line = []
            for pi in cols:
                e = edges.get((ti, pi))
                # A match always beats no match: the bonus dominates the score.
                line.append(-(10.0 + e[0]) if e else big)
            line.extend([0.0] * len(rows))
            matrix.append(line)
        assignment = _hungarian(matrix)
        for row_index, col_index in enumerate(assignment):
            if 0 <= col_index < len(cols):
                ti, pi = rows[row_index], cols[col_index]
                e = edges.get((ti, pi))
                if e:
                    result[ti] = Match(pi, e[1], e[0])
    return result


def find_legend(group_rect: pymupdf.Rect, first: pymupdf.Rect, phrases: list[Phrase], used: set[int]) -> int | None:
    """The caption of a group of options: left of the first option on its row,
    otherwise directly above the group."""
    best: tuple[float, int] | None = None
    for i, p in enumerate(phrases):
        if i in used:
            continue
        v_ov = _overlap(first.y0, first.y1, p.y0, p.y1)
        if v_ov >= 0.4 * min(first.height, p.height) and p.x1 <= first.x0 + 2:
            gap = first.x0 - p.x1
            if gap <= 220:
                score = 1.0 - gap / 300
                if best is None or score > best[0]:
                    best = (score, i)
        elif p.y1 <= group_rect.y0 + 2 and group_rect.y0 - p.y1 <= 16:
            if _overlap(group_rect.x0 - 20, group_rect.x1, p.x0, p.x1) > 0:
                score = 0.6 - (group_rect.y0 - p.y1) / 50
                if best is None or score > best[0]:
                    best = (score, i)
    return best[1] if best else None


_TRAIL = re.compile(r"[\s:.…_]+$")
_REQUIRED = re.compile(r"\s*\*+\s*$")


def clean_label(text: str) -> tuple[str, bool]:
    """Strip decoration from a label. Returns the label and whether it carried
    an asterisk, the usual mark for a mandatory field."""
    text = " ".join(str(text).split())
    required = False
    text = _TRAIL.sub("", text)
    if _REQUIRED.search(text):
        required = True
        text = _REQUIRED.sub("", text)
        text = _TRAIL.sub("", text)
    return text[:120], required


_INDEX = re.compile(r"\[\d+\]")
_CAMEL = re.compile(r"(?<=[a-zäöü])(?=[A-ZÄÖÜ])")


def pretty_field_name(name: str) -> str:
    """Make a technical field name such as form1[0].Page1[0].vorName[0] readable."""
    last = _INDEX.sub("", name or "").split(".")[-1].strip()
    last = last.replace("_", " ").replace("-", " ")
    last = _CAMEL.sub(" ", last)
    last = " ".join(last.split())
    if not last:
        return "Feld"
    return last[0].upper() + last[1:]
