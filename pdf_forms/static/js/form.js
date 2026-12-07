// Step «Ausfüllen»: the detected fields as an ordinary web form, grouped by
// page, next to a preview that shows where the current field sits.

import { api } from "./api.js";
import { h } from "./dom.js";

const MESSAGES = {
  text: "Bitte ausfüllen.",
  multiline: "Bitte ausfüllen.",
  date: "Bitte ausfüllen.",
  select: "Bitte auswählen.",
  checkbox: "Bitte ankreuzen.",
  radio: "Bitte eine Option wählen.",
};

function groupKey(field) {
  return field.source === "acroform" ? `a:${field.name}` : `p:${field.page}:${field.group || ""}`;
}

export function usable(field) {
  return field.enabled !== false && field.type !== "signature";
}

// Builds the form into `root`. `values` is read for the initial state and
// updated on every change, so the entries survive a detour to another step.
export function renderForm(root, doc, values, { onSubmit, onReview }) {
  const fields = doc.fields.filter(usable);
  const rows = new Map();        // field id -> { row, error, focus }
  const readers = [];            // functions that write the current entries into `values`

  const preview = buildPreview(doc);
  const summary = h("p", { class: "error summary", role: "alert" });
  const flatten = h("input", { type: "checkbox", id: "flatten" });
  const submit = h("button", { class: "primary", type: "submit" }, "PDF erstellen");

  function register(field, row, error, focus) {
    const known = rows.has(field.id) || [...rows.values()].some((entry) => entry.row === row);
    rows.set(field.id, { row, error, focus });
    if (known) return;
    row.addEventListener("focusin", (ev) => {
      const id = ev.target.dataset ? ev.target.dataset.field : null;
      preview.show(doc.fields.find((f) => f.id === id) || field);
    });
    // A complaint disappears as soon as the field is touched again.
    const settle = () => {
      row.classList.remove("invalid");
      error.textContent = "";
      if (![...rows.values()].some((entry) => entry.row.classList.contains("invalid"))) summary.textContent = "";
    };
    row.addEventListener("input", settle);
    row.addEventListener("change", settle);
  }

  function label(field, forId) {
    return h("label", { for: forId }, field.label, field.required && h("span", { class: "req", title: "Pflichtfeld" }, " *"));
  }

  function textRow(field) {
    const id = `f-${field.id}`;
    const common = { id, name: field.id, "data-field": field.id, autocomplete: "off" };
    let input;
    if (field.type === "multiline") {
      input = h("textarea", { ...common, rows: 3 });
    } else if (field.type === "date") {
      input = h("input", { ...common, type: "date", max: "9999-12-31" });
    } else {
      input = h("input", { ...common, type: "text", maxlength: field.max_length || null });
    }
    input.value = typeof values[field.id] === "string" ? values[field.id] : "";
    const error = h("p", { class: "error", id: `${id}-error` });
    input.setAttribute("aria-describedby", `${id}-error`);
    const hint = field.max_length ? h("span", { class: "hint" }, `höchstens ${field.max_length} Zeichen`) : null;
    const row = h("div", { class: "row" }, label(field, id), input, hint, error);
    register(field, row, error, input);
    readers.push(() => {
      values[field.id] = input.value;
      if (field.type === "date" && input.validity.badInput) return [field.id, "Kein gültiges Datum."];
      if (field.required && !input.value.trim()) return [field.id, MESSAGES[field.type]];
      return null;
    });
    return row;
  }

  function selectRow(field) {
    const id = `f-${field.id}`;
    const options = field.options || [];
    const current = typeof values[field.id] === "string" ? values[field.id] : "";
    const error = h("p", { class: "error", id: `${id}-error` });
    let input;
    let read;
    if (field.editable) {
      // A dropdown that also takes free text: show the labels, send the export value.
      const listId = `${id}-list`;
      input = h("input", { id, type: "text", list: listId, "data-field": field.id, autocomplete: "off" });
      const known = options.find((o) => o.value === current);
      input.value = known ? known.label : current;
      read = () => {
        const match = options.find((o) => o.label === input.value);
        return match ? match.value : input.value;
      };
    } else {
      input = h("select", { id, "data-field": field.id },
        h("option", { value: "" }, "Bitte wählen"),
        options.map((o) => h("option", { value: o.value }, o.label)));
      input.value = options.some((o) => o.value === current) ? current : "";
      read = () => input.value;
    }
    input.setAttribute("aria-describedby", `${id}-error`);
    const row = h("div", { class: "row" }, label(field, id), input,
      field.editable && h("datalist", { id: `${id}-list` }, options.map((o) => h("option", { value: o.label }))), error);
    register(field, row, error, input);
    readers.push(() => {
      values[field.id] = read();
      return field.required && !values[field.id] ? [field.id, MESSAGES.select] : null;
    });
    return row;
  }

  function checkboxRow(field) {
    const id = `f-${field.id}`;
    const input = h("input", { id, type: "checkbox", "data-field": field.id });
    input.checked = values[field.id] === true;
    const error = h("p", { class: "error", id: `${id}-error` });
    input.setAttribute("aria-describedby", `${id}-error`);
    const row = h("div", { class: "row check" }, h("div", { class: "option" }, input, label(field, id)), error);
    register(field, row, error, input);
    readers.push(() => {
      values[field.id] = input.checked;
      return field.required && !input.checked ? [field.id, MESSAGES.checkbox] : null;
    });
    return row;
  }

  function radioRow(members) {
    const first = members[0];
    const required = members.some((f) => f.required);
    const name = `g-${first.id}`;
    const error = h("p", { class: "error", id: `${name}-error` });
    const inputs = members.map((field) => {
      const input = h("input", { id: `f-${field.id}`, type: "radio", name, "data-field": field.id });
      input.checked = values[field.id] === true;
      return input;
    });
    const reset = !required && h("button", {
      type: "button", class: "link small",
      onclick: () => inputs.forEach((input) => { input.checked = false; }),
    }, "Auswahl aufheben");
    const row = h("fieldset", { class: "row", "aria-describedby": `${name}-error` },
      h("legend", null, first.group || "Auswahl", required && h("span", { class: "req", title: "Pflichtfeld" }, " *")),
      h("div", { class: "options" }, members.map((field, i) =>
        h("div", { class: "option" }, inputs[i], h("label", { for: `f-${field.id}` }, field.label)))),
      reset, error);
    members.forEach((field) => register(field, row, error, inputs[0]));
    readers.push(() => {
      members.forEach((field, i) => { values[field.id] = inputs[i].checked; });
      return required && !inputs.some((input) => input.checked) ? [first.id, MESSAGES.radio] : null;
    });
    return row;
  }

  const sections = [];
  const pages = [...new Set(fields.map((f) => f.page))].sort((a, b) => a - b);
  for (const page of pages) {
    const section = h("section", { class: "page-group" }, h("h2", null, `Seite ${page + 1}`));
    const onPage = fields.filter((f) => f.page === page);
    const done = new Set();
    for (const field of onPage) {
      if (done.has(field.id)) continue;
      if (field.type === "radio") {
        const key = groupKey(field);
        const members = fields.filter((f) => f.type === "radio" && groupKey(f) === key);
        members.forEach((f) => done.add(f.id));
        section.append(radioRow(members));
      } else if (field.type === "checkbox") {
        section.append(checkboxRow(field));
      } else if (field.type === "select") {
        section.append(selectRow(field));
      } else {
        section.append(textRow(field));
      }
      done.add(field.id);
    }
    sections.push(section);
  }

  function clearErrors() {
    summary.textContent = "";
    for (const { row, error } of rows.values()) {
      row.classList.remove("invalid");
      error.textContent = "";
    }
  }

  function showErrors(problems, message) {
    clearErrors();
    let first = null;
    for (const [id, text] of Object.entries(problems)) {
      const entry = rows.get(id);
      if (!entry) continue;
      entry.row.classList.add("invalid");
      entry.error.textContent = text;
      first = first || entry;
    }
    summary.textContent = message || "Bitte prüfen Sie die markierten Felder.";
    if (first) {
      first.focus.focus({ preventScroll: true });
      first.row.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }

  function collect() {
    const problems = {};
    for (const read of readers) {
      const problem = read();
      if (problem) problems[problem[0]] = problem[1];
    }
    return problems;
  }

  const form = h("form", { class: "fill-form", novalidate: true },
    h("h1", null, "Ausfüllen"),
    fields.length
      ? h("p", { class: "lead" }, "Die Felder stehen in der Reihenfolge, in der sie im PDF vorkommen. ",
          fields.some((f) => f.required) && "Mit * markierte Felder sind Pflichtfelder.")
      : h("p", { class: "notice" }, "In diesem PDF sind keine Felder zum Ausfüllen vorhanden."),
    sections,
    doc.fields.some((f) => f.enabled !== false && f.type === "signature") && h("p", { class: "hint signature-note" },
      "Unterschriftsfelder bleiben leer. Unterschreiben Sie das PDF nach dem Herunterladen."),
    h("div", { class: "actions" },
      doc.has_form && doc.can_draw && h("div", { class: "option" }, flatten,
        h("label", { for: "flatten" }, "Formularfelder einbetten (flatten)",
          h("span", { class: "hint block" }, "Die Felder werden fester Seiteninhalt und lassen sich danach nicht mehr bearbeiten."))),
      summary,
      h("div", { class: "buttons" },
        onReview && h("button", { type: "button", class: "secondary", onclick: () => { collect(); onReview(); } }, "Felder prüfen"),
        fields.length ? submit : null)));

  form.addEventListener("input", () => { collect(); });
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const problems = collect();
    if (Object.keys(problems).length) {
      showErrors(problems);
      return;
    }
    clearErrors();
    submit.disabled = true;
    submit.textContent = "PDF wird erstellt …";
    try {
      await onSubmit(flatten.checked, showErrors);
    } finally {
      submit.disabled = false;
      submit.textContent = "PDF erstellen";
    }
  });

  root.append(h("div", { class: "fill" }, form, preview.element));
  if (fields.length) preview.show(fields[0]);
  return { showErrors };
}

// The page image with a frame around the field that has the focus.
function buildPreview(doc) {
  const image = h("img", { alt: "", draggable: "false" });
  const marker = h("div", { class: "marker" });
  const view = h("div", { class: "page-view" }, image, marker);
  const caption = h("p", { class: "caption" });
  const element = h("aside", { class: "preview", "aria-label": "Vorschau der Seite" }, view, caption);
  let shown = -1;

  function show(field) {
    if (!field) return;
    const page = doc.pages[field.page];
    if (!page) return;
    if (shown !== field.page) {
      shown = field.page;
      view.style.setProperty("--w", page.width);
      view.style.setProperty("--h", page.height);
      image.src = api.pageUrl(doc.id, field.page);
      caption.textContent = `Seite ${field.page + 1} von ${doc.pages.length}`;
    }
    const [x0, y0, x1, y1] = field.bbox;
    marker.style.left = `${x0 * 100}%`;
    marker.style.top = `${y0 * 100}%`;
    marker.style.width = `${(x1 - x0) * 100}%`;
    marker.style.height = `${(y1 - y0) * 100}%`;
    marker.hidden = false;
  }

  return { element, show };
}
