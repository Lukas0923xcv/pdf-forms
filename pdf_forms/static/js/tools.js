// The tools besides filling forms: conversions and the page editor.

import { api } from "./api.js";
import { clear, h } from "./dom.js";

export const PDF = "application/pdf,.pdf";

const OFFICE = ".docx,.doc,.odt,.rtf,.xlsx,.xls,.ods,.pptx,.ppt,.odp";

export const GROUPS = ["Ausfüllen und unterschreiben", "Umwandeln", "Seiten", "Schutz und Weitergabe"];

export const TOOLS = [
  {
    id: "ausfuellen",
    group: 0,
    title: "Formular ausfüllen",
    text: "Felder im PDF erkennen, im Browser ausfüllen und das ausgefüllte PDF herunterladen.",
  },
  {
    id: "text-unterschrift",
    group: 0,
    purpose: "place",
    title: "Text und Unterschrift",
    text: "Text an eine beliebige Stelle schreiben und eine Unterschrift zeichnen oder als Bild einsetzen.",
  },
  {
    id: "pdf-in-word",
    group: 1,
    api: "pdf-to-word",
    title: "PDF in Word",
    text: "Ein PDF in ein bearbeitbares Word-Dokument (.docx) umwandeln.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    note: "Text, Tabellen und Bilder werden in Word nachgebaut. Das Layout kann vom PDF abweichen. "
      + "Gescannte Seiten bleiben Bilder, ihr Text wird nicht erkannt.",
  },
  {
    id: "office-in-pdf",
    group: 1,
    api: "office-to-pdf",
    title: "Office in PDF",
    text: "Word-, Excel- und PowerPoint-Dateien, OpenDocument und RTF in ein PDF umwandeln.",
    accept: OFFICE,
    drop: "Dokument hierher ziehen",
    note: "Erlaubt sind .docx, .doc, .xlsx, .xls, .pptx, .ppt, .odt, .ods, .odp und .rtf. Fehlt eine Schrift "
      + "des Dokuments auf dem Server, wird eine ähnliche verwendet. Makros werden nicht ausgeführt.",
  },
  {
    id: "bilder-in-pdf",
    group: 1,
    api: "images-to-pdf",
    title: "Bilder in PDF",
    text: "JPG- und PNG-Bilder zu einem PDF verbinden, ein Bild pro Seite.",
    accept: "image/jpeg,image/png,.jpg,.jpeg,.png",
    drop: "Bilder hierher ziehen",
    multiple: true,
    min: 1,
    max: 50,
    action: "PDF erstellen",
    fields: [
      { name: "page", type: "radio", label: "Seitengrösse", value: "a4",
        choices: [["a4", "A4, Bild eingepasst"], ["image", "So gross wie das Bild"]] },
    ],
    note: "JPG-Bilder werden ohne erneute Komprimierung übernommen.",
  },
  {
    id: "pdf-in-bilder",
    group: 1,
    api: "pdf-to-images",
    title: "PDF in Bilder",
    text: "Jede Seite als PNG-Bild mit 150 dpi, zusammen in einer ZIP-Datei.",
    accept: PDF,
    drop: "PDF hierher ziehen",
  },
  {
    id: "zusammenfuegen",
    group: 2,
    api: "merge",
    title: "PDFs zusammenfügen",
    text: "Mehrere PDFs in der gewünschten Reihenfolge zu einem PDF verbinden.",
    accept: PDF,
    drop: "PDFs hierher ziehen",
    multiple: true,
    min: 2,
    max: 20,
    action: "Zusammenfügen",
    note: "Die Seiten werden unverändert übernommen.",
  },
  {
    id: "teilen",
    group: 2,
    api: "split",
    title: "PDF teilen",
    text: "Seitenbereiche herausziehen oder ein PDF in mehrere Dateien aufteilen.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    action: "Teilen",
    fields: [
      { name: "mode", type: "radio", label: "Aufteilen", value: "ranges",
        choices: [["ranges", "Nach Seitenbereichen"], ["each", "Jede Seite einzeln"], ["every", "Alle n Seiten"]] },
      { name: "ranges", type: "text", label: "Seitenbereiche", value: "", placeholder: "zum Beispiel 1-3, 5, 8-",
        hint: "Ein Bereich ergibt ein PDF, mehrere Bereiche eine ZIP-Datei mit einem PDF pro Bereich. «8-» heisst ab Seite 8 bis zum Schluss.",
        show: (v) => v.mode === "ranges", required: true },
      { name: "every", type: "number", label: "Seiten pro Datei", value: "2", min: 1, max: 1000,
        show: (v) => v.mode === "every" },
    ],
    note: "Die Seiten werden unverändert übernommen.",
  },
  {
    id: "seiten",
    group: 2,
    title: "Seiten bearbeiten",
    text: "Seiten eines PDF löschen, drehen und neu anordnen.",
  },
  {
    id: "seitenzahlen",
    group: 2,
    api: "page-numbers",
    title: "Seitenzahlen einfügen",
    text: "Jede Seite mit einer Seitenzahl versehen, Position und Form wählbar.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    action: "Seitenzahlen einfügen",
    fields: [
      { name: "position", type: "select", label: "Position", value: "bottom-center",
        choices: [["bottom-center", "Unten Mitte"], ["bottom-right", "Unten rechts"], ["bottom-left", "Unten links"],
          ["top-center", "Oben Mitte"], ["top-right", "Oben rechts"], ["top-left", "Oben links"]] },
      { name: "style", type: "select", label: "Form", value: "n",
        choices: [["n", "1"], ["seite-n", "Seite 1"], ["n-von-m", "1 von 9"], ["seite-n-von-m", "Seite 1 von 9"]] },
      { name: "start", type: "number", label: "Erste Seitenzahl", value: "1", min: 0, max: 99999 },
      { name: "size", type: "number", label: "Schriftgrösse in Punkt", value: "10", min: 6, max: 24 },
      { name: "skip_first", type: "checkbox", label: "Erste Seite ohne Zahl (Titelblatt)" },
    ],
    note: "Die Zahlen kommen als Text in Helvetica auf die Seiten. Der übrige Inhalt bleibt, wie er ist.",
  },
  {
    id: "passwort-setzen",
    group: 3,
    api: "protect",
    title: "Passwort setzen",
    text: "Ein PDF mit einem Passwort verschlüsseln (AES-256) und auf Wunsch Drucken und Kopieren sperren.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    action: "Verschlüsseln",
    fields: [
      { name: "password", type: "password", label: "Passwort zum Öffnen", required: true, minLength: 4 },
      { name: "password_again", type: "password", label: "Passwort wiederholen", required: true, local: true },
      { name: "owner_password", type: "password", label: "Passwort für Änderungen (freiwillig)",
        hint: "Leer lassen, dann hebt das Passwort zum Öffnen auch die Sperren auf." },
      { name: "allow_print", type: "checkbox", label: "Drucken erlauben", value: true },
      { name: "allow_copy", type: "checkbox", label: "Kopieren von Text und Bildern erlauben" },
      { name: "allow_forms", type: "checkbox", label: "Formulare ausfüllen erlauben", value: true },
    ],
    note: "Das Passwort wird nur für diesen Vorgang verwendet und nicht gespeichert. Ohne Passwort lässt sich "
      + "das PDF nicht mehr öffnen. Bewahren Sie es gut auf.",
  },
  {
    id: "passwort-entfernen",
    group: 3,
    api: "unlock",
    title: "Passwort entfernen",
    text: "Den Passwortschutz eines PDF aufheben, dessen Passwort Sie kennen.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    action: "Schutz entfernen",
    fields: [
      { name: "password", type: "password", label: "Passwort", required: true },
    ],
    note: "Sperren für Drucken oder Kopieren lassen sich nur mit dem Passwort des Besitzers aufheben. "
      + "Das Passwort wird nicht gespeichert.",
  },
  {
    id: "wasserzeichen",
    group: 3,
    api: "watermark",
    title: "Wasserzeichen",
    text: "Einen Text wie «Kopie» oder «Entwurf» halbdurchsichtig auf jede Seite setzen.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    action: "Wasserzeichen setzen",
    fields: [
      { name: "text", type: "text", label: "Text", value: "KOPIE", required: true, maxLength: 60 },
      { name: "position", type: "select", label: "Position", value: "diagonal",
        choices: [["diagonal", "Schräg über die Seite"], ["top", "Oben"], ["bottom", "Unten"]] },
      { name: "strength", type: "select", label: "Deckkraft", value: "medium",
        choices: [["light", "Schwach"], ["medium", "Mittel"], ["strong", "Stark"]] },
    ],
  },
  {
    id: "metadaten",
    group: 3,
    api: "clean",
    title: "Metadaten entfernen",
    text: "Autor, Software, Zeitstempel, angehängte Dateien und frühere Fassungen vor dem Weitergeben löschen.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    note: "Der sichtbare Inhalt der Seiten bleibt unverändert. Nach dem Bereinigen zeigt die Seite, was entfernt wurde.",
  },
  {
    id: "schwaerzen",
    group: 3,
    purpose: "redact",
    title: "Schwärzen",
    text: "Namen, Nummern und andere Stellen endgültig aus einem PDF entfernen, nicht nur überdecken.",
  },
];

export function toolById(id) {
  return TOOLS.find((tool) => tool.id === id);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const mb = (bytes) => (bytes / 1024 / 1024).toLocaleString("de-CH", { maximumFractionDigits: 1 });
const size = (bytes) => (bytes < 1024 * 1024
  ? `${Math.max(1, Math.round(bytes / 1024)).toLocaleString("de-CH")} KB` : `${mb(bytes)} MB`);

// A drop zone with a file picker. onFiles gets an array of File objects.
let pickers = 0;
export function dropzone({ accept, multiple, title, onFiles }) {
  const id = `datei-${++pickers}`;
  const picker = h("input", { type: "file", id, accept, multiple: Boolean(multiple), class: "visually-hidden" });
  const zone = h("div", { class: "dropzone" },
    h("p", { class: "big" }, title),
    h("p", null, "oder"),
    h("label", { for: id, class: "button primary" }, multiple ? "Dateien auswählen" : "Datei auswählen"),
    picker);
  picker.addEventListener("change", () => {
    const files = [...picker.files];
    picker.value = "";
    if (files.length) onFiles(files);
  });
  for (const type of ["dragenter", "dragover"]) {
    zone.addEventListener(type, (ev) => { ev.preventDefault(); zone.classList.add("over"); });
  }
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (ev) => {
    ev.preventDefault();
    zone.classList.remove("over");
    const files = ev.dataTransfer ? [...ev.dataTransfer.files] : [];
    if (files.length) onFiles(files);
  });
  return zone;
}

export function privacyHint(ctx) {
  const legal = (href, text) => h("a", { href, target: "_blank", rel: "noopener" }, text);
  return h("p", { class: "hint" },
    `Höchstens ${ctx.limits().upload_mb} MB pro Vorgang und ${ctx.limits().pages} Seiten. `,
    "Die Dateien werden nur auf diesem Server verarbeitet und mit «Dateien löschen» oder spätestens ",
    `${ctx.limits().minutes} Minuten nach Ihrer letzten Aktivität gelöscht. `,
    "Mit dem Hochladen akzeptieren Sie die ", legal("/nutzungsbedingungen", "Nutzungsbedingungen"), ".");
}

export function tooBig(ctx, files) {
  const total = files.reduce((sum, file) => sum + file.size, 0);
  const limit = ctx.limits().upload_mb;
  if (total <= limit * 1024 * 1024) return "";
  return files.length > 1
    ? `Die Dateien sind zusammen ${mb(total)} MB gross. Erlaubt sind höchstens ${limit} MB.`
    : `Die Datei ist zu gross. Erlaubt sind höchstens ${limit} MB.`;
}

// ------------------------------------------------------------ settings

let fieldIds = 0;

// The settings of a tool as form fields. values() gives what goes to the
// server, check() a message for the first field that is not filled in right,
// current() everything to show again after an error. Passwords are not kept.
function optionFields(fields, kept = {}) {
  const inputs = {};
  const rows = [];
  for (const original of fields) {
    const field = original.name in kept && original.type !== "password"
      ? { ...original, value: original.type === "checkbox" ? Boolean(kept[original.name]) : kept[original.name] }
      : original;
    const id = `opt-${++fieldIds}`;
    let row;
    if (field.type === "radio") {
      const group = h("div", { class: "options" }, field.choices.map(([value, label], i) => h("div", { class: "option" },
        h("input", { type: "radio", name: id, id: `${id}-${i}`, value, checked: value === field.value }),
        h("label", { for: `${id}-${i}` }, label))));
      inputs[field.name] = { get: () => group.querySelector("input:checked").value, el: group };
      row = h("fieldset", { class: "row" }, h("legend", null, field.label), group);
    } else if (field.type === "checkbox") {
      const box = h("input", { type: "checkbox", id, checked: Boolean(field.value) });
      inputs[field.name] = { get: () => (box.checked ? "1" : ""), el: box };
      row = h("div", { class: "row check" }, h("div", { class: "option" }, box, h("label", { for: id }, field.label)));
    } else {
      const input = field.type === "select"
        ? h("select", { id }, field.choices.map(([value, label]) => h("option", { value, selected: value === field.value }, label)))
        : h("input", {
          type: field.type, id, value: field.value || "", placeholder: field.placeholder, min: field.min, max: field.max,
          maxlength: field.maxLength, autocomplete: field.type === "password" ? "new-password" : "off",
          class: field.type === "number" ? "short" : null,
        });
      inputs[field.name] = { get: () => input.value, el: input };
      row = h("div", { class: "row" }, h("label", { for: id }, field.label), input,
        field.hint && h("span", { class: "hint" }, field.hint));
    }
    rows.push([field, row]);
  }
  const current = () => Object.fromEntries(Object.entries(inputs).map(([name, input]) => [name, input.get()]));
  const update = () => {
    const values = current();
    for (const [field, row] of rows) row.hidden = Boolean(field.show && !field.show(values));
  };
  const element = h("div", { class: "tool-options" }, rows.map(([, row]) => row));
  element.addEventListener("change", update);
  element.addEventListener("input", update);
  update();
  return {
    element,
    current,
    values: () => {
      const values = current();
      const sent = {};
      for (const [field, row] of rows) {
        if (!field.local && !row.hidden) sent[field.name] = values[field.name];
      }
      return sent;
    },
    check: () => {
      const values = current();
      for (const [field, row] of rows) {
        if (row.hidden) continue;
        const value = values[field.name];
        if (field.required && !String(value).trim()) return `Bitte füllen Sie «${field.label}» aus.`;
        if (field.minLength && value.length < field.minLength) {
          return `«${field.label}» muss mindestens ${field.minLength} Zeichen lang sein.`;
        }
      }
      if ("password_again" in values && values.password !== values.password_again) {
        return "Die beiden Passwörter stimmen nicht überein.";
      }
      return "";
    },
  };
}

// ------------------------------------------------------------ conversions

export function showJobTool(ctx, tool, message = "", chosen = [], kept = {}) {
  ctx.chrome(null);
  const files = [...chosen];
  const error = h("p", { class: "error", role: "alert" }, message);
  const list = h("ol", { class: "file-list" });
  const settings = tool.fields ? optionFields(tool.fields, kept) : null;
  const go = h("button", { type: "button", class: "primary" }, tool.action || "Umwandeln");
  const collects = tool.multiple || Boolean(settings);
  const actions = collects && h("div", { class: "buttons" }, go);

  const submit = () => {
    error.textContent = "";
    if (files.length < (tool.min || 1)) {
      error.textContent = tool.min > 1 ? `Bitte mindestens ${tool.min} Dateien auswählen.` : "Bitte eine Datei auswählen.";
      return;
    }
    const problem = tooBig(ctx, files);
    if (problem) {
      error.textContent = problem;
      return;
    }
    let options = {};
    if (settings) {
      const problem = settings.check();
      if (problem) {
        error.textContent = problem;
        return;
      }
      options = settings.values();
    }
    runJob(ctx, tool, files, options, settings ? settings.current() : {});
  };
  go.addEventListener("click", submit);

  function drawList() {
    clear(list);
    list.hidden = !files.length;
    if (actions) actions.hidden = !files.length;
    files.forEach((file, index) => {
      const move = (by) => {
        files.splice(index + by, 0, files.splice(index, 1)[0]);
        drawList();
        const again = list.children[index + by];
        if (again) again.querySelector(by < 0 ? "[data-act=up]" : "[data-act=down]")?.focus();
      };
      list.append(h("li", null,
        h("span", { class: "file-name" }, file.name),
        h("span", { class: "hint" }, size(file.size)),
        tool.multiple && h("span", { class: "file-actions" },
          h("button", { type: "button", class: "secondary small", "data-act": "up", disabled: index === 0,
            "aria-label": `${file.name} nach oben`, onclick: () => move(-1) }, "↑"),
          h("button", { type: "button", class: "secondary small", "data-act": "down", disabled: index === files.length - 1,
            "aria-label": `${file.name} nach unten`, onclick: () => move(1) }, "↓"),
          h("button", { type: "button", class: "secondary small", "aria-label": `${file.name} entfernen`,
            onclick: () => { files.splice(index, 1); drawList(); } }, "Entfernen"))));
    });
  }

  const zone = dropzone({
    accept: tool.accept,
    multiple: tool.multiple,
    title: tool.drop,
    onFiles: (picked) => {
      error.textContent = "";
      if (!tool.multiple) {
        if (picked.length > 1) {
          error.textContent = "Bitte nur eine Datei auswählen.";
          return;
        }
        files.splice(0, files.length, picked[0]);
        if (!settings) {
          submit();
          return;
        }
        drawList();
        return;
      }
      if (files.length + picked.length > tool.max) {
        error.textContent = `Bitte höchstens ${tool.max} Dateien auswählen.`;
        return;
      }
      files.push(...picked);
      drawList();
    },
  });
  drawList();

  ctx.view(h("section", { class: "card" },
    h("p", { class: "back" }, h("a", { href: "#" }, "Alle Werkzeuge")),
    h("h1", null, tool.title),
    h("p", { class: "lead" }, tool.text),
    zone,
    collects && list,
    settings && settings.element,
    error,
    actions,
    tool.note && h("p", { class: "hint" }, tool.note),
    privacyHint(ctx)));
}

async function runJob(ctx, tool, files, options, kept) {
  const alive = ctx.alive();
  const status = h("p", { class: "status", role: "status" }, "Die Dateien werden hochgeladen …");
  ctx.view(h("section", { class: "card" },
    h("h1", null, tool.title),
    h("p", { class: "lead" }, files.map((f) => f.name).join(", ")),
    h("progress", null),
    status));
  // After an error the files and settings stay, so a wrong password or
  // page range can be corrected without choosing the file again.
  const keep = tool.multiple || tool.fields;
  const back = (message) => { if (alive()) showJobTool(ctx, tool, message, keep ? files : [], kept); };

  let job = await ctx.attempt(() => api.job(tool.api, files, options), back);
  if (!job || !alive()) return;
  ctx.setEntry(job);
  status.textContent = "Wird umgewandelt …";
  while (job && job.state === "working") {
    await sleep(700);
    if (!alive()) return;
    const id = job.id;
    job = await ctx.attempt(() => api.document(id), back);
  }
  if (!job || !alive()) return;
  if (job.state === "error") {
    await ctx.attempt(() => api.remove(job.id), () => {});
    ctx.setEntry(null);
    back(job.error ? job.error.message : "Die Datei konnte nicht umgewandelt werden.");
    return;
  }
  const removed = job.report && job.report.removed;
  const report = removed && (removed.length
    ? h("div", null, h("p", null, "Entfernt wurde:"), h("ul", { class: "report" }, removed.map((item) => h("li", null, item))))
    : h("p", null, "Das PDF enthielt keine Metadaten. Frühere Fassungen und Vorschaubilder wurden trotzdem entfernt."));
  showDone(ctx, tool.title, job.result, [
    h("button", { type: "button", class: "secondary", onclick: () => { ctx.dropEntry(); showJobTool(ctx, tool); } },
      tool.multiple ? "Neue Auswahl" : "Weitere Datei"),
    h("a", { class: "button secondary", href: "#" }, "Alle Werkzeuge"),
  ], report);
}

export function showDone(ctx, title, result, buttons, extra = null) {
  const link = h("a", { class: "button primary", href: result.url, download: result.name }, "Herunterladen");
  ctx.view(h("section", { class: "card" },
    h("h1", null, `${title}: fertig`),
    h("p", { class: "lead" }, "Der Download startet automatisch. Falls nicht, laden Sie die Datei hier herunter."),
    h("p", { class: "file-result" }, result.name),
    extra,
    h("div", { class: "buttons" }, link, ...buttons)));
  link.click();
}

// ---------------------------------------------------------- page editor

export function showPagesTool(ctx, message = "") {
  ctx.chrome(null);
  const tool = toolById("seiten");
  const error = h("p", { class: "error", role: "alert" }, message);
  const zone = dropzone({
    accept: PDF,
    multiple: false,
    title: "PDF hierher ziehen",
    onFiles: (files) => {
      error.textContent = files.length > 1 ? "Bitte nur eine Datei auswählen." : tooBig(ctx, files);
      if (!error.textContent) loadPages(ctx, files[0]);
    },
  });
  ctx.view(h("section", { class: "card" },
    h("p", { class: "back" }, h("a", { href: "#" }, "Alle Werkzeuge")),
    h("h1", null, tool.title),
    h("p", { class: "lead" }, tool.text),
    zone, error,
    h("p", { class: "hint" }, "Die Seiten selbst werden nicht verändert, nur ihre Reihenfolge und Drehung."),
    privacyHint(ctx)));
}

async function loadPages(ctx, file) {
  const alive = ctx.alive();
  ctx.view(h("section", { class: "card" },
    h("h1", null, "Seiten bearbeiten"), h("p", { class: "lead" }, file.name), h("progress", null),
    h("p", { class: "status", role: "status" }, "Das PDF wird hochgeladen …")));
  const doc = await ctx.attempt(() => api.pagesUpload(file), (message) => { if (alive()) showPagesTool(ctx, message); });
  if (!doc || !alive()) return;
  ctx.setEntry(doc);
  const items = doc.pages.map((size, page) => ({ page, rotate: 0, removed: false, ...size }));
  arrangePages(ctx, doc, items);
}

function arrangePages(ctx, doc, items, message = "") {
  ctx.chrome(null);
  const grid = h("ol", { class: "pages-grid" });
  const error = h("p", { class: "error", role: "alert" }, message);
  const count = h("p", { class: "status", role: "status" });
  const create = h("button", { type: "button", class: "primary" }, "PDF erstellen");

  function draw(focus) {
    clear(grid);
    items.forEach((item, index) => {
      const label = `Seite ${item.page + 1}`;
      const act = (name, fn) => () => {
        fn();
        draw({ page: item.page, act: name });
      };
      const turn = (by) => act(by < 0 ? "left" : "right", () => { item.rotate = (item.rotate + by + 360) % 360; });
      const move = (by) => act(by < 0 ? "back" : "forward", () => { items.splice(index + by, 0, items.splice(index, 1)[0]); });
      const image = h("img", { src: api.pageUrl(doc.id, item.page), alt: label, class: `rot-${item.rotate}`, loading: "lazy" });
      grid.append(h("li", { class: item.removed ? "page-tile removed" : "page-tile", "data-page": item.page },
        h("div", { class: "thumb" }, image),
        h("p", { class: "page-label" }, label, item.rotate ? ` · ${item.rotate}°` : ""),
        h("div", { class: "tile-actions" },
          h("button", { type: "button", class: "secondary small", "data-act": "left", disabled: item.removed,
            "aria-label": `${label} nach links drehen`, title: "Nach links drehen", onclick: turn(-90) }, "↺"),
          h("button", { type: "button", class: "secondary small", "data-act": "right", disabled: item.removed,
            "aria-label": `${label} nach rechts drehen`, title: "Nach rechts drehen", onclick: turn(90) }, "↻"),
          h("button", { type: "button", class: "secondary small", "data-act": "back", disabled: index === 0,
            "aria-label": `${label} nach vorne schieben`, title: "Nach vorne", onclick: move(-1) }, "←"),
          h("button", { type: "button", class: "secondary small", "data-act": "forward", disabled: index === items.length - 1,
            "aria-label": `${label} nach hinten schieben`, title: "Nach hinten", onclick: move(1) }, "→"),
          h("button", { type: "button", class: "secondary small", "data-act": "remove",
            onclick: act("remove", () => { item.removed = !item.removed; }) },
            item.removed ? "Zurückholen" : "Entfernen"))));
    });
    const kept = items.filter((item) => !item.removed).length;
    count.textContent = `${kept} von ${items.length} Seiten im neuen PDF`;
    create.disabled = kept === 0;
    if (focus) {
      const tile = grid.querySelector(`[data-page="${focus.page}"]`);
      const button = tile && tile.querySelector(`[data-act="${focus.act}"]`);
      if (button && !button.disabled) button.focus();
      else if (tile) tile.querySelector("button:not([disabled])")?.focus();
    }
  }

  create.addEventListener("click", async () => {
    error.textContent = "";
    create.disabled = true;
    const pages = items.filter((item) => !item.removed).map(({ page, rotate }) => ({ page, rotate }));
    const result = await ctx.attempt(() => api.arrange(doc.id, pages), (text) => { error.textContent = text; });
    create.disabled = false;
    if (!result) return;
    showDone(ctx, "Seiten bearbeiten", result, [
      h("button", { type: "button", class: "secondary", onclick: () => arrangePages(ctx, doc, items) }, "Weiter bearbeiten"),
      h("button", { type: "button", class: "secondary", onclick: () => { ctx.dropEntry(); showPagesTool(ctx); } }, "Anderes PDF"),
    ]);
  });

  draw();
  ctx.view(h("section", { class: "card wide" },
    h("p", { class: "back" }, h("a", { href: "#" }, "Alle Werkzeuge")),
    h("h1", null, "Seiten bearbeiten"),
    h("p", { class: "lead" }, doc.name, ".pdf"),
    grid,
    count,
    error,
    h("div", { class: "buttons" },
      create,
      h("button", { type: "button", class: "secondary", onclick: () => { ctx.dropEntry(); showPagesTool(ctx); } }, "Anderes PDF"))));
}
