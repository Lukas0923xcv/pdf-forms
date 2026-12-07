"""The field model shared by detection, the web UI and the PDF writer.

Coordinates are normalized to the page as it is displayed (after /Rotate):
x and y run from 0 to 1 with the origin in the top left corner.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field

from . import errors

FIELD_TYPES = ("text", "multiline", "date", "checkbox", "radio", "select", "signature")
OVERLAY_TYPES = ("text", "multiline", "date", "checkbox", "radio", "signature")
SOURCES = ("acroform", "detected", "manual")
VALIGNS = ("bottom", "center", "top")

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
MAX_LABEL = 200


@dataclass
class Field:
    id: str
    page: int
    type: str
    label: str
    bbox: list[float]
    required: bool = False
    source: str = "detected"
    # Radio options that belong together share the same group. The group is
    # also the caption shown above the options.
    group: str | None = None
    enabled: bool = True

    # AcroForm widgets
    name: str | None = None
    xref: int | None = None
    on_state: str | None = None
    options: list[dict] | None = None
    editable: bool = False
    max_length: int | None = None
    date_format: str | None = None
    # further widgets of the same field, as [page, xref]
    mirrors: list[list[int]] = field(default_factory=list)

    # Text drawn onto the page (flat and scanned pages, manual boxes)
    valign: str = "bottom"
    # ruled lines of a multiline area, each as [x0, x1, y]
    rules: list[list[float]] | None = None
    # the boxes of a comb field, one character each
    cells: list[list[float]] | None = None

    def to_dict(self) -> dict:
        always = ("id", "page", "type", "label", "bbox", "required", "source", "enabled")
        # Compare by identity: page 0 equals False in Python and must stay.
        return {k: v for k, v in asdict(self).items()
                if k in always or not (v is None or v is False or v == [])}

    @property
    def is_acroform(self) -> bool:
        return self.source == "acroform"

    def group_key(self) -> tuple:
        """Radio options with the same key form one group."""
        if self.is_acroform:
            return ("acro", self.name)
        return ("page", self.page, self.group or "")


def _clean_bbox(value) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise errors.invalid_request("Ein Feld hat keine gültige Position.")
    try:
        x0, y0, x1, y1 = (float(v) for v in value)
    except (TypeError, ValueError):
        raise errors.invalid_request("Ein Feld hat keine gültige Position.") from None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        raise errors.invalid_request("Ein Feld hat keine gültige Position.")
    x0, x1 = sorted((min(max(x0, 0.0), 1.0), min(max(x1, 0.0), 1.0)))
    y0, y1 = sorted((min(max(y0, 0.0), 1.0), min(max(y1, 0.0), 1.0)))
    if x1 - x0 < 0.002 or y1 - y0 < 0.002:
        raise errors.invalid_request("Ein Feld ist zu klein.")
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def _clean_text(value, limit: int = MAX_LABEL) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def merge_client_fields(current: list[Field], incoming: list, page_count: int) -> list[Field]:
    """Apply the edits from «Felder prüfen» to the stored field list.

    AcroForm fields are matched by id. Their position, name and options come
    from the PDF and cannot be changed, only label, type (within text types),
    required and enabled. Everything else is taken from the client after
    validation.
    """
    if not isinstance(incoming, list) or len(incoming) > 2000:
        raise errors.invalid_request("Die Feldliste ist ungültig.")
    by_id = {f.id: f for f in current}
    result: list[Field] = []
    seen: set[str] = set()
    for raw in incoming:
        if not isinstance(raw, dict):
            raise errors.invalid_request("Die Feldliste ist ungültig.")
        fid = str(raw.get("id", ""))
        if not _ID_RE.match(fid) or fid in seen:
            raise errors.invalid_request("Die Feldliste enthält eine ungültige Kennung.")
        seen.add(fid)
        label = _clean_text(raw.get("label"))
        ftype = raw.get("type")
        required = bool(raw.get("required"))
        existing = by_id.get(fid)
        if existing is not None and existing.is_acroform:
            new = Field(**asdict(existing))
            new.label = label or existing.label
            new.required = required
            new.enabled = bool(raw.get("enabled", True))
            text_types = ("text", "multiline", "date")
            if existing.type in text_types and ftype in text_types:
                new.type = ftype
            if existing.type == "radio":
                new.group = _clean_text(raw.get("group")) or existing.group
            result.append(new)
            continue
        if ftype not in OVERLAY_TYPES:
            raise errors.invalid_request("Ein Feld hat einen unbekannten Typ.")
        try:
            page = int(raw.get("page"))
        except (TypeError, ValueError):
            raise errors.invalid_request("Ein Feld hat keine gültige Seite.") from None
        if not 0 <= page < page_count:
            raise errors.invalid_request("Ein Feld hat keine gültige Seite.")
        bbox = _clean_bbox(raw.get("bbox"))
        new = Field(
            id=fid,
            page=page,
            type=ftype,
            label=label or "Feld",
            bbox=bbox,
            required=required,
            source="detected" if existing is not None else "manual",
            group=_clean_text(raw.get("group")) or None,
        )
        if ftype == "radio" and not new.group:
            new.group = "Auswahl"
        if existing is not None:
            new.valign = existing.valign
            # Layout hints only stay valid while the box is where detection put it.
            if _same_bbox(existing.bbox, bbox):
                new.rules = existing.rules if ftype == "multiline" else None
                new.cells = existing.cells if ftype in ("text", "date") else None
        valign = raw.get("valign")
        if valign in VALIGNS:
            new.valign = valign
        result.append(new)
    # AcroForm fields the client left out stay in the document, switched off.
    for f in current:
        if f.is_acroform and f.id not in seen:
            off = Field(**asdict(f))
            off.enabled = False
            result.append(off)
    return result


def _same_bbox(a: list[float], b: list[float], tol: float = 0.0015) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))
