// Calls to the JSON API. Every changing request carries the CSRF token the
// server handed out with the session.

let csrf = "";

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details || {};
  }
}

async function request(method, url, { json, form } = {}) {
  const headers = { Accept: "application/json" };
  if (method !== "GET") headers["X-CSRF-Token"] = csrf;
  let body;
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(json);
  } else if (form) {
    body = form;
  }
  let response;
  try {
    response = await fetch(url, { method, headers, body, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError(0, "network", "Der Server ist nicht erreichbar.");
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const error = (data && data.error) || {};
    throw new ApiError(response.status, error.code || "http_error",
      error.message || "Die Anfrage ist fehlgeschlagen.", error.details);
  }
  if (data && typeof data.csrf === "string") csrf = data.csrf;
  return data;
}

export const api = {
  session: () => request("GET", "/api/session"),
  end: () => request("POST", "/api/session/end", { json: {} }),
  upload: (file) => {
    const form = new FormData();
    form.append("file", file, file.name);
    return request("POST", "/api/documents", { form });
  },
  document: (id) => request("GET", `/api/documents/${id}`),
  remove: (id) => request("DELETE", `/api/documents/${id}`),
  saveFields: (id, fields) => request("PUT", `/api/documents/${id}/fields`, { json: { fields } }),
  fill: (id, values, flatten) => request("POST", `/api/documents/${id}/fill`, { json: { values, flatten } }),
  pageUrl: (id, number) => `/api/documents/${id}/pages/${number}`,
  job: (tool, files, options = {}) => {
    const form = new FormData();
    for (const file of files) form.append("file", file, file.name);
    for (const [key, value] of Object.entries(options)) form.append(key, value);
    return request("POST", `/api/jobs/${tool}`, { form });
  },
  pagesUpload: (file, purpose = "arrange") => {
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("purpose", purpose);
    return request("POST", "/api/pages", { form });
  },
  place: (id, items, images) => request("POST", `/api/documents/${id}/place`, { json: { items, images } }),
  redact: (id, areas) => request("POST", `/api/documents/${id}/redact`, { json: { areas } }),
  search: (id, text) => request("POST", `/api/documents/${id}/search`, { json: { text } }),
  arrange: (id, pages) => request("POST", `/api/documents/${id}/arrange`, { json: { pages } }),
};
