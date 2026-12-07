// The tools besides filling forms: conversions and the page editor.

import { api } from "./api.js";
import { clear, h } from "./dom.js";

const PDF = "application/pdf,.pdf";

export const TOOLS = [
  {
    id: "ausfuellen",
    title: "Formular ausfüllen",
    text: "Felder im PDF erkennen, im Browser ausfüllen und das ausgefüllte PDF herunterladen.",
  },
  {
    id: "pdf-in-word",
    api: "pdf-to-word",
    title: "PDF in Word",
    text: "Ein PDF in ein bearbeitbares Word-Dokument (.docx) umwandeln.",
    accept: PDF,
    drop: "PDF hierher ziehen",
    note: "Text, Tabellen und Bilder werden in Word nachgebaut. Das Layout kann vom PDF abweichen. "
      + "Gescannte Seiten bleiben Bilder, ihr Text wird nicht erkannt.",
  },
  {
    id: "word-in-pdf",
    api: "word-to-pdf",
    title: "Word in PDF",
    text: "Ein Word-, OpenDocument- oder RTF-Dokument in ein PDF umwandeln.",
    accept: ".docx,.doc,.odt,.rtf",
    drop: "Dokument hierher ziehen",
    note: "Erlaubt sind .docx, .doc, .odt und .rtf. Fehlt eine Schrift des Dokuments auf dem Server, "
      + "wird eine ähnliche verwendet. Makros werden nicht ausgeführt.",
  },
  {
    id: "zusammenfuegen",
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
    id: "seiten",
    title: "Seiten bearbeiten",
    text: "Seiten eines PDF löschen, drehen und neu anordnen.",
  },
  {
    id: "bilder-in-pdf",
    api: "images-to-pdf",
    title: "Bilder in PDF",
    text: "JPG- und PNG-Bilder zu einem PDF verbinden, ein Bild pro Seite.",
    accept: "image/jpeg,image/png,.jpg,.jpeg,.png",
    drop: "Bilder hierher ziehen",
    multiple: true,
    min: 1,
    max: 50,
    action: "PDF erstellen",
    note: "JPG-Bilder werden ohne erneute Komprimierung übernommen.",
  },
  {
    id: "pdf-in-bilder",
    api: "pdf-to-images",
    title: "PDF in Bilder",
    text: "Jede Seite als PNG-Bild mit 150 dpi, zusammen in einer ZIP-Datei.",
    accept: PDF,
    drop: "PDF hierher ziehen",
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

function privacyHint(ctx) {
  const legal = (href, text) => h("a", { href, target: "_blank", rel: "noopener" }, text);
  return h("p", { class: "hint" },
    `Höchstens ${ctx.limits().upload_mb} MB pro Vorgang und ${ctx.limits().pages} Seiten. `,
    "Die Dateien werden nur auf diesem Server verarbeitet und mit «Dateien löschen» oder spätestens ",
    `${ctx.limits().minutes} Minuten nach Ihrer letzten Aktivität gelöscht. `,
    "Mit dem Hochladen akzeptieren Sie die ", legal("/nutzungsbedingungen", "Nutzungsbedingungen"), ".");
}

function tooBig(ctx, files) {
  const total = files.reduce((sum, file) => sum + file.size, 0);
  const limit = ctx.limits().upload_mb;
  if (total <= limit * 1024 * 1024) return "";
  return files.length > 1
    ? `Die Dateien sind zusammen ${mb(total)} MB gross. Erlaubt sind höchstens ${limit} MB.`
    : `Die Datei ist zu gross. Erlaubt sind höchstens ${limit} MB.`;
}

// ------------------------------------------------------------ conversions

export function showJobTool(ctx, tool, message = "", chosen = []) {
  ctx.chrome(null);
  const files = [...chosen];
  const error = h("p", { class: "error", role: "alert" }, message);
  const list = h("ol", { class: "file-list" });
  const pageOption = tool.api === "images-to-pdf" && h("fieldset", { class: "row" },
    h("legend", null, "Seitengrösse"),
    h("div", { class: "options" },
      h("div", { class: "option" },
        h("input", { type: "radio", name: "page", id: "page-a4", value: "a4", checked: true }),
        h("label", { for: "page-a4" }, "A4, Bild eingepasst")),
      h("div", { class: "option" },
        h("input", { type: "radio", name: "page", id: "page-image", value: "image" }),
        h("label", { for: "page-image" }, "So gross wie das Bild"))));
  const go = h("button", { type: "button", class: "primary" }, tool.action || "Umwandeln");
  const actions = tool.multiple && h("div", { class: "buttons" }, go);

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
    const options = {};
    if (pageOption) options.page = pageOption.querySelector("input:checked").value;
    runJob(ctx, tool, files, options);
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
        h("span", { class: "file-actions" },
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
        submit();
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
    zone, error,
    tool.multiple && list,
    pageOption,
    actions,
    tool.note && h("p", { class: "hint" }, tool.note),
    privacyHint(ctx)));
}

async function runJob(ctx, tool, files, options) {
  const alive = ctx.alive();
  const status = h("p", { class: "status", role: "status" }, "Die Dateien werden hochgeladen …");
  ctx.view(h("section", { class: "card" },
    h("h1", null, tool.title),
    h("p", { class: "lead" }, files.map((f) => f.name).join(", ")),
    h("progress", null),
    status));
  const back = (message) => { if (alive()) showJobTool(ctx, tool, message, tool.multiple ? files : []); };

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
  showDone(ctx, tool.title, job.result, [
    h("button", { type: "button", class: "secondary", onclick: () => { ctx.dropEntry(); showJobTool(ctx, tool); } },
      tool.multiple ? "Neue Auswahl" : "Weitere Datei"),
    h("a", { class: "button secondary", href: "#" }, "Alle Werkzeuge"),
  ]);
}

function showDone(ctx, title, result, buttons) {
  const link = h("a", { class: "button primary", href: result.url, download: result.name }, "Herunterladen");
  ctx.view(h("section", { class: "card" },
    h("h1", null, `${title}: fertig`),
    h("p", { class: "lead" }, "Der Download startet automatisch. Falls nicht, laden Sie die Datei hier herunter."),
    h("p", { class: "file-result" }, result.name),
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
