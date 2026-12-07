"""Find lines to write on and enclosed boxes in the image of a page.

Flat pages are rendered for this, scanned pages are images already. Working
on the picture means that it does not matter how a form was drawn: stroked
lines, thin filled rectangles, dashes, typed underscores and dot leaders all
look the same here. The result is in points, in display coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import pymupdf

DPI = 200
SCALE = DPI / 72
MAX_PIXELS = 5000        # longest side of the page image

MIN_LINE = 14.0          # shortest line that counts, in points
MAX_STROKE = 3.5         # thickest stroke that is still a line
DOT_GAP = 6.0            # largest gap between the dots of a dotted line
MIN_REGION = 3.6         # smallest side of an enclosed region


@dataclass
class HLine:
    x0: float
    x1: float
    top: float           # upper edge of the stroke
    bottom: float
    dotted: bool = False

    @property
    def width(self) -> float:
        return self.x1 - self.x0


@dataclass
class Region:
    """An area that is closed in by ink on all sides: a table cell, a drawn
    box, a checkbox. The rectangle is the free inner area."""

    x0: float
    y0: float
    x1: float
    y1: float
    fill: float          # share of the bounding box that is free; about 0.79 for a circle

    @property
    def rect(self) -> pymupdf.Rect:
        return pymupdf.Rect(self.x0, self.y0, self.x1, self.y1)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


class Geometry:
    def __init__(self, ink: np.ndarray, scale: float, hlines: list[HLine], regions: list[Region]):
        self.scale = scale
        self.width = ink.shape[1] / scale
        self.height = ink.shape[0] / scale
        self.hlines = hlines
        self.regions = regions
        self._ink = ink
        self._sum = cv2.integral(ink)

    def _px(self, x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        h, w = self._ink.shape
        a = min(max(int(round(x0 * self.scale)), 0), w)
        b = min(max(int(round(y0 * self.scale)), 0), h)
        c = min(max(int(round(x1 * self.scale)), a), w)
        d = min(max(int(round(y1 * self.scale)), b), h)
        return a, b, c, d

    def ink(self, x0: float, y0: float, x1: float, y1: float) -> float:
        """Share of the rectangle that is covered by ink."""
        a, b, c, d = self._px(x0, y0, x1, y1)
        area = (c - a) * (d - b)
        if area <= 0:
            return 0.0
        s = self._sum
        return float(s[d, c] - s[b, c] - s[d, a] + s[b, a]) / area

    def free_above(self, x0: float, x1: float, y: float, limit: float = 45.0) -> float:
        """Height of the empty band directly above y between x0 and x1."""
        a, top, c, bottom = self._px(x0, y - limit, x1, y)
        bottom -= 1                       # the row next to the line is anti-aliasing
        if c - a < 2 or bottom <= top:
            return 0.0
        s = self._sum
        rows = (s[top + 1:bottom + 1, c] - s[top + 1:bottom + 1, a]) - (s[top:bottom, c] - s[top:bottom, a])
        blocked = np.nonzero(rows > max(1, 0.004 * (c - a)))[0]
        free_rows = bottom - top if not len(blocked) else bottom - top - 1 - int(blocked[-1])
        return free_rows / self.scale


def _rect_kernel(width: int, height: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_RECT, (max(width, 1), max(height, 1)))


def binarize_clean(gray: np.ndarray) -> np.ndarray:
    """Ink mask of a rendered page: everything that differs clearly from the
    paper colour."""
    paper = int(np.bincount(gray.ravel(), minlength=256).argmax())
    return (np.abs(gray.astype(np.int16) - paper) > 30).astype(np.uint8)


def binarize_scan(gray: np.ndarray) -> np.ndarray:
    """Ink mask of a scan. The threshold follows the local brightness, so
    shadows and uneven lighting do not turn into ink."""
    smooth = cv2.GaussianBlur(gray, (3, 3), 0)
    mask = cv2.adaptiveThreshold(smooth, 1, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 14)
    # remove specks
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = stats[:, cv2.CC_STAT_AREA] >= 6
    keep[0] = False
    return keep[labels].astype(np.uint8)


def _hlines(ink: np.ndarray, scale: float) -> list[HLine]:
    long = round(MIN_LINE * scale)
    thick = MAX_STROKE * scale
    lines: list[HLine] = []

    solid = cv2.morphologyEx(ink, cv2.MORPH_OPEN, _rect_kernel(long, 1))
    count, _, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    for x, y, w, h, _area in stats[1:count]:
        if h <= thick:
            lines.append(HLine(x / scale, (x + w) / scale, y / scale, (y + h) / scale))

    # Dots and dashes: small marks that line up into something long.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    small = (stats[:, cv2.CC_STAT_HEIGHT] <= 3.0 * scale) & (stats[:, cv2.CC_STAT_WIDTH] < long)
    small[0] = False
    marks = small[labels].astype(np.uint8)
    joined = cv2.morphologyEx(marks, cv2.MORPH_CLOSE, _rect_kernel(round(DOT_GAP * scale), 1))
    joined = cv2.morphologyEx(joined, cv2.MORPH_OPEN, _rect_kernel(long, 1))
    count, _, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    for x, y, w, h, _area in stats[1:count]:
        if h <= 3.0 * scale:
            lines.append(HLine(x / scale, (x + w) / scale, y / scale, (y + h) / scale, dotted=True))
    return _join(lines)


def _join(lines: list[HLine], gap: float = DOT_GAP) -> list[HLine]:
    """Join pieces of one line: long dashes, and strokes that the renderer
    broke where another line crosses."""
    lines = sorted(lines, key=lambda l: (round(l.top), l.x0))
    joined: list[HLine] = []
    for line in lines:
        last = joined[-1] if joined else None
        if last and abs(last.top - line.top) <= 1.0 and line.x0 - last.x1 <= gap:
            last.x1 = max(last.x1, line.x1)
            last.top = min(last.top, line.top)
            last.bottom = max(last.bottom, line.bottom)
            last.dotted = last.dotted or line.dotted
        else:
            joined.append(line)
    return joined


def _regions(ink: np.ndarray, scale: float) -> list[Region]:
    free = (ink == 0).astype(np.uint8)
    height, width = free.shape
    count, _, stats, _ = cv2.connectedComponentsWithStats(free, connectivity=4)
    least = MIN_REGION * scale
    regions: list[Region] = []
    for x, y, w, h, area in stats[1:count]:
        if w < least or h < least:
            continue
        if x == 0 or y == 0 or x + w >= width or y + h >= height:
            continue                      # open to the page margin
        fill = area / float(w * h)
        if fill < 0.6:
            continue
        regions.append(Region(x / scale, y / scale, (x + w) / scale, (y + h) / scale, fill))
    return regions


def detect(gray: np.ndarray, scale: float = SCALE, *, clean: bool = True) -> Geometry:
    """Lines and enclosed regions of a page image (8-bit grey)."""
    ink = binarize_clean(gray) if clean else binarize_scan(gray)
    return Geometry(ink, scale, _hlines(ink, scale), _regions(ink, scale))


def render_gray(page: pymupdf.Page) -> tuple[np.ndarray, float]:
    """The page contents as a grey image without annotations, and the scale
    of the image in pixels per point. Very large pages get a lower
    resolution so that the image stays manageable."""
    longest = max(page.rect.width, page.rect.height, 1.0)
    scale = min(SCALE, MAX_PIXELS / longest)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False,
                          annots=False)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, :pix.width].copy()
    return gray, scale
