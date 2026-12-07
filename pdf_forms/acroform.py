"""Read and fill real PDF form fields (AcroForm widgets).

Values are set through MuPDF's own field functions, the same ones a viewer
uses when somebody types into a field. That changes the value, the
appearance stream and the on/off state of buttons and leaves everything
else in the widget alone, so the fields stay editable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf
from pymupdf import mupdf

from . import labels, overlay, pdfdoc
from .layout import Phrase
from .model import Field

_AFDATE = re.compile(r"AFDate_Format(?:Ex)?\(\s*(?:\"([^\"]+)\"|'([^']+)'|(\d+))")
# Acrobat's numbered date formats. Entries with a time of day are left out:
# such a field is treated as plain text.
_AFDATE_INDEX = {
    0: "m/d", 1: "m/d/yy", 2: "mm/dd/yy", 3: "mm/yy", 4: "d-mmm", 5: "d-mmm-yy", 6: "dd-mmm-yy",
    7: "yy-mm-dd", 8: "mmm-yy", 9: "mmmm-yy", 10: "mmm d, yyyy", 11: "mmmm d, yyyy",
}

_CH_EDIT = 1 << 18
_HIDDEN_DISPLAY = (1, 3)


def _date_format(script: str | None) -> str | None:
    if not script:
        return None
    m = _AFDATE.search(script)
    if not m:
        return None
    pattern = m.group(1) or m.group(2)
    if pattern is None:
        pattern = _AFDATE_INDEX.get(int(m.group(3)))
    if not pattern or any(ch in pattern for ch in "hHMst"):
        return None
    if "d" not in pattern or "y" not in pattern:
        return None
    return pattern


def _options(choice_values) -> list[dict]:
    result = []
    for item in choice_values or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            result.append({"value": str(item[0]), "label": str(item[1])})
        else:
            result.append({"value": str(item), "label": str(item)})
    return result


def has_fillable_widgets(page: pymupdf.Page) -> bool:
    return any(_is_fillable(w) for w in page.widgets())


def _text_value(w) -> str:
    value = w.field_value
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if value is None or isinstance(value, bool):
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _is_on(doc: pymupdf.Document, w) -> bool:
    kind, value = doc.xref_get_key(w.xref, "AS")
    if kind == "name":
        return value != "/Off"
    state = w.on_state()
    return bool(state) and w.field_value == state


def _is_fillable(w) -> bool:
    if w.field_type == pymupdf.PDF_WIDGET_TYPE_BUTTON:
        return False
    if w.field_flags & pymupdf.PDF_FIELD_IS_READ_ONLY:
        return False
    if w.field_display in _HIDDEN_DISPLAY:
        return False
    if w.rect.is_empty or w.rect.is_infinite:
        return False
    if w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE and w.field_value:
        return False
    return True


def read_page(page: pymupdf.Page, phrases: list[Phrase], initial: dict | None = None,
              hints: dict | None = None) -> list[Field]:
    """The fillable widgets of one page as fields, labelled from the tooltip,
    the text next to the widget, or the field name. The values the PDF
    already holds are stored in `initial` by field id. `hints` receives, for
    every checkbox, its tooltip and the text next to it: whether checkboxes
    are the options of one choice is only known once all pages are read."""
    doc = page.parent
    if initial is None:
        initial = {}
    widgets = [w for w in page.widgets() if _is_fillable(w)]
    if not widgets:
        return []
    targets = []
    for w in widgets:
        kind = "check" if w.field_type in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON) else "text"
        targets.append(labels.Target(pdfdoc.to_display(page, w.rect), kind))
    matches = labels.match_labels(targets, phrases)
    used = {m.phrase for m in matches if m}

    fields: list[Field] = []
    for w, target, match in zip(widgets, targets, matches):
        name = w.field_name or f"field_{w.xref}"
        tooltip = labels.clean_label(w.field_label or "")[0]
        nearby = labels.clean_label(phrases[match.phrase].text)[0] if match else ""
        f = Field(
            id=f"a{w.xref}",
            page=page.number,
            type="text",
            label=tooltip or nearby or labels.pretty_field_name(name),
            bbox=pdfdoc.normalize(page, target.rect),
            required=bool(w.field_flags & pymupdf.PDF_FIELD_IS_REQUIRED),
            source="acroform",
            name=name,
            xref=w.xref,
        )
        ft = w.field_type
        if ft == pymupdf.PDF_WIDGET_TYPE_TEXT:
            if w.field_flags & pymupdf.PDF_TX_FIELD_IS_MULTILINE:
                f.type = "multiline"
            if w.text_maxlen:
                f.max_length = int(w.text_maxlen)
            current = _text_value(w)
            pattern = _date_format(w.script_format)
            if pattern:
                iso = overlay.parse_date(current, pattern) if current else ""
                # A value the date input cannot show stays editable as text.
                if iso is not None:
                    f.type = "date"
                    f.date_format = pattern
                    current = iso
            if current:
                initial[f.id] = current
        elif ft in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
            f.type = "radio" if ft == pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON else "checkbox"
            state = w.on_state()
            f.on_state = str(state) if state else "Yes"
            if f.type == "radio":
                # The tooltip of a radio group describes the group, not the option.
                f.label = nearby or f.on_state
                f.group = tooltip
            elif hints is not None:
                hints[f.id] = (tooltip, nearby)
            if _is_on(doc, w):
                initial[f.id] = True
        elif ft in (pymupdf.PDF_WIDGET_TYPE_COMBOBOX, pymupdf.PDF_WIDGET_TYPE_LISTBOX):
            f.type = "select"
            f.options = _options(w.choice_values)
            f.editable = bool(ft == pymupdf.PDF_WIDGET_TYPE_COMBOBOX and w.field_flags & _CH_EDIT)
            current = _text_value(w)
            if current:
                initial[f.id] = current
        elif ft == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
            f.type = "signature"
        fields.append(f)

    # Captions of radio groups on this page.
    groups: dict[str, list[tuple[Field, pymupdf.Rect]]] = {}
    for f, target in zip(fields, targets):
        if f.type == "radio":
            groups.setdefault(f.name, []).append((f, target.rect))
    for name, members in groups.items():
        legend = next((f.group for f, _ in members if f.group), "")
        if not legend:
            union = pymupdf.Rect(members[0][1])
            for _, r in members[1:]:
                union |= r
            first = min((r for _, r in members), key=lambda r: (round(r.y0 / 6), r.x0))
            idx = labels.find_legend(union, first, phrases, used)
            if idx is not None:
                used.add(idx)
                legend = labels.clean_label(phrases[idx].text)[0]
        legend = legend or labels.pretty_field_name(name)
        for f, _ in members:
            f.group = legend
    return fields


def merge_document_fields(fields: list[Field], hints: dict | None = None) -> list[Field]:
    """Combine widgets that belong to the same field.

    A text field can have several widgets (the same name printed on two
    pages). It is shown once and written everywhere. Checkboxes that share a
    name but have different on-states are the options of one choice, like
    radio buttons: one option per on-state, and widgets with the same
    on-state are copies of that option. `hints` is what read_page() collected.
    """
    by_name: dict[str, list[Field]] = {}
    for f in fields:
        by_name.setdefault(f.name, []).append(f)
    # Decided before any field changes its type below.
    choices = {name for name, group in by_name.items()
               if all(g.type == "checkbox" for g in group) and len({g.on_state for g in group}) > 1}
    result: list[Field] = []
    shown: dict[tuple, Field] = {}
    for f in fields:
        if f.type in ("radio", "signature"):
            result.append(f)
            continue
        key = (f.name, f.on_state) if f.name in choices else (f.name, None)
        first = shown.get(key)
        if first is not None:
            first.mirrors.append([f.page, f.xref])
            first.required = first.required or f.required
            continue
        shown[key] = f
        if f.name in choices:
            tooltip, nearby = (hints or {}).get(f.id, ("", f.label))
            f.type = "radio"
            # As with radio buttons, the tooltip describes the whole choice.
            f.label = nearby or f.on_state
            f.group = tooltip or labels.pretty_field_name(f.name)
        result.append(f)
    return result


# --------------------------------------------------------------------------
# Filling
#
# While a page is loaded, its widgets are changed through the live MuPDF
# objects only. Document.xref_set_key() replaces the stored object and would
# leave the loaded widget pointing at the old one.
# --------------------------------------------------------------------------

_NAME = pymupdf.PDF_NAME


@dataclass
class _Job:
    """An appearance stream this module writes itself."""

    xref: int                   # the widget
    owner: int                  # the object that holds the value
    prefix: bytes               # border and clip path, taken from MuPDF's stream
    width: float
    height: float
    matrix: str
    size: float
    color: str
    text: str = ""
    multiline: bool = False
    align: int = 0
    rows: list[str] | None = None   # list box: every option
    selected: int = -1


def _winansi(text: str) -> bool:
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def _owner(w):
    """The object that holds the value: the widget itself, or the field the
    widget is one of several kids of."""
    obj = mupdf.pdf_annot_obj(w._annot.this)
    for _ in range(16):
        if mupdf.pdf_dict_get(obj, _NAME("T")).m_internal:
            break
        parent = mupdf.pdf_dict_get(obj, _NAME("Parent"))
        if not parent.m_internal:
            break
        obj = parent
    return obj


def _regenerate(w) -> None:
    this = w._annot.this
    mupdf.pdf_dirty_annot(this)
    mupdf.pdf_update_annot(this)


def _color_operator(color) -> str:
    if color and all(isinstance(c, (int, float)) and 0 <= c <= 1 for c in color):
        if len(color) == 1:
            return "{:g} g".format(*color)
        if len(color) == 3:
            return "{:g} {:g} {:g} rg".format(*color)
        if len(color) == 4:
            return "{:g} {:g} {:g} {:g} k".format(*color)
    return "0 g"


def _job(doc: pymupdf.Document, w, **content) -> _Job:
    """Start a job from the appearance MuPDF has just written for the widget:
    everything up to the text is kept, so border and clipping stay as they are."""
    prefix = b"/Tx BMC\nq\n"
    matrix = ""
    width, height = w.rect.width, w.rect.height
    kind, value = doc.xref_get_key(w.xref, "AP/N")
    if kind == "xref":
        ap = int(value.split()[0])
        stream = doc.xref_stream(ap) or b""
        cut = stream.find(b"\nBT\n")
        if stream.startswith(b"/Tx BMC") and cut > 0:
            prefix = stream[:cut + 1]
        kind, value = doc.xref_get_key(ap, "BBox")
        if kind == "array":
            nums = [float(v) for v in value.strip("[]").split()]
            if len(nums) == 4:
                width, height = nums[2] - nums[0], nums[3] - nums[1]
        kind, value = doc.xref_get_key(ap, "Matrix")
        if kind == "array":
            matrix = "/Matrix" + value
    return _Job(xref=w.xref, owner=mupdf.pdf_to_num(_owner(w)), prefix=prefix, width=width, height=height,
                matrix=matrix, size=float(w.text_fontsize or 0), color=_color_operator(w.text_color), **content)


def _set_text(doc: pymupdf.Document, w, stored: str, shown: str, multiline: bool, jobs: list[_Job]) -> None:
    """Set the value `stored` and an appearance that shows `shown`. The two
    differ for dropdowns, which store an export value and show a label."""
    this = w._annot.this
    if shown and not _winansi(shown):
        # MuPDF lays out text outside WinAnsi with a fallback that ends up
        # clipped at the bottom of the field. Take border and clip path from
        # the appearance of the empty field and write the text ourselves.
        mupdf.pdf_set_text_field_value(this, "")
        _regenerate(w)
        kind, value = doc.xref_get_key(w.xref, "Q")
        align = int(value) if kind == "int" and value in ("0", "1", "2") else 0
        jobs.append(_job(doc, w, text=shown, multiline=multiline, align=align))
        mupdf.pdf_set_text_field_value(this, stored)
        _regenerate(w)
    elif shown != stored:
        mupdf.pdf_set_text_field_value(this, shown)
        _regenerate(w)
        mupdf.pdf_dict_put_text_string(_owner(w), _NAME("V"), stored)
    else:
        mupdf.pdf_set_text_field_value(this, stored)
        _regenerate(w)


def _set_choice(doc: pymupdf.Document, w, f: Field, stored: str, jobs: list[_Job]) -> None:
    options = f.options or []
    values = [o["value"] for o in options]
    selected = values.index(stored) if stored in values else -1
    shown = options[selected]["label"] if selected >= 0 else stored
    owner = _owner(w)
    if w.field_type == pymupdf.PDF_WIDGET_TYPE_LISTBOX:
        mupdf.pdf_set_choice_field_value(w._annot.this, stored)
        _regenerate(w)
        # MuPDF draws the list without marking the selection.
        jobs.append(_job(doc, w, rows=[o["label"] for o in options], selected=selected))
    else:
        _set_text(doc, w, stored, shown, False, jobs)
    # /I lists selected indexes and must not contradict the new value.
    if mupdf.pdf_dict_get(owner, _NAME("I")).m_internal:
        mupdf.pdf_dict_del(owner, _NAME("I"))


def _set_checked(doc: pymupdf.Document, w, wanted: bool) -> None:
    if _is_on(doc, w) == wanted:
        return
    this = w._annot.this
    if wanted or w.field_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
        mupdf.pdf_toggle_widget(this)
        mupdf.pdf_update_annot(this)
    if _is_on(doc, w) != wanted:
        # Radio buttons refuse to be toggled off. Switch the group off by hand.
        off = _NAME("Off")
        mupdf.pdf_dict_put(mupdf.pdf_annot_obj(this), _NAME("AS"), off)
        mupdf.pdf_dict_put(_owner(w), _NAME("V"), off)


def _glyphs(key: str, run: str) -> str:
    f = overlay.font(key)
    return "".join(f"{f.has_glyph(ord(ch)):04x}" for ch in run)


def _write_appearances(doc: pymupdf.Document, jobs: list[_Job]) -> None:
    keys: set[str] = set()
    for job in jobs:
        for text in (job.rows if job.rows is not None else [job.text]):
            keys.update(key for key, _ in overlay.split_runs(text.replace("\n", " ")))
    keys.add("helv")
    names = {"helv": overlay.EMBEDDED_HELV, "cjk": overlay.EMBEDDED_CJK}
    # Fonts can only be added through a page. A scratch page takes them and
    # is removed again; the font objects stay and are referenced below.
    scratch = doc.new_page(-1, width=10, height=10)
    font_xrefs = {key: scratch.insert_font(fontname=names[key], fontbuffer=overlay.font(key).buffer) for key in keys}
    scratch = None
    doc.delete_page(doc.page_count - 1)
    resources = "<</Font<<" + "".join(f"/{names[k]} {x} 0 R" for k, x in font_xrefs.items()) + ">>>>"

    def show(line: overlay.Line, height: float) -> bytes:
        out = []
        x = line.x
        for key, run in overlay.split_runs(line.text):
            out.append(f"/{names[key]} {line.size:.2f} Tf\n1 0 0 1 {x:.2f} {height - line.baseline:.2f} Tm\n"
                       f"<{_glyphs(key, run)}> Tj\n")
            x += overlay.font(key).text_length(run, fontsize=line.size)
        return "".join(out).encode()

    for job in jobs:
        rect = pymupdf.Rect(0, 0, job.width, job.height)
        parts = [job.prefix]
        if job.rows is not None:
            size = min(job.size or 10.0, max(4.0, job.height - 4))
            step = overlay.LINE_HEIGHT * size
            visible = max(1, int((job.height - 2) // step))
            top = 0 if job.selected < visible else job.selected - visible + 1
            lines = []
            for i, text in enumerate(job.rows[top:top + visible]):
                y0 = 1 + i * step
                if top + i == job.selected:
                    parts.append(f"0.6 0.75 0.85 rg\n1 {job.height - y0 - step:.2f} {job.width - 2:.2f} {step:.2f} re\nf\n".encode())
                if text:
                    lines.append(overlay.Line(text, overlay.PAD_X, y0 + overlay.CAP_ASCENT * size, size))
            if top:
                doc.xref_set_key(job.owner, "TI", str(top))
        else:
            try:
                if job.multiline:
                    lines = overlay.layout_multiline(job.text, rect, max_size=job.size or 10, min_size=3)
                else:
                    auto = min(12.0, max(4.0, (job.height - 2) / 1.2))
                    lines = overlay.layout_single(job.text, rect, valign="center", max_size=job.size or auto,
                                                  min_size=1, align=job.align)
            except overlay.TextError:
                # More text than the field holds: show the beginning, as a viewer would.
                first = job.text.split("\n")[0]
                lines = [overlay.Line(first, overlay.PAD_X, job.height / 2 + 1, 4.0)]
        parts += [b"BT\n", job.color.encode(), b"\n"]
        parts += [show(line, job.height) for line in lines]
        parts.append(b"ET\nQ\nEMC\n")
        new = doc.get_new_xref()
        doc.update_object(new, f"<</Type/XObject/Subtype/Form/BBox[0 0 {job.width:g} {job.height:g}]"
                               f"{job.matrix}/Resources{resources}>>")
        doc.update_stream(new, b"".join(parts))
        doc.xref_set_key(job.xref, "AP/N", f"{new} 0 R")


def _fill_page(doc: pymupdf.Document, page_no: int, wanted: dict[int, Field], values: dict,
               changed: dict[int, bool], jobs: list[_Job]) -> None:
    page = doc[page_no]
    for w in page.widgets():
        f = wanted.get(w.xref)
        if f is None:
            continue
        value = values.get(f.id)
        if f.type in ("checkbox", "radio"):
            _set_checked(doc, w, bool(value))
            continue
        stored = str(value or "")
        # Widgets of one field share the value. Whether it changes is decided
        # at the first of them; a field that keeps its value is not touched,
        # so its original appearance stays.
        key = mupdf.pdf_to_num(_owner(w))
        if key not in changed:
            changed[key] = _text_value(w) != stored
        if not changed[key]:
            continue
        if f.type == "select":
            _set_choice(doc, w, f, stored, jobs)
        else:
            _set_text(doc, w, stored, stored, f.type == "multiline", jobs)


def fill(doc: pymupdf.Document, fields: list[Field], values: dict) -> None:
    """Write the values of all enabled AcroForm fields into the document.

    `values` maps field ids to the prepared value: a string for text, date
    and select fields, a boolean for checkboxes and radio options. The
    caller must not hold any Page of the document.
    """
    plan: dict[int, dict[int, Field]] = {}
    for f in fields:
        if not f.is_acroform or not f.enabled or f.type == "signature":
            continue
        plan.setdefault(f.page, {})[f.xref] = f
        for page_no, xref in f.mirrors:
            plan.setdefault(page_no, {})[xref] = f
    jobs: list[_Job] = []
    changed: dict[int, bool] = {}
    for page_no in sorted(plan):
        _fill_page(doc, page_no, plan[page_no], values, changed, jobs)
    if jobs:
        _write_appearances(doc, jobs)
    xref, prefix = pdfdoc.acroform_location(doc)
    if xref and doc.xref_get_key(xref, prefix + "XFA")[0] not in ("null", ""):
        # With an XFA stream present Acrobat shows the XFA data, not the
        # AcroForm values that were just written.
        doc.xref_set_key(xref, prefix + "XFA", "null")


def flatten(doc: pymupdf.Document) -> None:
    """Turn the form fields into ordinary page content. Vector appearances stay vector."""
    doc.bake(annots=False, widgets=True)
