// Step «Felder prüfen»: every page with a frame around each field. Frames
// can be moved, resized, deleted and drawn, and their label and type changed.

import { api } from "./api.js";
import { append, clear, h } from "./dom.js";

const TYPES = [
  ["text", "Text, eine Zeile"],
  ["multiline", "Text, mehrere Zeilen"],
  ["date", "Datum"],
  ["checkbox", "Kästchen zum Ankreuzen"],
  ["radio", "Auswahl, eine von mehreren"],
  ["signature", "Unterschrift (bleibt leer)"],
];
const TEXT_TYPES = ["text", "multiline", "date"];
const MIN_PIXELS = 6;      // a smaller drag counts as a click

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

function newId() {
  const bytes = crypto.getRandomValues(new Uint8Array(6));
  return `m${[...bytes].map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

// A box drawn by hand gets the type its shape suggests.
function guessType(bbox, page) {
  const width = (bbox[2] - bbox[0]) * page.width;
  const height = (bbox[3] - bbox[1]) * page.height;
  if (width <= 20 && height <= 20 && width / height > 0.6 && width / height < 1.6) return "checkbox";
  return height >= 34 ? "multiline" : "text";
}

// Shows the editor in `root`. `onSave(fields, showError)` stores the edited
// field list and moves on.
export function renderEditor(root, doc, { onSave }) {
  const fields = doc.fields.map((f) => ({ ...f, bbox: [...f.bbox] }));
  const frames = new Map();           // field id -> element
  const views = [];                   // page number -> element
  let selected = null;
  let drag = null;

  const locked = (field) => field.source === "acroform";
  const byId = (id) => fields.find((f) => f.id === id);

  // ----------------------------------------------------------------- panel

  const panel = h("div", { class: "panel-body" });
  const count = h("p", { class: "hint" });
  const error = h("p", { class: "error", role: "alert" });
  const save = h("button", { type: "button", class: "primary" }, "Weiter zum Ausfüllen");

  function showCount() {
    const active = fields.filter((f) => f.enabled !== false).length;
    count.textContent = active === 1 ? "1 Feld" : `${active} Felder`;
  }

  function showHelp() {
    append(clear(panel), [
      h("h2", null, "So geht es"),
      h("ul", { class: "help" },
        h("li", null, "Rahmen anklicken: Bezeichnung und Typ ändern."),
        h("li", null, "Rahmen ziehen: verschieben. An der Ecke unten rechts ziehen: Grösse ändern."),
        h("li", null, "Auf einer freien Stelle der Seite einen Rahmen aufziehen: neues Feld."),
        h("li", null, "Taste Entf: gewähltes Feld löschen.")),
      !fields.length && h("p", { class: "notice" },
        "Auf diesem PDF wurden keine Felder erkannt. Ziehen Sie dort Rahmen auf, wo etwas eingetragen werden soll."),
    ]);
  }

  function showProperties(field) {
    const label = h("input", { type: "text", id: "ed-label", maxlength: 200, autocomplete: "off" });
    label.value = field.label;
    label.addEventListener("input", () => {
      field.label = label.value;
      paint(field);
    });

    const choices = locked(field) && !TEXT_TYPES.includes(field.type)
      ? [[field.type, field.type === "select" ? "Auswahlliste" : (TYPES.find((t) => t[0] === field.type) || [0, field.type])[1]]]
      : TYPES.filter((t) => !locked(field) || TEXT_TYPES.includes(t[0]));
    const type = h("select", { id: "ed-type" }, choices.map(([value, text]) => h("option", { value }, text)));
    type.value = field.type;
    type.disabled = choices.length === 1;

    const group = h("input", { type: "text", id: "ed-group", maxlength: 200, autocomplete: "off" });
    group.value = field.group || "";
    group.addEventListener("input", () => { field.group = group.value; });
    const groupRow = h("div", { class: "row" },
      h("label", { for: "ed-group" }, "Gruppe"), group,
      h("span", { class: "hint" }, "Optionen mit derselben Gruppe gehören zusammen. Nur eine davon lässt sich wählen."));
    groupRow.hidden = field.type !== "radio" || locked(field);

    type.addEventListener("change", () => {
      field.type = type.value;
      if (field.type === "radio" && !field.group) {
        // Take the group of the nearest option on the page, so a new option joins it.
        const others = fields.filter((f) => f !== field && f.type === "radio" && f.page === field.page && f.group);
        others.sort((a, b) => Math.abs(a.bbox[1] - field.bbox[1]) - Math.abs(b.bbox[1] - field.bbox[1]));
        field.group = others.length ? others[0].group : "Auswahl";
        group.value = field.group;
      }
      groupRow.hidden = field.type !== "radio" || locked(field);
      paint(field);
    });

    const remove = locked(field)
      ? h("button", {
        type: "button", class: "secondary",
        onclick: () => {
          field.enabled = field.enabled === false;
          paint(field);
          showCount();
          showProperties(field);
        },
      }, field.enabled === false ? "Feld wieder ausfüllen" : "Feld nicht ausfüllen")
      : h("button", { type: "button", class: "secondary", onclick: () => removeField(field) }, "Feld löschen");

    append(clear(panel), [
      h("h2", null, `Feld auf Seite ${field.page + 1}`),
      h("div", { class: "row" }, h("label", { for: "ed-label" }, "Bezeichnung"), label),
      h("div", { class: "row" }, h("label", { for: "ed-type" }, "Typ"), type),
      groupRow,
      locked(field) && h("p", { class: "hint" },
        "Dieses Feld ist ein Formularfeld des PDFs. Lage und Grösse stehen fest."),
      h("div", { class: "buttons" }, remove),
    ]);
    return label;
  }

  // ---------------------------------------------------------------- frames

  function paint(field) {
    const frame = frames.get(field.id);
    if (!frame) return;
    const [x0, y0, x1, y1] = field.bbox;
    frame.style.left = `${x0 * 100}%`;
    frame.style.top = `${y0 * 100}%`;
    frame.style.width = `${(x1 - x0) * 100}%`;
    frame.style.height = `${(y1 - y0) * 100}%`;
    frame.className = "frame";
    frame.classList.toggle("selected", field.id === selected);
    frame.classList.toggle("locked", locked(field));
    frame.classList.toggle("off", field.enabled === false);
    frame.classList.toggle("mark", field.type === "checkbox" || field.type === "radio");
    frame.title = field.label;
    frame.firstChild.textContent = field.type === "checkbox" || field.type === "radio" ? "" : field.label;
  }

  function addFrame(field) {
    const frame = h("div", { class: "frame", "data-id": field.id }, h("span", { class: "tag" }), h("span", { class: "grip" }));
    frames.set(field.id, frame);
    views[field.page].append(frame);
    paint(field);
  }

  function select(id) {
    const before = selected;
    selected = id;
    if (before && before !== id && byId(before)) paint(byId(before));
    const field = id ? byId(id) : null;
    if (!field) {
      showHelp();
      return null;
    }
    paint(field);
    return showProperties(field);
  }

  function removeField(field) {
    fields.splice(fields.indexOf(field), 1);
    frames.get(field.id).remove();
    frames.delete(field.id);
    select(null);
    showCount();
  }

  // --------------------------------------------------------------- pointer

  function position(view, ev) {
    const rect = view.getBoundingClientRect();
    return {
      x: clamp((ev.clientX - rect.left) / rect.width, 0, 1),
      y: clamp((ev.clientY - rect.top) / rect.height, 0, 1),
      width: rect.width,
      height: rect.height,
    };
  }

  function onDown(ev, view, pageNo) {
    if (ev.button !== 0) return;
    const frame = ev.target.closest(".frame");
    const at = position(view, ev);
    if (frame) {
      const field = byId(frame.dataset.id);
      select(field.id);
      if (locked(field)) return;
      drag = { mode: ev.target.classList.contains("grip") ? "resize" : "move", field, at, box: [...field.bbox], view };
    } else {
      select(null);
      if (!doc.can_draw) return;
      const ghost = h("div", { class: "frame ghost" });
      view.append(ghost);
      drag = { mode: "draw", at, view, pageNo, ghost, box: [at.x, at.y, at.x, at.y] };
    }
    view.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  }

  function onMove(ev) {
    if (!drag) return;
    const now = position(drag.view, ev);
    const [x0, y0, x1, y1] = drag.box;
    if (drag.mode === "move") {
      const dx = clamp(now.x - drag.at.x, -x0, 1 - x1);
      const dy = clamp(now.y - drag.at.y, -y0, 1 - y1);
      drag.field.bbox = [x0 + dx, y0 + dy, x1 + dx, y1 + dy];
      paint(drag.field);
    } else if (drag.mode === "resize") {
      const least = [MIN_PIXELS / now.width, MIN_PIXELS / now.height];
      drag.field.bbox = [x0, y0, Math.max(now.x, x0 + least[0]), Math.max(now.y, y0 + least[1])];
      paint(drag.field);
    } else {
      drag.box = [drag.at.x, drag.at.y, now.x, now.y];
      const g = drag.ghost.style;
      g.left = `${Math.min(drag.at.x, now.x) * 100}%`;
      g.top = `${Math.min(drag.at.y, now.y) * 100}%`;
      g.width = `${Math.abs(now.x - drag.at.x) * 100}%`;
      g.height = `${Math.abs(now.y - drag.at.y) * 100}%`;
    }
  }

  function onUp(ev) {
    if (!drag) return;
    const done = drag;
    drag = null;
    if (done.view.hasPointerCapture(ev.pointerId)) done.view.releasePointerCapture(ev.pointerId);
    if (done.mode !== "draw") return;
    done.ghost.remove();
    const now = position(done.view, ev);
    const bbox = [Math.min(done.at.x, now.x), Math.min(done.at.y, now.y), Math.max(done.at.x, now.x), Math.max(done.at.y, now.y)];
    if ((bbox[2] - bbox[0]) * now.width < MIN_PIXELS || (bbox[3] - bbox[1]) * now.height < MIN_PIXELS) return;
    const field = {
      id: newId(), page: done.pageNo, type: guessType(bbox, doc.pages[done.pageNo]), label: "Feld",
      bbox, required: false, source: "manual", enabled: true,
    };
    fields.push(field);
    addFrame(field);
    showCount();
    const input = select(field.id);
    if (input) {
      input.focus();
      input.select();
    }
  }

  // ----------------------------------------------------------------- pages

  const pages = h("div", { class: "pages" });
  doc.pages.forEach((page, n) => {
    const view = h("div", { class: "page-view editable" }, h("img", { alt: "", draggable: "false", src: api.pageUrl(doc.id, n) }));
    view.style.setProperty("--w", page.width);
    view.style.setProperty("--h", page.height);
    view.addEventListener("pointerdown", (ev) => onDown(ev, view, n));
    view.addEventListener("pointermove", onMove);
    view.addEventListener("pointerup", onUp);
    view.addEventListener("pointercancel", onUp);
    views.push(view);
    const note = page.kind === "scan" ? " (gescannte Seite: Felder werden hier nicht erkannt, bitte von Hand einzeichnen)" : "";
    pages.append(h("section", { class: "page-block" },
      h("p", { class: "caption" }, `Seite ${n + 1} von ${doc.pages.length}${note}`), view));
  });
  fields.forEach(addFrame);

  function onKey(ev) {
    if (!root.isConnected) {
      document.removeEventListener("keydown", onKey);
      return;
    }
    if (ev.key !== "Delete" || !selected) return;
    if (ev.target instanceof HTMLElement && ["INPUT", "SELECT", "TEXTAREA"].includes(ev.target.tagName)) return;
    const field = byId(selected);
    if (field && !locked(field)) {
      ev.preventDefault();
      removeField(field);
    }
  }
  document.addEventListener("keydown", onKey);

  save.addEventListener("click", async () => {
    error.textContent = "";
    for (const field of fields) {
      field.label = field.label.trim() || "Feld";
      if (field.type === "radio" && !locked(field)) field.group = (field.group || "").trim() || "Auswahl";
    }
    save.disabled = true;
    try {
      const sent = fields.map(({ id, page, type, label, bbox, required, group, enabled, valign }) =>
        ({ id, page, type, label, bbox, required: Boolean(required), group: group || null, enabled: enabled !== false, valign }));
      await onSave(sent, (message) => { error.textContent = message; });
    } finally {
      save.disabled = false;
    }
  });

  root.append(h("div", { class: "editor" },
    pages,
    h("aside", { class: "panel", "aria-label": "Eigenschaften des Feldes" },
      h("h1", null, "Felder prüfen"),
      h("p", { class: "lead" }, doc.has_form && !doc.needs_review
        ? "Die Felder stammen aus dem Formular im PDF. Sie können Bezeichnungen anpassen und Felder hinzufügen."
        : "Die Rahmen zeigen, wo die Anwendung Felder erkannt hat. Bitte prüfen und wo nötig korrigieren."),
      panel,
      h("div", { class: "panel-foot" }, count, error, save))));
  showHelp();
  showCount();
}
