"""Command line: python -m pdf_forms serve | set-password | configure"""

from __future__ import annotations

import argparse
import getpass
import logging
import signal
import sys

from . import __version__, config as configuration


def _serve(args) -> int:
    try:
        config = configuration.load(args.config)
    except (ValueError, OSError) as exc:
        print(f"Die Konfiguration kann nicht gelesen werden: {exc}", file=sys.stderr)
        return 2
    if not config.ready:
        print("Es ist noch kein Passwort gesetzt. Bitte zuerst «python -m pdf_forms set-password» ausführen.",
              file=sys.stderr)
        return 2
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from waitress import serve

    from .web import create_app

    app = create_app(config)
    state = app.extensions["pdf_forms"]

    def terminate(_signum, _frame):
        # Unwind through serve() so that the uploaded files are deleted.
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    options: dict = {"host": config.host, "port": config.port, "threads": 8, "ident": None,
                     "max_request_body_size": config.max_upload_mb * 1024 * 1024 + 1024 * 1024}
    if config.trusted_proxy:
        options.update(
            trusted_proxy=config.trusted_proxy,
            trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"},
            clear_untrusted_proxy_headers=True,
        )
    logging.getLogger("pdf_forms").info("pdf-forms %s, Arbeitsordner %s", __version__, state["store"].work_dir)
    try:
        serve(app, **options)
    except KeyboardInterrupt:
        pass
    finally:
        state["stop"].set()
        state["store"].clear()
    return 0


def _set_password(args) -> int:
    if sys.stdin.isatty():
        password = getpass.getpass("Neues Passwort: ")
        if password != getpass.getpass("Passwort wiederholen: "):
            print("Die beiden Eingaben stimmen nicht überein.", file=sys.stderr)
            return 1
    else:
        password = sys.stdin.readline().rstrip("\r\n")
    try:
        path = configuration.set_password(password, args.config)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Passwort gespeichert in {path}.")
    return 0


def _configure(args) -> int:
    """Change settings in the configuration file and print the result. The
    password hash and the cookie key are never printed."""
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
    }
    changes = {name: value for name, value in changes.items() if value is not None}
    if "port" in changes and not 1 <= changes["port"] <= 65535:
        print("Der Port muss zwischen 1 und 65535 liegen.", file=sys.stderr)
        return 1
    if changes:
        for name, value in changes.items():
            setattr(config, name, value)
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
    print(f"password={'yes' if config.ready else 'no'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pdf_forms", description="PDF-Formulare im Browser ausfüllen.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Webserver starten")
    serve.add_argument("--config", help="Pfad zur Konfigurationsdatei (Standard: config.json oder $PDF_FORMS_CONFIG)")
    serve.add_argument("--host", help="Adresse, an die der Server gebunden wird")
    serve.add_argument("--port", type=int, help="Port des Servers")
    serve.set_defaults(run=_serve)
    password = sub.add_parser("set-password", help="Anmeldepasswort setzen")
    password.add_argument("--config", help="Pfad zur Konfigurationsdatei")
    password.set_defaults(run=_set_password)
    configure = sub.add_parser("configure", help="Einstellungen anzeigen und ändern")
    configure.add_argument("--config", help="Pfad zur Konfigurationsdatei")
    configure.add_argument("--work-dir", help="Ordner für hochgeladene und erzeugte PDFs")
    configure.add_argument("--host", help="Adresse, an die der Server gebunden wird")
    configure.add_argument("--port", type=int, help="Port des Servers")
    configure.add_argument("--https", choices=("yes", "no"),
                           help="yes, wenn die Seite über HTTPS erreicht wird (Cookies nur über HTTPS)")
    configure.add_argument("--trusted-proxy", help="Adresse des Reverse Proxy, leer für keinen")
    configure.set_defaults(run=_configure)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
