# pdf-forms: technical overview

pdf-forms is a self-hosted web application that fills in PDF forms and offers a set of other PDF tools. Visitors use it without an account. It runs on one Debian server, makes no network requests of its own, has no telemetry and uses no cloud or AI service. The visitor-facing name is «PDF-Werkzeuge», and the user interface, error messages and legal pages are in Swiss German.

The code is licensed under the GNU Affero General Public License, version 3 or later, because it uses PyMuPDF under the same licence. The German [README](../README.md) is the operating manual. This document describes how the application is built and why.

## What it does

### Form filling

A visitor uploads a PDF. The application finds its fields, shows them as a web form, and returns the filled PDF. The original stays intact: same pages, page sizes, fonts and vector graphics. No page is turned into an image.

Each page is classified on its own:

| Page type | How it is detected | How values are written |
|---|---|---|
| AcroForm (has form widgets) | Widgets are read with PyMuPDF | Through MuPDF's own field functions, the same ones a viewer uses when somebody types into a field. The fields stay editable unless the visitor chooses «Formularfelder einbetten» (flatten). |
| Flat (text and vector graphics, no widgets) | Lines, boxes, table cells, character-box rows and checkboxes are found in a rendering of the page and labelled from the text layer | As real text in Helvetica and as vector marks for checkboxes |
| Scanned (the page is one large image) | Nothing is detected | The visitor draws fields by hand. Values go on top of the image, the image is not changed. |

The flow in the browser has four steps:

1. Choose a PDF.
2. Check the fields («Felder prüfen»). Frames can be moved, resized, deleted and drawn, and the label and type (text, multiline, date, checkbox, choice) can be changed. This step is skipped for PDFs that only have AcroForm fields.
3. Fill in the generated web form, grouped by page in reading order.
4. Download `<name>_ausgefuellt.pdf`.

Typed values stay in the browser until the visitor clicks «PDF erstellen». While someone is typing, the page pings the server every few minutes so that the session does not expire.

### Other tools

| Tool | Engine | Result |
|---|---|---|
| Text und Unterschrift | Text frames (6 to 48 pt Helvetica, real text) and signatures, drawn in the browser or uploaded as JPG/PNG. A light background becomes transparent. | `_ergaenzt.pdf` |
| Schwärzen | Frames drawn by hand or set by a text search. PyMuPDF redaction removes text, image pixels, vector graphics fully underneath, and widgets, annotations and links touching a bar. The result is then checked for leftover characters and saved without earlier revisions. | `_geschwaerzt.pdf` |
| PDF in Word | pdf2docx | `.docx` |
| Office in PDF | LibreOffice (headless) for .docx, .doc, .odt, .rtf, .xlsx, .xls, .ods, .pptx, .ppt, .odp | `.pdf` |
| PDFs zusammenfügen | 2 to 20 PDFs, pages copied unchanged | `_zusammengefuegt.pdf` |
| Seiten bearbeiten | Delete, rotate and reorder pages from thumbnails | `_bearbeitet.pdf` |
| Bilder in PDF | Up to 50 JPG or PNG images, one per page, fitted to A4 or image size. JPEG data is not recompressed. | `.pdf` |
| PDF in Bilder | PNG per page at 150 dpi, longest side at most 4000 px | `_seiten.zip` |
| PDF teilen | By ranges (`1-3, 5, 8-`), single pages or every n pages | `_teile.zip` or `_auszug.pdf` |
| Seitenzahlen | Position, format («3», «Seite 3», «3 von 12», «Seite 3 von 12»), start number, size, skip first page | `_nummeriert.pdf` |
| Wasserzeichen | Grey text up to 60 characters, diagonal or along an edge, three opacity levels | `_wasserzeichen.pdf` |
| Passwort setzen | AES-256 with an open password (4 to 100 characters) and selectable permissions | `_geschuetzt.pdf` |
| Passwort entfernen | Needs the password. Restrictions are only lifted with the owner password. | `_entsperrt.pdf` |
| Metadaten entfernen | Document info, XMP, attachments, JavaScript, thumbnails and earlier revisions. The page lists what was found. | `_bereinigt.pdf` |

Two rules hold across all tools. A page is never rasterized unless the tool exists to make images (PDF in Bilder). Merging, splitting and page operations copy pages as they are.

Each tool checks the PDF permissions it needs before it starts. A PDF that forbids copying is refused by PDF in Word and PDF in Bilder. A PDF that forbids assembling is refused by merge, split and page editing. A PDF that forbids modification is refused by page numbers, watermark, metadata removal, text and signature, and redaction. A PDF with an open password is only accepted by «Passwort entfernen».

## Architecture

```mermaid
flowchart LR
    B[Browser<br/>ES modules, no framework] -->|HTTPS| P[Reverse proxy<br/>Nginx Proxy Manager or Caddy]
    P -->|HTTP, X-Forwarded-*| W[waitress, 8 threads<br/>Flask app]
    W --> S[(Store<br/>memory + work dir)]
    W -->|analysis, fill, preview| M[PyMuPDF in process<br/>PDF_LOCK]
    W -->|conversions, page tools| J[jobs.py]
    J -->|JSON spec on stdin| C[convert.py worker<br/>own process group,<br/>user + net namespace]
    C --> L[LibreOffice<br/>per-job profile]
    C --> D[pdf2docx / PyMuPDF]
```

The server is a single Python process. waitress serves the Flask application with 8 threads. Field analysis and filling run inside the web process under a global lock, because PyMuPDF is not thread safe. At most two analyses run at once. Everything that converts or rewrites a file runs in a separate worker process, at most two at once. Further requests wait for a free slot.

### Python modules

| Module | Responsibility |
|---|---|
| `__main__.py` | Command line: `serve` and `configure`. Sets up logging, temp directory, startup checks and waitress. |
| `config.py` | Configuration from `/etc/pdf-forms/config.json`, including the session signing key. Validates the values on load. |
| `web.py` | Flask app: pages, JSON API, CSRF check, security headers, rate limiter, source archive, sweep thread. |
| `store.py` | Sessions and documents in memory and in the work directory, deletion and the disk sweep. |
| `pdfdoc.py` | Opening, checking, rendering and saving PDFs. Holds `PDF_LOCK`. |
| `analyze.py` | Classifies each page as AcroForm, flat or scanned and collects its fields. |
| `raster.py` | Finds lines and enclosed boxes in a rendered page image with OpenCV. Stroked lines, thin rectangles, dashes, typed underscores and dot leaders all look the same in an image. |
| `layout.py` | Text of a page as phrases with positions. Typed blanks (`____`, `.....`) are returned as fillers. |
| `detect.py` | Turns lines and boxes into fields: checkboxes, radio groups, character-box rows, boxes and table cells, lines with a label, multiline fields. |
| `labels.py` | Assigns labels to fields. Candidates get a score by position, and the assignment is solved as a whole, so that «Ja [ ] Nein [ ]» and «[ ] Ja [ ] Nein» come out right. |
| `model.py` | The field model shared by detection, the web UI and the writer. Coordinates are normalized to the displayed page (0 to 1, origin top left, after `/Rotate`). |
| `acroform.py` | Reads and fills AcroForm widgets. |
| `fill.py` | Validates submitted values and writes them into a copy of the original. |
| `overlay.py` | Writes text and marks on flat and scanned pages. Latin-1 text uses the standard Helvetica. Other characters use the embedded Nimbus Sans from MuPDF, CJK falls back to Droid Sans Fallback. Text on rotated pages is rotated to read upright. |
| `jobs.py` | Starts a conversion worker, passes the job spec over stdin, enforces the timeout and cleans up. |
| `convert.py` | The worker: every conversion and page tool, isolation, LibreOffice handling. |
| `errors.py` | All user-facing error messages, in German with Swiss spelling. |
| `logs.py` | Log formatter that keeps visitor data out of the log. |

### Front end

The front end is plain JavaScript as ES modules, served from `/static`, with no build step and no third-party code.

| File | Content |
|---|---|
| `app.js` | Start page, routing by URL hash (`/#pdf-in-word`), form-filling flow |
| `api.js` | Fetch wrapper that sends the CSRF token and turns error responses into `ApiError` |
| `dom.js` | Small helper for building elements |
| `editor.js` | «Felder prüfen»: drawing and editing field frames |
| `form.js` | The generated web form and its validation |
| `tools.js` | Tool cards, drop zones, option forms, the page editor |
| `placer.js` | «Text und Unterschrift» and «Schwärzen»: page view, frames, signature pad, search |

### HTTP interface

| Method and path | Purpose |
|---|---|
| `GET /` | The application |
| `GET /healthz` | Health check for the installer and monitoring |
| `GET /impressum`, `/datenschutz`, `/nutzungsbedingungen`, `/lizenzen` | Legal pages, filled from the configuration |
| `GET /lizenz.txt` | The AGPL text |
| `GET /quellcode.tar.gz` | Source archive of the running version |
| `GET /api/session` | Creates the CSRF token, reports limits and which tools are available |
| `POST /api/session/end` | «Dateien löschen»: deletes every file of the session |
| `POST /api/documents` | Upload a PDF for form filling |
| `GET /api/documents/<id>` | Analysis state and detected fields |
| `GET /api/documents/<id>/pages/<n>` | Page preview image |
| `PUT /api/documents/<id>/fields` | Save the fields after «Felder prüfen» |
| `POST /api/documents/<id>/fill` | Fill and create the PDF |
| `GET /api/documents/<id>/download` | Download the result |
| `DELETE /api/documents/<id>` | Delete one document |
| `POST /api/jobs/<tool>` | Upload and run one of the conversion tools |
| `POST /api/pages` | Upload a PDF for a page tool (arrange, place, redact) |
| `POST /api/documents/<id>/arrange`, `/place`, `/redact` | Run the page tool |
| `POST /api/documents/<id>/search` | Text search for redaction |

Every non-GET request under `/api/` must carry the CSRF token from the session cookie in the `X-CSRF-Token` header. The token is compared in constant time.

## Data lifecycle

A session exists on the server only after the first upload. A visitor who only looks at the site gets a cookie with the CSRF token and leaves nothing else behind.

Uploaded files, preview images and results live in the work directory (`/var/lib/pdf-forms`), mode 0700, owned by the service user. Each document has its own directory. Files are deleted:

- when the visitor clicks «Dateien löschen», and per file on «Neues PDF», «Weitere Datei» or when switching tools,
- after 60 minutes without activity (`session_minutes`),
- on every start and stop of the service,
- when a session uploads a sixth document, the oldest one goes.

A sweep thread runs every 15 seconds. It deletes expired sessions and also looks at the disk itself: a document directory that no session in memory accounts for is deleted after a grace period of 60 seconds, and a temporary file older than the idle time is deleted as well. Nothing outlives the idle time by more than one sweep, also after an error.

The web process uses `<work dir>/tmp` as its temp directory (`TMPDIR` and `tempfile.tempdir` are set at startup). That directory is emptied on startup.

Form values are sent to the server only with «PDF erstellen». They are written into the result and not stored separately. Passwords for protect and unlock go to the worker over a pipe and never touch a file or the log. A signature arrives as a PNG data URL (at most 10 per request, 2 MB each), is written into the PDF and deleted right after.

IP addresses are held in memory only, to count uploads and results per address for the hourly limit, and are forgotten after an hour.

## Conversion worker

`jobs.py` starts each conversion as `python -E -s -m pdf_forms.convert` and sends the job spec as JSON on stdin. The worker answers with one line of JSON on stdout. A crash or a hostile file takes down the worker, not the web service.

For each run, `jobs.py`:

1. creates a scratch directory `tmp-*` inside the document directory and sets it as `HOME` and `TMPDIR` of the worker,
2. starts the worker in its own session and process group (`start_new_session`),
3. waits at most 300 seconds, then kills the whole process group,
4. deletes the scratch directory in `finally`, whether the worker finished, failed, crashed or was killed.

The worker then isolates itself before it touches the input:

- `unshare(CLONE_NEWUSER | CLONE_NEWNET)` puts it in a network namespace with only a loopback device. Where the kernel does not allow this, the service logs a warning at startup and the installer points to the firewall rules.
- `RLIMIT_CPU` is the timeout plus 30 seconds, `RLIMIT_FSIZE` is 1 GiB, core dumps are off.

### LibreOffice

«Office in PDF» runs LibreOffice inside the worker, so it inherits the namespace, limits and scratch directory. On top of that:

- Each run gets a fresh profile through `-env:UserInstallation=file://…` in a temporary directory under the scratch directory. The profile is deleted after the run.
- The profile is preseeded with `registrymodifications.xcu`: macro security level 3 (very high) with macro execution disabled, untrusted referer links blocked, active content disabled, link updates in Writer (0) and Calc (1) set to «never», file locking and the update check off.
- LibreOffice gets 80 % of the job timeout (240 of 300 seconds). After that, the worker kills every other process in its process group, so `soffice.bin` and its helpers go too, and reports a timeout.
- The file content must match the extension before LibreOffice sees it: the RTF header, the OLE header for .doc, .xls and .ppt, the main part inside the ZIP for OOXML, and the `mimetype` entry for ODF.

A test converts an ODT file with a section linked to another file on the server and checks that the linked content does not end up in the PDF.

## Limits

| Limit | Value | Where |
|---|---|---|
| Upload size per operation | 50 MB (`max_upload_mb`), all files of one operation together | Flask `MAX_CONTENT_LENGTH`, waitress body limit |
| Pages per document | 100 (`max_pages`) | Checked on upload and in the worker |
| Uploads and results per IP address and hour | 60 (`limit_per_hour`) | In-memory rate limiter |
| Documents on the server for all visitors | 30 (`max_documents`) | Store |
| Documents per session | 5, the sixth replaces the oldest | Store |
| Free disk space for new uploads | 512 MB | Store |
| Parallel analyses / conversions | 2 / 2 | Semaphores in `web.py` |
| Conversion timeout | 300 s, LibreOffice 240 s | `jobs.py` |
| Items per text/signature or redaction request | 300 | `convert.py` |
| Service memory, tasks, CPU | 1200 MB hard (900 MB soft), 256 tasks, 200 % CPU | systemd unit |

## Web security

Every response carries these headers:

```
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:;
                         connect-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: no-referrer
X-Robots-Tag: noindex, nofollow
Cross-Origin-Opener-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
Strict-Transport-Security: max-age=31536000   (with https = true)
Cache-Control: no-store                       (API and start page)
```

There is no inline script and no inline style, so the CSP needs no `unsafe-inline` and no nonces.

The session cookie `pdf_forms` is signed, `HttpOnly`, `SameSite=Lax`, `Secure` with `https = true`, and expires after 60 minutes without activity. It holds a random session id and the CSRF token.

Proxy headers are handled by waitress, not by the application. Only requests from `trusted_proxy` may set `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host`, and only `trusted_proxy_count` hops are trusted. Untrusted proxy headers are removed. With a wrong count, a visitor could choose the address the rate limiter sees, so the count must match the real chain: 1 for one reverse proxy, 2 for Cloudflare in front of it.

Uploads are identified by content, not by name. PDFs are opened and checked with PyMuPDF, Office files are checked against their extension, images by their header. Download names are derived from the upload name and normalized.

## Logging

The application log goes to the systemd journal. It never contains file names, form values or IP addresses. `logs.PrivateFormatter` applies two rules to every line, including lines from libraries:

- Exceptions are logged with their traceback and type, but without the message («Meldung ausgeblendet»), because a message can quote a path or a piece of a document.
- Anything that parses as an IPv4 or IPv6 address is replaced with `[Adresse]`.

When a worker fails, `jobs.py` logs only the exception class name, and only if it looks like one. Otherwise it logs «unbekannt».

## Legal pages and AGPL compliance

The site ships four pages, linked in the footer. Their texts are templates filled from the configuration (operator name, e-mail, optional address, retention periods, limits):

- `/impressum` names the operator.
- `/datenschutz` covers what is processed, deletion, the IP address counter, the reverse proxy logs with their retention (`proxy_log_days`, default 14 days), the single cookie, the legal bases under the GDPR for EU and EEA visitors, and the rights of data subjects including the Swiss FDPIC. With `cloudflare = true`, a section on Cloudflare appears. It states that Cloudflare is certified under the Swiss-U.S. and EU-U.S. Data Privacy Framework and uses standard contractual clauses for transfers to other third countries.
- `/nutzungsbedingungen` holds the terms of use.
- `/lizenzen` lists every third-party component with version, licence and source, and names the installed commit.

The texts are written for a free service run from Switzerland that also reaches visitors from the EU. They are not legal advice.

Under the AGPL, users of a network service must be able to get the source of the running version. `/quellcode.tar.gz` is built once at startup from the files the service actually runs from (`/opt/pdf-forms/app`): code, templates, static files, deploy scripts, tests, README, licence and `REVISION`. The installer writes `REVISION` from `git rev-parse HEAD` and adds «(geändert)» when the working tree has local changes. Every deploy restarts the service, so the archive always matches the deployed version. `/lizenz.txt` serves the licence text.

## Deployment

The target is Debian 13 with systemd, typically an unprivileged Proxmox LXC container with 1 GB of RAM. The installation takes about 900 MB, 500 MB of it for LibreOffice and fonts. The service needs about 55 MB idle, and a conversion takes 200 to 500 MB for a short time.

### Installer

`deploy/install.sh`, run as root:

1. Installs Python, LibreOffice (Writer, Calc, Impress, headless) and metric-compatible fonts (Liberation, Carlito, Caladea, DejaVu). With `--domain`, it also installs Caddy as a reverse proxy with Let's Encrypt.
2. Creates the system user `pdf-forms`.
3. Copies the application to `/opt/pdf-forms/app`, writes `REVISION`, and installs the Python packages into `/opt/pdf-forms/venv`.
4. Writes `/etc/pdf-forms/config.json` (readable only by root and the service) and creates the work directory.
5. Installs the systemd unit and its drop-ins, starts the service and checks `/healthz`.
6. Reports whether the sandbox and the network lock are active.

On an update (`git pull && bash deploy/install.sh`), the settings are kept and the restart deletes all sessions and files.

### systemd unit

The base unit `deploy/pdf-forms.service` only uses directives that work without a mount namespace, because an unprivileged LXC container without nesting cannot create one and the service would not start:

- `User=pdf-forms`, `NoNewPrivileges=yes`, empty `CapabilityBoundingSet` and `AmbientCapabilities`
- `LockPersonality`, `RestrictRealtime`, `RestrictSUIDSGID`, `RemoveIPC`, `SystemCallArchitectures=native`
- `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, `RestrictNamespaces=user net` (the worker needs exactly these two)
- `MemoryHigh=900M`, `MemoryMax=1200M`, `TasksMax=256`, `CPUQuota=200%`
- `KillMode=control-group`, `UMask=0077`

Two drop-ins in `/etc/systemd/system/pdf-forms.service.d/` add more where the host allows it:

| Drop-in | Content | Installed when |
|---|---|---|
| `10-sandbox.conf` | `PrivateTmp`, `ProtectSystem=strict` with the work directory as the only writable path, `ProtectHome`, `PrivateDevices`, `ProtectKernelTunables`, `ProtectKernelModules`, `ProtectKernelLogs`, `ProtectControlGroups` | A `systemd-run` probe with these options succeeds. In LXC this needs the «nesting» feature (`pct set <id> --features nesting=1`). |
| `20-network.conf` | `IPAddressDeny=any`, `IPAddressAllow=localhost`, the proxy address and a specific listen address | A reverse proxy is configured or the service listens on loopback. The installer then sends a UDP probe with and without the lock and reports whether the kernel enforces it. |

### Network egress

The goal is that a crafted document cannot reach the LAN or the internet (SSRF). There are three layers:

1. The conversion worker runs in its own network namespace without connectivity.
2. `20-network.conf` limits the whole service to localhost and the proxy, where cgroup BPF works.
3. `deploy/pdf-forms.nft` rejects every outgoing connection of the `pdf-forms` user except replies on established connections and loopback traffic. Inbound requests from the proxy keep working, and other programs in the container are not affected.

In an unprivileged LXC container the BPF lock usually has no effect, so the nftables rules are the second layer there. They are installed to `/etc/nftables.d/` and included from `/etc/nftables.conf`. To check them, run a connection attempt as `pdf-forms` and look at the counter of the reject rule in `nft list chain inet pdf_forms output`. A connection refused alone proves nothing, because a closed port on a real host gives the same error.

### Reverse proxy

The application speaks plain HTTP on port 8000. TLS ends at the reverse proxy, which must set `X-Forwarded-For` and `X-Forwarded-Proto` and allow request bodies up to 51 MB. With an external proxy, the operator sets `pdf-forms configure --https yes --trusted-proxy <proxy address>`.

The privacy policy promises that the proxy deletes its logs after `proxy_log_days` days. The proxy is outside this repository, so `deploy/proxy-logrotate.conf` is a template for Nginx Proxy Manager: daily rotation, 13 rotated files, `maxage 14`, `copytruncate`, covering access and error logs. It replaces NPM's own logrotate file, which keeps logs for several weeks by default.

Container backups can contain PDFs that were in progress during the backup. The privacy policy does not mention backups, so the work directory belongs outside them.

## Configuration

`/etc/pdf-forms/config.json`:

| Key | Default | Meaning |
|---|---|---|
| `secret_key` | generated | Signs session cookies. Never commit or log it. |
| `work_dir` | `/var/lib/pdf-forms` | Uploads, previews, results, temp files |
| `host`, `port` | `0.0.0.0`, `8000` (`127.0.0.1` with Caddy) | Listen address |
| `https` | `false` | Secure cookies and HSTS |
| `trusted_proxy` | empty | Address of the reverse proxy |
| `trusted_proxy_count` | `1` | Trusted proxy hops, 1 to 5 |
| `max_upload_mb` | `50` | Largest upload per operation |
| `max_pages` | `100` | Largest page count |
| `session_minutes` | `60` | Idle time before a session and its files are deleted |
| `limit_per_hour` | `60` | Uploads and results per IP address and hour |
| `max_documents` | `30` | Documents on the server for all visitors together |
| `operator_name`, `operator_email` | empty | Required. The service refuses to start without them. |
| `operator_address` | empty | Optional postal address |
| `cloudflare` | `false` | Adds the Cloudflare section to the privacy policy |
| `proxy_log_days` | `14` | Proxy log retention stated in the privacy policy, 1 to 365 |

`pdf-forms configure` sets most of these values and prints the current settings except the key. Changes apply after `systemctl restart pdf-forms`.

## Tests and CI

The suite has about 230 tests with pytest. It covers:

- AcroForm reading and filling, field detection on flat and scanned fixtures against a ground truth (`tests/fixtures/flat_truth.json`), label assignment, the field model and the text overlay
- every conversion and page tool, including permissions, passwords, redaction leftovers and the rule that no page is rasterized
- the web API, CSRF, limits, headers, legal pages and the source archive
- cleanup: the wipe at startup, the sweep of orphaned directories and temp files, LibreOffice timeout, worker timeout, a crashing worker and a failing conversion, each leaving no files behind, using a fake `soffice` on `PATH`
- that a section linked to another file on the server does not end up in the PDF (needs LibreOffice)
- that the application log contains no file names and no IP addresses, and that exception messages are hidden
- the installer and unit: hardening directives, drop-in probes, `REVISION`, nftables syntax (needs `nft`)
- Swiss spelling (ss, never the sharp s) in every text file

GitHub Actions runs pytest on Python 3.12 and 3.13 with LibreOffice installed, plus shellcheck on the installer, on every push to `main` and every pull request.

## Known limits

- Field detection on flat pages uses fixed rules and will not get every form right, which is why «Felder prüfen» comes first. Areas that are only shaded, without a frame, are not detected.
- There is no OCR. On scanned pages, fields are drawn by hand and redaction search finds nothing.
- Pure XFA forms are refused.
- JavaScript in PDFs does not run, so calculated fields update only in a PDF viewer.
- Values are written in black Helvetica, at most 11 pt and shrunk down to 5 pt to fit.
- An inserted signature is an image, not a qualified electronic signature.
- PDF in Word approximates complex layouts. Office in PDF substitutes missing fonts.
- The interface is built for screens at least 1280 px wide.
- Output is verified with MuPDF. It has not been tested with Adobe Acrobat.

## Repository layout

```
pdf_forms/              application package
  templates/            Jinja templates for the app and the legal pages
  static/               CSS, JavaScript modules, favicon, sample PDFs
deploy/
  install.sh            installer and updater
  pdf-forms.service     systemd unit
  pdf-forms-sandbox.conf  mount-namespace hardening drop-in
  pdf-forms.nft         nftables egress rules for the service user
  proxy-logrotate.conf  log retention template for Nginx Proxy Manager
scripts/                sample PDF generator
tests/                  pytest suite and fixtures
docs/overview.md        this document
README.md               operating manual (German)
LICENSE                 GNU AGPL 3.0
```
