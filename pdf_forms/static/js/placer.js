// «Text und Unterschrift» and «Schwärzen»: boxes drawn on large page
// previews. The server writes text and signatures into the boxes, or
// removes everything under them. Positions are fractions of the page as
// shown, so they do not depend on the size of the preview.

import { api } from "./api.js";
import { append, clear, h } from "./dom.js";
import { PDF, dropzone, privacyHint, showDone, tooBig } from "./tools.js";

const MIN_PIXELS = 6;
const SIZES = [8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 48];
const DEFAULT_SIZE = 11;
const SIGNATURE_WIDTH = 170;          // points, for a signature set with a click
const SIGNATURE_MAX_SIDE = 1600;      // pixels of a signature picture
const IMAGE_TYPES = "image/png,image/jpeg,.png,.jpg,.jpeg";

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
let counter = 0;
const newId = () => `p${++counter}`;

export function showPlaceTool(ctx, tool, message = "") {
  ctx.chrome(null);
  const error = h("p", { class: "error", role: "alert" }, message);
  const zone = dropzone({
    accept: PDF,
    multiple: false,
    title: "PDF hierher ziehen",
    onFiles: (files) => {
      error.textContent = files.length > 1 ? "Bitte nur eine Datei auswählen." : tooBig(ctx, files);
      if (!error.textContent) load(ctx, tool, files[0]);
    },
  });
  ctx.view(h("section", { class: "card" },
    h("p", { class: "back" }, h("a", { href: "#" }, "Alle Werkzeuge")),
    h("h1", null, tool.title),
    h("p", { class: "lead" }, tool.text),
    zone, error,
    h("p", { class: "hint" }, tool.purpose === "redact"
      ? "Was unter den Balken liegt, entfernt der Server aus dem PDF: Text, Bildteile, Formularfelder und Links. "
        + "Der Rest der Seite bleibt, wie er ist."
      : "Text und Unterschrift kommen als Text und Bild auf die Seite. Der übrige Inhalt bleibt, wie er ist."),
    privacyHint(ctx)));
}

async function load(ctx, tool, file) {
  const alive = ctx.alive();
  ctx.view(h("section", { class: "card" },
    h("h1", null, tool.title), h("p", { class: "lead" }, file.name), h("progress", null),
    h("p", { class: "status", role: "status" }, "Das PDF wird hochgeladen …")));
  const doc = await ctx.attempt(() => api.pagesUpload(file, tool.purpose),
    (text) => { if (alive()) showPlaceTool(ctx, tool, text); });
  if (!doc || !alive()) return;
  ctx.setEntry(doc);
  renderPlacer(ctx, tool, doc, { items: [], signatures: [], current: null, mode: "text" });
}

// ------------------------------------------------------------ signatures

// The ink of a canvas, cut to its bounding box, as a PNG data URL.
function trimmed(canvas) {
  const context = canvas.getContext("2d");
  const { width, height } = canvas;
  const pixels = context.getImageData(0, 0, width, height).data;
  let x0 = width; let y0 = height; let x1 = -1; let y1 = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (pixels[(y * width + x) * 4 + 3] > 8) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
    }
  }
  if (x1 < 0) return null;
  const pad = 4;
  x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad);
  x1 = Math.min(width - 1, x1 + pad); y1 = Math.min(height - 1, y1 + pad);
  const out = document.createElement("canvas");
  out.width = x1 - x0 + 1;
  out.height = y1 - y0 + 1;
  out.getContext("2d").drawImage(canvas, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
  return { url: out.toDataURL("image/png"), width: out.width, height: out.height };
}

function signaturePad(onDone, onCancel) {
  const canvas = h("canvas", { class: "signature-pad", width: 900, height: 300, "aria-label": "Feld zum Unterschreiben" });
  const context = canvas.getContext("2d");
  context.lineCap = "round";
  context.lineJoin = "round";
  context.strokeStyle = "#1a1a1a";
  context.lineWidth = 5;
  let last = null;
  const at = (ev) => {
    const rect = canvas.getBoundingClientRect();
    return [(ev.clientX - rect.left) * canvas.width / rect.width, (ev.clientY - rect.top) * canvas.height / rect.height];
  };
  canvas.addEventListener("pointerdown", (ev) => {
    last = at(ev);
    canvas.setPointerCapture(ev.pointerId);
    context.beginPath();
    context.arc(last[0], last[1], context.lineWidth / 2, 0, Math.PI * 2);
    context.fillStyle = context.strokeStyle;
    context.fill();
    ev.preventDefault();
  });
  canvas.addEventListener("pointermove", (ev) => {
    if (!last) return;
    const now = at(ev);
    context.beginPath();
    context.moveTo(last[0], last[1]);
    context.lineTo(now[0], now[1]);
    context.stroke();
    last = now;
  });
  const stop = () => { last = null; };
  canvas.addEventListener("pointerup", stop);
  canvas.addEventListener("pointercancel", stop);
  const error = h("p", { class: "error", role: "alert" });
  return h("div", { class: "signature-box" },
    h("p", { class: "hint" }, "Mit Maus, Finger oder Stift im Feld unterschreiben."),
    canvas,
    error,
    h("div", { class: "buttons" },
      h("button", { type: "button", class: "primary", onclick: () => {
        const result = trimmed(canvas);
        if (!result) {
          error.textContent = "Das Feld ist noch leer.";
          return;
        }
        onDone(result);
      } }, "Übernehmen"),
      h("button", { type: "button", class: "secondary", onclick: () => context.clearRect(0, 0, canvas.width, canvas.height) }, "Neu"),
      h("button", { type: "button", class: "secondary", onclick: onCancel }, "Abbrechen")));
}

// A photo or scan of a signature. A light background becomes transparent,
// so the signature does not cover lines and text of the page.
async function signatureFromFile(file, clearBackground) {
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const scale = Math.min(1, SIGNATURE_MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    const context = canvas.getContext("2d");
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    if (clearBackground) {
      const data = context.getImageData(0, 0, canvas.width, canvas.height);
      const p = data.data;
      for (let i = 0; i < p.length; i += 4) {
        const light = 0.299 * p[i] + 0.587 * p[i + 1] + 0.114 * p[i + 2];
        // full ink below 130, gone above 205, a soft edge between
        const keep = clamp((205 - light) / 75, 0, 1);
        p[i + 3] = Math.round(p[i + 3] * keep);
      }
      context.putImageData(data, 0, 0);
    }
    return trimmed(canvas);
  } catch {
    return null;
  } finally {
    URL.revokeObjectURL(url);
  }
}

// ---------------------------------------------------------------- editor

function renderPlacer(ctx, tool, doc, work, message = "") {
  ctx.chrome(null);
  const redacting = tool.purpose === "redact";
  const { items, signatures } = work;
  const frames = new Map();
  const views = [];
  let selected = null;
  let drag = null;
  let pad = null;               // signature drawing open in the panel

  const byId = (id) => items.find((item) => item.id === id);
  const panel = h("div", { class: "panel-body" });
  const count = h("p", { class: "hint" });
  const error = h("p", { class: "error", role: "alert" }, message);
  const create = h("button", { type: "button", class: "primary" }, redacting ? "Schwärzen" : "PDF erstellen");

  function showCount() {
    const n = items.length;
    count.textContent = redacting
      ? (n === 1 ? "1 Bereich markiert" : `${n} Bereiche markiert`)
      : (n === 1 ? "1 Eintrag" : `${n} Einträge`);
    create.disabled = n === 0;
  }

  // ------------------------------------------------------------- frames

  function paint(item) {
    const frame = frames.get(item.id);
    if (!frame) return;
    const [x0, y0, x1, y1] = item.rect;
    frame.style.left = `${x0 * 100}%`;
    frame.style.top = `${y0 * 100}%`;
    frame.style.width = `${(x1 - x0) * 100}%`;
    frame.style.height = `${(y1 - y0) * 100}%`;
    frame.classList.toggle("selected", item.id === selected);
    if (item.type === "text") {
      frame.style.setProperty("--size", item.size);
      frame.querySelector(".placed-text").textContent = item.text;
    }
  }

  function addFrame(item) {
    const inner = item.type === "text" ? h("div", { class: "placed-text" })
      : item.type === "image" ? h("img", { src: signatures[item.image].url, alt: "Unterschrift", draggable: "false" })
        : null;
    const frame = h("div", { class: `frame placed ${item.type}`, "data-id": item.id }, inner, h("span", { class: "grip" }));
    frames.set(item.id, frame);
    views[item.page].append(frame);
    paint(item);
  }

  function removeItem(item) {
    items.splice(items.indexOf(item), 1);
    frames.get(item.id).remove();
    frames.delete(item.id);
    select(null);
    showCount();
  }

  function select(id) {
    const before = selected;
    selected = id;
    if (before && before !== id && byId(before)) paint(byId(before));
    const item = id ? byId(id) : null;
    if (item) paint(item);
    return showPanel(item);
  }

  // -------------------------------------------------------------- panel

  function modeChoice() {
    const choice = (value, label) => h("div", { class: "option" },
      h("input", { type: "radio", name: "place-mode", id: `mode-${value}`, value, checked: work.mode === value,
        onchange: () => { work.mode = value; showPanel(null); } }),
      h("label", { for: `mode-${value}` }, label));
    return h("fieldset", { class: "row" }, h("legend", null, "Neuer Rahmen setzt"),
      h("div", { class: "options" }, choice("text", "Text"), choice("signature", "Unterschrift")));
  }

  function signatureSection() {
    if (pad) return pad;
    const current = work.current === null ? null : signatures[work.current];
    const upload = h("input", { type: "file", accept: IMAGE_TYPES, id: "signature-file", class: "visually-hidden" });
    const clearBackground = h("input", { type: "checkbox", id: "signature-clear", checked: true });
    const problem = h("p", { class: "error", role: "alert" });
    upload.addEventListener("change", async () => {
      const file = upload.files[0];
      upload.value = "";
      if (!file) return;
      if (file.size > 15 * 1024 * 1024) {
        problem.textContent = "Das Bild ist zu gross (höchstens 15 MB).";
        return;
      }
      const result = await signatureFromFile(file, clearBackground.checked);
      if (!result) {
        problem.textContent = "Das Bild lässt sich nicht lesen oder ist leer. Bitte ein JPG oder PNG wählen.";
        return;
      }
      useSignature(result);
    });
    return h("div", { class: "signature-box" },
      h("h2", null, "Unterschrift"),
      current
        ? h("div", { class: "signature-preview" }, h("img", { src: current.url, alt: "Ihre Unterschrift" }))
        : h("p", { class: "hint" }, "Noch keine Unterschrift. Zeichnen Sie eine oder laden Sie ein Bild davon hoch."),
      h("div", { class: "buttons" },
        h("button", { type: "button", class: "secondary", onclick: () => {
          pad = signaturePad(useSignature, () => { pad = null; showPanel(selected ? byId(selected) : null); });
          showPanel(null);
        } }, current ? "Neu zeichnen" : "Zeichnen"),
        upload,
        h("label", { for: "signature-file", class: "button secondary" }, "Bild hochladen")),
      h("div", { class: "row check" }, h("div", { class: "option" }, clearBackground,
        h("label", { for: "signature-clear" }, "Hellen Hintergrund eines Bildes entfernen"))),
      problem);
  }

  function useSignature(result) {
    signatures.push(result);
    work.current = signatures.length - 1;
    work.mode = "signature";
    pad = null;
    select(null);
  }

  function showPanel(item) {
    let focus = null;
    const parts = [];
    if (item && item.type === "text") {
      const text = h("textarea", { id: "pl-text", rows: 4, maxlength: 2000 });
      text.value = item.text;
      text.addEventListener("input", () => { item.text = text.value; paint(item); });
      const size = h("select", { id: "pl-size" }, SIZES.map((n) => h("option", { value: n, selected: n === item.size }, `${n} Punkt`)));
      size.addEventListener("change", () => { item.size = Number(size.value); work.size = item.size; paint(item); });
      parts.push(h("h2", null, `Text auf Seite ${item.page + 1}`),
        h("div", { class: "row" }, h("label", { for: "pl-text" }, "Text"), text,
          h("span", { class: "hint" }, "Zu langer Text wird kleiner gesetzt, bis er in den Rahmen passt.")),
        h("div", { class: "row" }, h("label", { for: "pl-size" }, "Schriftgrösse"), size),
        h("div", { class: "buttons" }, h("button", { type: "button", class: "secondary", onclick: () => removeItem(item) }, "Text löschen")));
      focus = text;
    } else if (item) {
      const what = item.type === "image" ? "Unterschrift" : "Bereich";
      parts.push(h("h2", null, `${what} auf Seite ${item.page + 1}`),
        h("p", { class: "hint" }, "Ziehen zum Verschieben, am Punkt unten rechts ziehen für die Grösse."),
        h("div", { class: "buttons" }, h("button", { type: "button", class: "secondary", onclick: () => removeItem(item) }, `${what} löschen`)));
    } else if (redacting) {
      parts.push(h("h2", null, "So geht es"),
        h("ul", { class: "help" },
          h("li", null, "Auf der Seite einen Rahmen über das ziehen, was verschwinden soll."),
          h("li", null, "Rahmen anklicken: verschieben, Grösse ändern, mit Entf löschen."),
          h("li", null, "Oder unten nach einem Wort suchen und alle Stellen markieren.")),
        searchBox());
    } else {
      parts.push(modeChoice(),
        h("ul", { class: "help" },
          h("li", null, work.mode === "text"
            ? "Auf die Seite klicken oder einen Rahmen ziehen, dann den Text eintippen."
            : "Auf die Seite klicken, wo die Unterschrift hin soll, oder einen Rahmen ziehen."),
          h("li", null, "Rahmen anklicken: verschieben, Grösse ändern, mit Entf löschen.")),
        work.mode === "signature" && signatureSection());
    }
    append(clear(panel), parts);
    return focus;
  }

  function searchBox() {
    const input = h("input", { type: "search", id: "pl-search", maxlength: 200, autocomplete: "off" });
    const status = h("p", { class: "hint", role: "status" });
    const go = h("button", { type: "button", class: "secondary" }, "Alle Stellen markieren");
    const run = async () => {
      status.textContent = "";
      go.disabled = true;
      const result = await ctx.attempt(() => api.search(doc.id, input.value), (text) => { status.textContent = text; });
      go.disabled = false;
      if (!result) return;
      let added = 0;
      for (const hit of result.hits) {
        const same = items.some((item) => item.page === hit.page && item.rect.every((v, i) => Math.abs(v - hit.rect[i]) < 0.001));
        if (same) continue;
        const item = { id: newId(), type: "redact", page: hit.page, rect: hit.rect };
        items.push(item);
        addFrame(item);
        added++;
      }
      showCount();
      if (!result.hits.length) {
        status.textContent = "Nicht gefunden. Auf gescannten Seiten findet die Suche nichts, dort bitte von Hand markieren.";
      } else {
        const pages = [...new Set(result.hits.map((hit) => hit.page + 1))].join(", ");
        status.textContent = `${result.hits.length} ${result.hits.length === 1 ? "Stelle" : "Stellen"} gefunden `
          + `(Seite ${pages}), ${added} neu markiert.`;
      }
    };
    go.addEventListener("click", run);
    input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); run(); } });
    return h("div", { class: "search-box" },
      h("div", { class: "row" }, h("label", { for: "pl-search" }, "Wort oder Ausdruck suchen"), input,
        h("span", { class: "hint" }, "Gross- und Kleinschreibung spielt keine Rolle.")),
      h("div", { class: "buttons" }, go), status);
  }

  // ------------------------------------------------------------ pointer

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
    if (frame && frame.dataset.id) {
      const item = byId(frame.dataset.id);
      select(item.id);
      drag = { mode: ev.target.classList.contains("grip") ? "resize" : "move", item, at, box: [...item.rect], view };
    } else {
      if (selected) select(null);
      const ghost = h("div", { class: "frame ghost" });
      view.append(ghost);
      drag = { mode: "draw", at, view, pageNo, ghost };
    }
    view.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  }

  function onMove(ev) {
    if (!drag) return;
    const now = position(drag.view, ev);
    if (drag.mode === "move") {
      const [x0, y0, x1, y1] = drag.box;
      const dx = clamp(now.x - drag.at.x, -x0, 1 - x1);
      const dy = clamp(now.y - drag.at.y, -y0, 1 - y1);
      drag.item.rect = [x0 + dx, y0 + dy, x1 + dx, y1 + dy];
      paint(drag.item);
    } else if (drag.mode === "resize") {
      const [x0, y0] = drag.box;
      drag.item.rect = [x0, y0, Math.max(now.x, x0 + MIN_PIXELS / now.width), Math.max(now.y, y0 + MIN_PIXELS / now.height)];
      paint(drag.item);
    } else {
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
    const page = doc.pages[done.pageNo];
    let rect = [Math.min(done.at.x, now.x), Math.min(done.at.y, now.y), Math.max(done.at.x, now.x), Math.max(done.at.y, now.y)];
    const clicked = (rect[2] - rect[0]) * now.width < MIN_PIXELS || (rect[3] - rect[1]) * now.height < MIN_PIXELS;
    let item;
    if (redacting) {
      if (clicked) return;
      item = { id: newId(), type: "redact", page: done.pageNo, rect };
    } else if (work.mode === "signature") {
      if (work.current === null) {
        error.textContent = "Bitte zuerst eine Unterschrift zeichnen oder hochladen.";
        return;
      }
      if (clicked) {
        const sig = signatures[work.current];
        const width = Math.min(SIGNATURE_WIDTH, page.width * 0.8);
        const height = width * sig.height / sig.width;
        rect = box(done.at, width / page.width, height / page.height);
      }
      item = { id: newId(), type: "image", page: done.pageNo, rect, image: work.current };
    } else {
      const size = work.size || DEFAULT_SIZE;
      if (clicked) rect = box(done.at, Math.min(220, page.width * 0.6) / page.width, (size * 1.3 + 3) / page.height);
      item = { id: newId(), type: "text", page: done.pageNo, rect, text: "", size };
    }
    error.textContent = "";
    items.push(item);
    addFrame(item);
    showCount();
    const focus = select(item.id);
    if (focus) focus.focus();
  }

  // A box of the given size whose top left corner is where the page was
  // clicked, moved back onto the page where it would stick out.
  function box(at, width, height) {
    const x0 = clamp(at.x, 0, Math.max(0, 1 - width));
    const y0 = clamp(at.y - height / 2, 0, Math.max(0, 1 - height));
    return [x0, y0, Math.min(1, x0 + width), Math.min(1, y0 + height)];
  }

  // -------------------------------------------------------------- pages

  const pages = h("div", { class: "pages" });
  doc.pages.forEach((page, n) => {
    const view = h("div", { class: "page-view editable placing" },
      h("img", { alt: "", draggable: "false", src: api.pageUrl(doc.id, n), loading: n > 1 ? "lazy" : null }));
    view.style.setProperty("--w", page.width);
    view.style.setProperty("--h", page.height);
    view.addEventListener("pointerdown", (ev) => onDown(ev, view, n));
    view.addEventListener("pointermove", onMove);
    view.addEventListener("pointerup", onUp);
    view.addEventListener("pointercancel", onUp);
    views.push(view);
    pages.append(h("section", { class: "page-block" },
      h("p", { class: "caption" }, `Seite ${n + 1} von ${doc.pages.length}`), view));
  });
  items.forEach(addFrame);

  const root = h("div", { class: "editor" });
  function onKey(ev) {
    if (!root.isConnected) {
      document.removeEventListener("keydown", onKey);
      return;
    }
    if (ev.target instanceof HTMLElement && ["INPUT", "SELECT", "TEXTAREA"].includes(ev.target.tagName)) return;
    if (ev.key === "Escape" && selected) select(null);
    if ((ev.key === "Delete" || ev.key === "Backspace") && selected) {
      ev.preventDefault();
      removeItem(byId(selected));
    }
  }
  document.addEventListener("keydown", onKey);

  create.addEventListener("click", async () => {
    error.textContent = "";
    if (!redacting && items.some((item) => item.type === "text" && !item.text.trim())) {
      const empty = items.find((item) => item.type === "text" && !item.text.trim());
      select(empty.id)?.focus();
      error.textContent = "Ein Textrahmen ist noch leer. Bitte Text eintragen oder den Rahmen löschen.";
      return;
    }
    create.disabled = true;
    let result;
    if (redacting) {
      const areas = items.map(({ page, rect }) => ({ page, rect }));
      result = await ctx.attempt(() => api.redact(doc.id, areas), (text) => { error.textContent = text; });
    } else {
      // Only the signatures in use go to the server, numbered anew.
      const used = [...new Set(items.filter((item) => item.type === "image").map((item) => item.image))];
      const sent = items.map(({ type, page, rect, text, size, image }) => (type === "text"
        ? { type, page, rect, text, size }
        : { type, page, rect, image: used.indexOf(image) }));
      result = await ctx.attempt(() => api.place(doc.id, sent, used.map((n) => signatures[n].url)),
        (text) => { error.textContent = text; });
    }
    create.disabled = false;
    if (!result) return;
    const report = result.removed && result.removed.length
      ? h("div", null, h("p", null, "Geschwärzt wurde:"), h("ul", { class: "report" }, result.removed.map((line) => h("li", null, line))),
        h("p", { class: "hint" }, "Prüfen Sie das Ergebnis, bevor Sie es weitergeben. Text in Bildern ohne "
          + "Textebene findet die Suche nicht."))
      : null;
    showDone(ctx, tool.title, result, [
      h("button", { type: "button", class: "secondary", onclick: () => renderPlacer(ctx, tool, doc, work) }, "Weiter bearbeiten"),
      h("button", { type: "button", class: "secondary", onclick: () => { ctx.dropEntry(); showPlaceTool(ctx, tool); } }, "Anderes PDF"),
    ], report);
  });

  append(root, [
    pages,
    h("aside", { class: "panel", "aria-label": tool.title },
      h("p", { class: "back" }, h("a", { href: "#" }, "Alle Werkzeuge")),
      h("h1", null, tool.title),
      h("p", { class: "lead" }, doc.name, ".pdf"),
      panel,
      h("div", { class: "panel-foot" }, count, error, create,
        redacting && h("p", { class: "hint" }, "Was unter den Balken liegt, wird endgültig entfernt."))),
  ]);
  ctx.view(root);
  showPanel(null);
  showCount();
}
