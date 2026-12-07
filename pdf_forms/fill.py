"""Check the submitted values and write them into a copy of the original PDF."""

from __future__ import annotations

import shutil
from pathlib import Path

import pymupdf

from . import acroform, errors, overlay, pdfdoc
from .model import Field

MAX_TEXT = 20000


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    return str(value or "").strip().lower() in ("true", "on", "1", "yes", "ja", "x")


def _text(value, multiline: bool) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise overlay.TextError("ist ungültig")
    text = overlay.clean_text(value, multiline)
    if len(text) > MAX_TEXT:
        raise overlay.TextError("ist zu lang")
    overlay.split_runs(text.replace("\n", " "))
    return text


def prepare(fields: list[Field], raw) -> dict:
    """Validate the submitted values against the field list and bring them
    into the form the writer expects: strings for text, date and select
    fields (dates already formatted), booleans for checkboxes and radio
    options. Raises a validation error that names every field at fault."""
    if not isinstance(raw, dict):
        raise errors.invalid_request("Die Formulardaten sind ungültig.")
    values: dict = {}
    problems: dict[str, str] = {}
    groups: dict[tuple, list[Field]] = {}
    for f in fields:
        if not f.enabled:
            continue
        given = raw.get(f.id)
        try:
            if f.type in ("text", "multiline"):
                text = _text(given, f.type == "multiline")
                if f.required and not text:
                    problems[f.id] = "Bitte ausfüllen."
                elif f.max_length and len(text) > f.max_length:
                    problems[f.id] = f"Höchstens {f.max_length} Zeichen."
                values[f.id] = text
            elif f.type == "date":
                text = str(given or "").strip()
                if text:
                    try:
                        text = overlay.format_date(text, f.date_format)
                    except overlay.TextError:
                        problems[f.id] = "Kein gültiges Datum."
                elif f.required:
                    problems[f.id] = "Bitte ausfüllen."
                values[f.id] = text
            elif f.type == "checkbox":
                values[f.id] = _truthy(given)
                if f.required and not values[f.id]:
                    problems[f.id] = "Bitte ankreuzen."
            elif f.type == "radio":
                values[f.id] = _truthy(given)
                groups.setdefault(f.group_key(), []).append(f)
            elif f.type == "select":
                text = _text(given, False)
                allowed = {o["value"] for o in f.options or []}
                if text and text not in allowed and not f.editable:
                    problems[f.id] = "Ungültige Auswahl."
                elif f.required and not text:
                    problems[f.id] = "Bitte auswählen."
                values[f.id] = text
        except overlay.TextError as exc:
            problems[f.id] = f"Der Text {exc.reason}."
    for members in groups.values():
        chosen = [f for f in members if values[f.id]]
        if len(chosen) > 1:
            problems[members[0].id] = "Bitte nur eine Option wählen."
        elif not chosen and any(f.required for f in members):
            problems[members[0].id] = "Bitte eine Option wählen."
    if problems:
        raise errors.validation(problems)
    return values


def _shape(doc: pymupdf.Document) -> list[tuple]:
    return [(round(p.rect.width, 2), round(p.rect.height, 2), p.rotation) for p in doc]


def _draw_page(doc: pymupdf.Document, page_no: int, fields: list[Field], values: dict,
               problems: dict[str, str]) -> None:
    """Write the values of fields that are not form widgets onto the page."""
    page = doc[page_no]
    writer = overlay.PageWriter(page)
    width, height = page.rect.width, page.rect.height
    for f in fields:
        value = values.get(f.id)
        if not value:
            continue
        rect = pdfdoc.denormalize(page, f.bbox)
        try:
            if f.type in ("checkbox", "radio"):
                writer.cross(rect)
            elif f.type == "multiline":
                rules = [(x0 * width, x1 * width, y * height) for x0, x1, y in f.rules] if f.rules else None
                writer.lines(overlay.layout_multiline(value, rect, rules=rules))
            elif f.type in ("text", "date"):
                if f.cells:
                    cells = [pdfdoc.denormalize(page, c) for c in f.cells]
                    writer.lines(overlay.layout_cells(value, cells))
                else:
                    writer.lines(overlay.layout_single(value, rect, valign=f.valign))
        except overlay.TextError as exc:
            problems[f.id] = f"Der Text {exc.reason}."
    writer.commit()


def _write(doc: pymupdf.Document, fields: list[Field], values: dict, flatten: bool) -> None:
    active = [f for f in fields if f.enabled]
    acro = [f for f in active if f.is_acroform]
    drawn = [f for f in active if not f.is_acroform and values.get(f.id)]
    if acro and not pdfdoc.may_fill_forms(doc):
        raise errors.restricted_pdf()
    if (drawn or flatten) and not pdfdoc.may_modify(doc):
        raise errors.restricted_pdf()
    before = _shape(doc)
    acroform.fill(doc, acro, values)
    problems: dict[str, str] = {}
    by_page: dict[int, list[Field]] = {}
    for f in drawn:
        if 0 <= f.page < doc.page_count:
            by_page.setdefault(f.page, []).append(f)
    for page_no in sorted(by_page):
        _draw_page(doc, page_no, by_page[page_no], values, problems)
    if problems:
        raise errors.validation(problems)
    if flatten:
        acroform.flatten(doc)
    if _shape(doc) != before:
        raise RuntimeError("page geometry changed while filling")


def fill_pdf(src: str | Path, dst: str | Path, fields: list[Field], values: dict, *, flatten: bool = False) -> None:
    """Copy `src` to `dst` and write the prepared values into the copy.

    Form widgets are filled as fields and stay editable unless `flatten` is
    set. Everything else is drawn into its box as text or as a cross.
    """
    src, dst = Path(src), Path(dst)
    shutil.copyfile(src, dst)
    try:
        with pdfdoc.PDF_LOCK:
            doc = pdfdoc.open_checked(dst)
            try:
                _write(doc, fields, values, flatten)
                pdfdoc.save(doc, dst)
            finally:
                if not doc.is_closed:
                    doc.close()
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
