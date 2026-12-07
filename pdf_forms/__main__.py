"""Command line: python -m pdf_forms serve | configure"""

from __future__ import annotations

import argparse
import logging
import os
import re
import signal
import sys
import tempfile

from . import __version__, config as configuration

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _serve(args) -> int:
    try:
        config = configuration.load(args.config)
    except (ValueError, OSError) as exc:
        print(f"Die Konfiguration kann nicht gelesen werden: {exc}", file=sys.stderr)
        return 2
    if not config.ready:
        print("Es fehlen Angaben in der Konfiguration: " + ", ".join(config.missing) + ". "
              "Sie werden mit «python -m pdf_forms configure» gesetzt, siehe «configure --help».", file=sys.stderr)
        return 2
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port

    from . import logs
    logs.setup()
    from waitress import serve

    from . import convert, web

    app = web.create_app(config)
    state = app.extensions["pdf_forms"]
    log = logging.getLogger("pdf_forms")
    # Temporary files of the web process, such as large uploads waitress
    # buffers, go into the work directory, which is emptied at every start.
    tmp = str(state["store"].tmp_dir)
    os.environ["TMPDIR"] = tmp
    tempfile.tempdir = tmp
    # The archive /quellcode.tar.gz offers is built now, from the files this
    # process was started from, so it matches the running code.
    web.source_archive()
    if convert.isolation_works():
        log.info("Umwandlungen laufen ohne Netzwerkzugang (eigener Namespace)")
    else:
        log.warning("Der Kernel erlaubt keinen eigenen Netzwerk-Namespace für Umwandlungen. "
                    "Ausgehende Verbindungen bitte per Firewall sperren (siehe README).")

    def terminate(_signum, _frame):
        # Unwind through serve() so that the uploaded files are deleted.
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    options: dict = {"host": config.host, "port": config.port, "threads": 8, "ident": None,
                     "max_request_body_size": config.max_upload_mb * 1024 * 1024 + 1024 * 1024}
    if config.trusted_proxy:
        options.update(
            trusted_proxy=config.trusted_proxy,
            trusted_proxy_count=config.trusted_proxy_count,
            trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"},
            clear_untrusted_proxy_headers=True,
        )
    log.info("pdf-forms %s (%s), Arbeitsordner %s", __version__, web.source_revision() or "Revision unbekannt",
             state["store"].work_dir)
    try:
        serve(app, **options)
    except KeyboardInterrupt:
        pass
    finally:
        state["stop"].set()
        state["store"].clear()
    return 0


def _configure(args) -> int:
    """Change settings in the configuration file and print the result. The
    cookie key is created when the file is first written and never printed."""
    try:
        config = configuration.load(args.config)
    except (ValueError, OSError) as exc:
        print(f"Die Konfiguration kann nicht gelesen werden: {exc}", file=sys.stderr)
        return 2
    changes = {
        "work_dir": args.work_dir,
        "host": args.host,
        "port": args.port,
        "https": None if args.https is None else args.https == "yes",
        "trusted_proxy": args.trusted_proxy,
        "trusted_proxy_count": args.trusted_proxy_count,
        "operator_name": None if args.operator_name is None else " ".join(args.operator_name.split()),
        "operator_address": None if args.operator_address is None else " ".join(args.operator_address.split()),
        "operator_email": None if args.operator_email is None else args.operator_email.strip(),
        "cloudflare": None if args.cloudflare is None else args.cloudflare == "yes",
        "proxy_log_days": args.proxy_log_days,
    }
    changes = {name: value for name, value in changes.items() if value is not None}
    if "port" in changes and not 1 <= changes["port"] <= 65535:
        print("Der Port muss zwischen 1 und 65535 liegen.", file=sys.stderr)
        return 1
    if "proxy_log_days" in changes and not 1 <= changes["proxy_log_days"] <= 365:
        print("--proxy-log-days muss zwischen 1 und 365 liegen.", file=sys.stderr)
        return 1
    if "trusted_proxy_count" in changes and not 1 <= changes["trusted_proxy_count"] <= 5:
        print("--trusted-proxy-count muss zwischen 1 und 5 liegen.", file=sys.stderr)
        return 1
    email = changes.get("operator_email")
    if email is not None and not _EMAIL.match(email):
        print(f"«{email}» ist keine gültige E-Mail-Adresse.", file=sys.stderr)
        return 1
    for name in ("operator_name",):
        if changes.get(name) == "":
            print(f"{name} darf nicht leer sein.", file=sys.stderr)
            return 1
    if changes:
        for name, value in changes.items():
            setattr(config, name, value)
        configuration.ensure_secret_key(config)
        try:
            configuration.save(config, args.config)
        except OSError as exc:
            print(f"Die Konfiguration kann nicht geschrieben werden: {exc}", file=sys.stderr)
            return 1
    print(f"work_dir={config.work_dir}")
    print(f"host={config.host}")
    print(f"port={config.port}")
    print(f"https={'yes' if config.https else 'no'}")
    print(f"trusted_proxy={config.trusted_proxy}")
    print(f"trusted_proxy_count={config.trusted_proxy_count}")
    print(f"operator_name={config.operator_name}")
    print(f"operator_address={config.operator_address}")
    print(f"operator_email={config.operator_email}")
    print(f"cloudflare={'yes' if config.cloudflare else 'no'}")
    print(f"proxy_log_days={config.proxy_log_days}")
    print(f"ready={'yes' if config.ready else 'no'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pdf_forms", description="PDF-Formulare ausfüllen und PDFs umwandeln.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Webserver starten")
    serve.add_argument("--config", help="Pfad zur Konfigurationsdatei (Standard: config.json oder $PDF_FORMS_CONFIG)")
    serve.add_argument("--host", help="Adresse, an die der Server gebunden wird")
    serve.add_argument("--port", type=int, help="Port des Servers")
    serve.set_defaults(run=_serve)
    configure = sub.add_parser("configure", help="Einstellungen anzeigen und ändern")
    configure.add_argument("--config", help="Pfad zur Konfigurationsdatei")
    configure.add_argument("--work-dir", help="Ordner für hochgeladene und erzeugte PDFs")
    configure.add_argument("--host", help="Adresse, an die der Server gebunden wird")
    configure.add_argument("--port", type=int, help="Port des Servers")
    configure.add_argument("--https", choices=("yes", "no"),
                           help="yes, wenn die Seite über HTTPS erreicht wird (Cookies nur über HTTPS)")
    configure.add_argument("--trusted-proxy", help="Adresse des Reverse Proxy, leer für keinen")
    configure.add_argument("--trusted-proxy-count", type=int,
                           help="Anzahl Proxys hintereinander, 2 für Cloudflare vor dem eigenen Reverse Proxy")
    configure.add_argument("--operator-name", help="Name des Betreibers für Impressum und Datenschutzerklärung")
    configure.add_argument("--operator-address", help="Postadresse des Betreibers, freiwillig, leer zum Entfernen")
    configure.add_argument("--operator-email", help="E-Mail-Adresse für Anfragen")
    configure.add_argument("--cloudflare", choices=("yes", "no"),
                           help="yes, wenn die Seite über Cloudflare erreicht wird (steht dann in der Datenschutzerklärung)")
    configure.add_argument("--proxy-log-days", type=int,
                           help="Tage, nach denen der Reverse Proxy seine Zugriffsprotokolle löscht "
                                "(steht in der Datenschutzerklärung, Standard 14)")
    configure.set_defaults(run=_configure)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
