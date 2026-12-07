// The application shell: session, upload, and the walk through the steps.

import { api, ApiError } from "./api.js";
import { clear, h } from "./dom.js";
import { renderEditor } from "./editor.js";
import { renderForm, usable } from "./form.js";

const app = document.getElementById("app");
const stepsEl = document.getElementById("steps");
const sessionEl = document.getElementById("session");
const fileNameEl = document.getElementById("file-name");
const endButton = document.getElementById("end-session");
const EXPIRED = "Die Sitzung ist abgelaufen, die Dateien wurden gelöscht. Bitte laden Sie das PDF erneut hoch.";

const state = {
  limits: { upload_mb: 50, pages: 100, minutes: 60 },
  doc: null,
  values: {},
  result: null,
  // files of this session still on the server, e.g. after a reload
  stored: 0,
};

function setStep(step) {
  const order = ["start", "review", "fill", "done"];
  const current = order.indexOf(step);
  for (const item of stepsEl.children) {
    const index = order.indexOf(item.dataset.step);
    item.classList.toggle("current", index === current);
    item.classList.toggle("passed", index < current);
    if (index === current) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  }
}

function chrome(visible) {
  stepsEl.hidden = !visible;
  sessionEl.hidden = !visible;
  fileNameEl.textContent = visible && state.doc ? state.doc.name : "";
  endButton.hidden = !state.doc;
}

function view(...children) {
  clear(app).append(...children.filter(Boolean));
  window.scrollTo(0, 0);
}

// Runs an action and turns failures into something the user can read.
async function attempt(action, onError) {
  try {
    return await action();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401 && error.code === "session_expired") {
      // A fresh token for the next upload; the old one went with the cookie.
      await api.session().catch(() => null);
      state.stored = 0;
      showStart(EXPIRED);
      return undefined;
    }
    const message = error instanceof ApiError ? error.message : "Es ist ein unerwarteter Fehler aufgetreten.";
    if (!(error instanceof ApiError)) console.error(error);
    onError(message, error);
    return undefined;
  }
}

// ------------------------------------------------------------------ start

function showStart(message, notice) {
  state.doc = null;
  state.values = {};
  state.result = null;
  chrome(true);
  setStep("start");
  const error = h("p", { class: "error", role: "alert" }, message || "");
  const picker = h("input", { type: "file", id: "file", accept: "application/pdf,.pdf", class: "visually-hidden" });
  const zone = h("div", { class: "dropzone" },
    h("p", { class: "big" }, "PDF hierher ziehen"),
    h("p", null, "oder"),
    h("label", { for: "file", class: "button primary" }, "Datei auswählen"),
    picker);

  const take = (files) => {
    error.textContent = "";
    if (!files || !files.length) return;
    if (files.length > 1) {
      error.textContent = "Bitte nur eine Datei auswählen.";
      return;
    }
    const file = files[0];
    if (file.size > state.limits.upload_mb * 1024 * 1024) {
      error.textContent = `Die Datei ist zu gross. Erlaubt sind höchstens ${state.limits.upload_mb} MB.`;
      return;
    }
    upload(file);
  };
  picker.addEventListener("change", () => take(picker.files));
  for (const type of ["dragenter", "dragover"]) {
    zone.addEventListener(type, (ev) => { ev.preventDefault(); zone.classList.add("over"); });
  }
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (ev) => {
    ev.preventDefault();
    zone.classList.remove("over");
    take(ev.dataTransfer ? ev.dataTransfer.files : null);
  });

  const stored = state.stored > 0 && h("p", { class: "notice" },
    state.stored === 1 ? "Von Ihrer Sitzung liegt noch eine Datei auf dem Server. "
      : `Von Ihrer Sitzung liegen noch ${state.stored} Dateien auf dem Server. `,
    h("button", { type: "button", class: "link", onclick: endSession }, "Jetzt löschen"));
  const legal = (href, text) => h("a", { href, target: "_blank", rel: "noopener" }, text);

  view(h("section", { class: "card" },
    h("h1", null, "PDF wählen"),
    h("p", { class: "lead" }, "Laden Sie ein PDF-Formular hoch. Die Felder werden erkannt und als Webformular angezeigt. ",
      "Am Ende erhalten Sie das ausgefüllte PDF zurück. Die Nutzung ist kostenlos."),
    notice && h("p", { class: "notice" }, notice),
    stored,
    zone, error,
    h("p", { class: "hint" },
      `Ein PDF, höchstens ${state.limits.upload_mb} MB und ${state.limits.pages} Seiten. `,
      "Die Datei wird nur auf diesem Server verarbeitet und mit «Dateien löschen» oder spätestens ",
      `${state.limits.minutes} Minuten nach Ihrer letzten Aktivität gelöscht. `,
      "Mit dem Hochladen akzeptieren Sie die ", legal("/nutzungsbedingungen", "Nutzungsbedingungen"), ". ",
      "Wie Ihre Daten bearbeitet werden, steht in der ", legal("/datenschutz", "Datenschutzerklärung"), "."),
    h("p", { class: "hint" }, "Zum Ausprobieren: ",
      h("a", { href: "/static/beispiele/beispiel-mit-formularfeldern.pdf", download: "" }, "Beispiel mit Formularfeldern"),
      ", ",
      h("a", { href: "/static/beispiele/beispiel-ohne-formularfelder.pdf", download: "" }, "Beispiel ohne Formularfelder"),
      ".")));
}

// A file dropped next to the drop zone must not make the browser leave the page.
window.addEventListener("dragover", (ev) => ev.preventDefault());
window.addEventListener("drop", (ev) => ev.preventDefault());

async function upload(file) {
  const status = h("p", { class: "status", role: "status" }, "Die Datei wird hochgeladen …");
  const bar = h("progress", { max: 1 });
  view(h("section", { class: "card" }, h("h1", null, "PDF wird untersucht"), h("p", { class: "lead" }, file.name), bar, status));
  const fail = (message) => showStart(message);

  let doc = await attempt(() => api.upload(file), fail);
  while (doc && doc.state === "analyzing") {
    const { done, total } = doc.progress;
    if (total) {
      bar.max = total;
      bar.value = done;
      status.textContent = `Felder werden gesucht: Seite ${Math.min(done + 1, total)} von ${total}`;
    }
    await new Promise((resolve) => setTimeout(resolve, 400));
    const id = doc.id;
    doc = await attempt(() => api.document(id), fail);
  }
  if (!doc) return;
  if (doc.state === "error") {
    const message = doc.error ? doc.error.message : "Das PDF konnte nicht verarbeitet werden.";
    await attempt(() => api.remove(doc.id), () => {});
    showStart(message);
    return;
  }
  state.doc = doc;
  state.values = { ...doc.initial };
  // Fields that were detected have to be checked first. Real form fields do not.
  if (doc.needs_review) showReview();
  else showFill();
}

// ----------------------------------------------------------------- review

function showReview() {
  chrome(true);
  setStep("review");
  const doc = state.doc;
  const root = h("div", null);
  renderEditor(root, doc, {
    onSave: async (fields, showError) => {
      const result = await attempt(() => api.saveFields(doc.id, fields), showError);
      if (!result) return;
      doc.fields = result.fields;
      if (doc.fields.length) delete doc.notice;
      showFill();
    },
  });
  view(root);
}

// ------------------------------------------------------------------- fill

function showFill() {
  state.result = null;
  chrome(true);
  setStep("fill");
  const doc = state.doc;
  const root = h("div", null);
  if (doc.notice && !doc.fields.some(usable)) root.append(h("p", { class: "notice" }, doc.notice));
  renderForm(root, doc, state.values, {
    onReview: showReview,
    onSubmit: async (flatten, showErrors) => {
      const result = await attempt(() => api.fill(doc.id, state.values, flatten), (message, error) => {
        const problems = error instanceof ApiError && error.details.fields ? error.details.fields : {};
        showErrors(problems, message);
      });
      if (result) {
        state.result = result;
        showDone();
      }
    },
  });
  view(root);
}

// ------------------------------------------------------------------- done

function showDone() {
  chrome(true);
  setStep("done");
  const { name, url } = state.result;
  const link = h("a", { class: "button primary", href: url, download: name }, "Herunterladen");
  view(h("section", { class: "card" },
    h("h1", null, "Das PDF ist fertig"),
    h("p", { class: "lead" }, "Der Download startet automatisch. Falls nicht, laden Sie die Datei hier herunter."),
    h("p", { class: "file-result" }, name),
    h("div", { class: "buttons" },
      link,
      h("button", { type: "button", class: "secondary", onclick: showFill }, "Zurück zum Formular"),
      h("button", { type: "button", class: "secondary", onclick: () => startOver() }, "Neues PDF"))));
  link.click();
}

async function startOver() {
  const doc = state.doc;
  if (doc) await attempt(() => api.remove(doc.id), () => {});
  showStart();
}

// ----------------------------------------------------------------- session

// Typing and drawing happen in the browser alone. The server hears about it
// every few minutes, so that a session does not expire under somebody at work.
const PING_EVERY = 2 * 60 * 1000;
let lastPing = Date.now();

async function keepAlive() {
  if (!state.doc || Date.now() - lastPing < PING_EVERY) return;
  lastPing = Date.now();
  const session = await api.session().catch(() => null);
  if (session && session.expired && state.doc) showStart(EXPIRED);
}
for (const type of ["input", "keydown", "pointerdown"]) {
  document.addEventListener(type, keepAlive, { capture: true, passive: true });
}

// The entries exist only in this page. Ask before a reload or the back
// button throws them away. Once the PDF is created there is nothing to lose.
window.addEventListener("beforeunload", (ev) => {
  if (!state.doc || state.result) return;
  ev.preventDefault();
  ev.returnValue = "";
});

// Deletes every file of this session on the server.
async function endSession() {
  const ended = await attempt(() => api.end(), (message) => showStart(message));
  if (!ended) return;
  state.stored = 0;
  showStart("", "Ihre Dateien wurden auf dem Server gelöscht.");
}
endButton.addEventListener("click", endSession);

(async function start() {
  const session = await attempt(() => api.session(), (message) => {
    chrome(false);
    view(h("section", { class: "card narrow" }, h("h1", null, "Keine Verbindung"), h("p", { class: "error" }, message)));
  });
  if (!session) return;
  state.limits = session.limits;
  state.stored = session.documents || 0;
  showStart();
})();
