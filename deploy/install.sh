#!/usr/bin/env bash
# Installiert oder aktualisiert PDF-Formulare auf Debian 13, auch in einem
# LXC-Container. Als root aus dem geklonten Repository aufrufen:
#
#   deploy/install.sh [--domain DOMAIN]
#
# Das Skript darf beliebig oft laufen. Beim ersten Mal fragt es nach Name,
# E-Mail und, freiwillig, Postadresse des Betreibers für Impressum und
# Datenschutzerklärung.
# Danach aktualisiert es nur noch das Programm und lässt die Einstellungen
# stehen.
#
# Ohne Rückfragen: PDF_FORMS_OPERATOR_NAME und PDF_FORMS_OPERATOR_EMAIL (bei
# Bedarf auch PDF_FORMS_OPERATOR_ADDRESS und PDF_FORMS_DOMAIN) als
# Umgebungsvariablen mitgeben.

set -euo pipefail
umask 022

APP_USER=pdf-forms
PREFIX=/opt/pdf-forms
APP_DIR=$PREFIX/app
VENV=$PREFIX/venv
CONFIG_DIR=/etc/pdf-forms
CONFIG=$CONFIG_DIR/config.json
WORK_DIR=/var/lib/pdf-forms
UNIT=/etc/systemd/system/pdf-forms.service
WRAPPER=/usr/local/bin/pdf-forms
CADDYFILE=/etc/caddy/Caddyfile
CADDY_MARK="# Verwaltet von pdf-forms (deploy/install.sh)"
PORT=8000
SOURCE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

say() { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
die() {
    printf 'Fehler: %s\n' "$*" >&2
    exit 1
}

# Führt einen Befehl aus und zeigt seine Ausgabe nur, wenn er scheitert.
quiet() {
    local log
    log=$(mktemp)
    if "$@" >"$log" 2>&1; then
        rm -f "$log"
        return 0
    fi
    cat "$log" >&2
    rm -f "$log"
    return 1
}

usage() {
    cat <<EOF
Aufruf: deploy/install.sh [--domain DOMAIN]

  --domain DOMAIN   richtet Caddy als Reverse Proxy mit HTTPS für DOMAIN ein.
                    DOMAIN muss auf diesen Server zeigen, und die Ports 80 und
                    443 müssen aus dem Internet erreichbar sein.
  -h, --help        zeigt diese Hilfe.

Ohne --domain lauscht die Anwendung auf Port $PORT ohne HTTPS, gedacht für
einen eigenen Reverse Proxy oder ein vertrauenswürdiges Netz.
EOF
}

valid_domain() {
    [[ $1 =~ ^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$ ]]
}

app() {
    (cd "$APP_DIR" && "$VENV/bin/python" -m pdf_forms "$@")
}

setting() {
    printf '%s\n' "$SETTINGS" | sed -n "s/^$1=//p"
}

valid_email() {
    [[ $1 =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]]
}

# Liest einen Eintrag aus der bestehenden Konfiguration, leer wenn er fehlt.
config_value() {
    [ -f "$CONFIG" ] || return 0
    python3 -c 'import json, sys
value = json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2], "")
print(value if isinstance(value, str) else "")' "$CONFIG" "$1" 2>/dev/null || true
}

ask_operator() {
    say "Impressum und Datenschutzerklärung nennen den Betreiber der Seite mit Name und E-Mail,"
    say "auf Wunsch auch mit Postadresse. Die Angaben erscheinen öffentlich auf der Webseite."
    while [ -z "$OPERATOR_NAME" ]; do
        IFS= read -r -p "Name: " OPERATOR_NAME
    done
    while ! valid_email "$OPERATOR_EMAIL"; do
        IFS= read -r -p "E-Mail: " OPERATOR_EMAIL
    done
    if [ -z "$OPERATOR_ADDRESS" ]; then
        IFS= read -r -p "Postadresse (freiwillig, Enter für keine): " OPERATOR_ADDRESS
    fi
}

ask_domain() {
    local answer
    say "HTTPS: Mit einer Domain richtet das Skript Caddy mit einem Zertifikat von Let's Encrypt ein."
    say "Leer lassen, wenn ein eigener Reverse Proxy davor steht oder kein HTTPS gebraucht wird."
    while :; do
        IFS= read -r -p "Domain (zum Beispiel formulare.example.org): " answer
        answer=${answer// /}
        if [ -z "$answer" ] || valid_domain "$answer"; then
            DOMAIN=$answer
            return 0
        fi
        say "Das ist kein gültiger Domainname."
    done
}

# --- Optionen -------------------------------------------------------------

DOMAIN=${PDF_FORMS_DOMAIN-}
DOMAIN_GIVEN=${PDF_FORMS_DOMAIN+yes}
OPERATOR_NAME=${PDF_FORMS_OPERATOR_NAME-}
OPERATOR_ADDRESS=${PDF_FORMS_OPERATOR_ADDRESS-}
OPERATOR_EMAIL=${PDF_FORMS_OPERATOR_EMAIL-}

while [ $# -gt 0 ]; do
    case $1 in
        --domain)
            [ $# -ge 2 ] || die "Nach --domain fehlt der Domainname."
            DOMAIN=$2
            DOMAIN_GIVEN=yes
            shift 2
            ;;
        --domain=*)
            DOMAIN=${1#*=}
            DOMAIN_GIVEN=yes
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            die "Unbekannte Option: $1 (Hilfe mit --help)"
            ;;
    esac
done

# --- Voraussetzungen ------------------------------------------------------

[ "$(id -u)" -eq 0 ] || die "Bitte als root ausführen."
command -v apt-get >/dev/null || die "apt-get fehlt. Dieses Skript ist für Debian 13 gedacht."
[ -d /run/systemd/system ] || die "systemd läuft nicht. Der Dienst lässt sich so nicht einrichten."
for needed in pdf_forms/__main__.py requirements.txt deploy/pdf-forms.service LICENSE; do
    [ -f "$SOURCE/$needed" ] || die "$SOURCE/$needed fehlt. Das Skript muss im Ordner deploy des Repositorys liegen."
done
if [ -n "$DOMAIN" ] && ! valid_domain "$DOMAIN"; then
    die "«$DOMAIN» ist kein gültiger Domainname."
fi
if [ -n "$OPERATOR_EMAIL" ] && ! valid_email "$OPERATOR_EMAIL"; then
    die "«$OPERATOR_EMAIL» ist keine gültige E-Mail-Adresse."
fi

# shellcheck source=/dev/null
system=$(. /etc/os-release 2>/dev/null && printf '%s %s' "${ID-}" "${VERSION_ID-}") || system=
if [ "$system" != "debian 13" ]; then
    say "Hinweis: Das Skript ist für Debian 13 geschrieben, gefunden wurde «${system:-unbekannt}». Es läuft trotzdem weiter."
fi

# Ob schon ein Schlüssel für die Cookies da ist, entscheidet, ob dies eine
# Erstinstallation ist.
FIRST=yes
if [ -n "$(config_value secret_key)" ]; then
    FIRST=no
fi

# Angaben zum Betreiber: aus der Umgebung, sonst aus der bestehenden
# Konfiguration, sonst als Frage.
OPERATOR_GIVEN=no
if [ -n "$OPERATOR_NAME$OPERATOR_ADDRESS$OPERATOR_EMAIL" ]; then
    OPERATOR_GIVEN=yes
fi
[ -n "$OPERATOR_NAME" ] || OPERATOR_NAME=$(config_value operator_name)
[ -n "$OPERATOR_ADDRESS" ] || OPERATOR_ADDRESS=$(config_value operator_address)
[ -n "$OPERATOR_EMAIL" ] || OPERATOR_EMAIL=$(config_value operator_email)
if [ -z "$OPERATOR_NAME" ] || ! valid_email "$OPERATOR_EMAIL"; then
    [ -t 0 ] || die "Angaben zum Betreiber fehlen. Im Terminal starten oder PDF_FORMS_OPERATOR_NAME und PDF_FORMS_OPERATOR_EMAIL setzen."
    ask_operator
    OPERATOR_GIVEN=yes
fi

if [ "$FIRST" = yes ]; then
    say "PDF-Formulare wird installiert."
    if [ -z "$DOMAIN_GIVEN" ] && [ -t 0 ]; then
        ask_domain
    fi
else
    say "PDF-Formulare wird aktualisiert. Die Einstellungen bleiben, wie sie sind."
fi

# --- Pakete ---------------------------------------------------------------

step "Pakete installieren"
export DEBIAN_FRONTEND=noninteractive
quiet apt-get update || die "Die Paketlisten konnten nicht geladen werden."
quiet apt-get install -y --no-install-recommends python3 python3-venv ca-certificates ||
    die "Die Pakete konnten nicht installiert werden."
# Office in PDF: LibreOffice ohne grafische Oberfläche (Text, Tabellen,
# Präsentationen), dazu Schriften mit den Massen von Arial, Times New Roman,
# Calibri und Cambria. Rund 500 MB.
say "LibreOffice für «Office in PDF» wird installiert, das dauert beim ersten Mal einige Minuten."
if ! quiet apt-get install -y --no-install-recommends libreoffice-writer-nogui libreoffice-calc-nogui \
    libreoffice-impress-nogui fonts-liberation \
    fonts-crosextra-carlito fonts-crosextra-caladea fonts-dejavu-core; then
    say "Hinweis: LibreOffice liess sich nicht installieren. Alles andere funktioniert, nur «Office in PDF» fehlt."
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' ||
    die "Python 3.12 oder neuer wird gebraucht, gefunden wurde $(python3 --version 2>&1)."

# --- Benutzer und Ordner --------------------------------------------------

step "Benutzer und Ordner anlegen"
if ! id -u "$APP_USER" >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$WORK_DIR" --no-create-home --shell /usr/sbin/nologin "$APP_USER"
fi
install -d -o root -g root -m 0755 "$PREFIX"
install -d -o root -g "$APP_USER" -m 0750 "$CONFIG_DIR"
install -d -o "$APP_USER" -g "$APP_USER" -m 0700 "$WORK_DIR"

# --- Programm -------------------------------------------------------------

step "Programm kopieren"
NEW=$PREFIX/app.new
rm -rf "$NEW"
install -d -m 0755 "$NEW"
# Alles, was zum Quellcode gehört, den die Seite zum Herunterladen anbietet.
cp -R "$SOURCE/pdf_forms" "$SOURCE/deploy" "$NEW/"
for dir in scripts tests; do
    [ ! -d "$SOURCE/$dir" ] || cp -R "$SOURCE/$dir" "$NEW/"
done
for file in LICENSE README.md pyproject.toml requirements.txt requirements-dev.txt; do
    [ ! -f "$SOURCE/$file" ] || cp "$SOURCE/$file" "$NEW/"
done
find "$NEW" \( -name __pycache__ -o -name .pytest_cache \) -type d -prune -exec rm -rf {} +
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"

step "Python-Umgebung einrichten (lädt Pakete von PyPI, das dauert einen Moment)"
want=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
have=$("$VENV/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
if [ "$want" != "$have" ]; then
    rm -rf "$VENV"
    quiet python3 -m venv "$VENV" || die "Die Python-Umgebung konnte nicht angelegt werden."
fi
quiet "$VENV/bin/python" -m pip install --disable-pip-version-check --no-cache-dir -r "$NEW/requirements.txt" ||
    die "Die Python-Pakete konnten nicht installiert werden."
"$VENV/bin/python" -m compileall -q "$NEW/pdf_forms" >/dev/null

# Ab hier steht der Dienst kurz still.
if systemctl is-active --quiet pdf-forms 2>/dev/null; then
    systemctl stop pdf-forms
fi
rm -rf "$PREFIX/app.old"
if [ -d "$APP_DIR" ]; then
    mv "$APP_DIR" "$PREFIX/app.old"
fi
mv "$NEW" "$APP_DIR"
rm -rf "$PREFIX/app.old"

# --- Einstellungen --------------------------------------------------------

step "Einstellungen schreiben"
if [ "$FIRST" = yes ]; then
    if [ -n "$DOMAIN" ]; then
        app configure --config "$CONFIG" --work-dir "$WORK_DIR" --host 127.0.0.1 --port "$PORT" \
            --https yes --trusted-proxy 127.0.0.1 >/dev/null
    else
        app configure --config "$CONFIG" --work-dir "$WORK_DIR" --host 0.0.0.0 --port "$PORT" \
            --https no --trusted-proxy "" >/dev/null
    fi
elif [ -n "$DOMAIN" ]; then
    app configure --config "$CONFIG" --host 127.0.0.1 --https yes --trusted-proxy 127.0.0.1 >/dev/null
fi
if [ "$FIRST" = yes ] || [ "$OPERATOR_GIVEN" = yes ]; then
    app configure --config "$CONFIG" --operator-name "$OPERATOR_NAME" --operator-address "$OPERATOR_ADDRESS" \
        --operator-email "$OPERATOR_EMAIL" >/dev/null || die "Die Angaben zum Betreiber wurden nicht angenommen."
fi
chown root:"$APP_USER" "$CONFIG"
chmod 0640 "$CONFIG"
SETTINGS=$(app configure --config "$CONFIG")
[ "$(setting ready)" = yes ] || die "In $CONFIG fehlen Einstellungen. Anzeigen mit: pdf-forms configure"
PORT=$(setting port)

# --- Dienst ---------------------------------------------------------------

step "Dienst einrichten"
install -o root -g root -m 0644 "$SOURCE/deploy/pdf-forms.service" "$UNIT"
cat >"$WRAPPER" <<EOF
#!/bin/sh
# Verwaltungsbefehl für PDF-Formulare: pdf-forms configure [Optionen]
case "\${1-}" in
    configure | --version | --help | -h) ;;
    *)
        echo "Aufruf: pdf-forms configure [Optionen], Hilfe mit: pdf-forms configure --help" >&2
        exit 2
        ;;
esac
export PDF_FORMS_CONFIG=$CONFIG
cd $APP_DIR || exit 1
$VENV/bin/python -m pdf_forms "\$@" || exit \$?
if [ "\$1" = configure ] && [ \$# -gt 1 ]; then
    echo "Die Änderung gilt nach einem Neustart: systemctl restart pdf-forms"
fi
EOF
chmod 0755 "$WRAPPER"
systemctl daemon-reload
systemctl enable --quiet pdf-forms
systemctl restart pdf-forms

# --- HTTPS mit Caddy ------------------------------------------------------

if [ -n "$DOMAIN" ]; then
    step "Caddy für https://$DOMAIN einrichten"
    quiet apt-get install -y caddy || die "Caddy konnte nicht installiert werden."
    if [ -f "$CADDYFILE" ] && ! grep -qF "$CADDY_MARK" "$CADDYFILE"; then
        backup=$CADDYFILE.vor-pdf-forms
        if [ ! -e "$backup" ]; then
            cp -p "$CADDYFILE" "$backup"
        fi
        say "Die bisherige $CADDYFILE liegt als $backup vor."
    fi
    cat >"$CADDYFILE" <<EOF
$CADDY_MARK
$DOMAIN {
	reverse_proxy 127.0.0.1:$PORT
}
EOF
    quiet caddy validate --adapter caddyfile --config "$CADDYFILE" || die "Caddy lehnt $CADDYFILE ab."
    systemctl enable --quiet caddy
    if ! systemctl restart caddy; then
        journalctl -u caddy -n 15 --no-pager >&2 || true
        say ""
        say "Caddy startet nicht. Die letzten Zeilen seines Protokolls stehen oben."
        say "Steht dort «status=226/NAMESPACE», fehlt dem LXC-Container die Option «Nesting»."
        say "Die Anwendung läuft, lauscht aber nur auf 127.0.0.1:$PORT und ist von aussen nicht erreichbar."
        say ""
        say "  Nach der Korrektur:  bash deploy/install.sh --domain $DOMAIN"
        say "  Ohne Caddy weiter:   pdf-forms configure --host 0.0.0.0 --https no --trusted-proxy '' && systemctl restart pdf-forms"
        exit 1
    fi
fi

# --- Prüfen ---------------------------------------------------------------

step "Prüfen, ob die Anwendung antwortet"
host=$(setting host)
case $host in
    0.0.0.0 | "" | "::") host=127.0.0.1 ;;
esac
answered=no
for _ in $(seq 1 30); do
    if "$VENV/bin/python" -c 'import sys, urllib.request
urllib.request.urlopen("http://%s:%s/healthz" % (sys.argv[1], sys.argv[2]), timeout=3).read()' \
        "$host" "$PORT" 2>/dev/null; then
        answered=yes
        break
    fi
    sleep 1
done
if [ "$answered" != yes ]; then
    journalctl -u pdf-forms -n 30 --no-pager >&2 || true
    die "Der Dienst antwortet nicht. Die letzten Zeilen des Protokolls stehen oben."
fi

address=$(hostname -I 2>/dev/null | awk '{print $1}')
[ -n "$address" ] || address=$(hostname)

say ""
say "Fertig. PDF-Formulare läuft."
say ""
if [ -n "$DOMAIN" ]; then
    say "  Adresse:    https://$DOMAIN"
    say "              Caddy holt das Zertifikat selbst. Dafür muss $DOMAIN auf diesen Server"
    say "              zeigen, und die Ports 80 und 443 müssen aus dem Internet erreichbar sein."
elif [ "$(setting https)" = yes ]; then
    say "  Adresse:    die Adresse des Reverse Proxy (die Anwendung lauscht auf Port $PORT)"
else
    say "  Adresse:    http://$address:$PORT"
    say "              Ohne HTTPS gehen PDFs und Eingaben unverschlüsselt über das Netz. Für den Betrieb"
    say "              hinter einem eigenen Reverse Proxy siehe README.md, Abschnitt «HTTPS»."
fi
say "  Status:     systemctl status pdf-forms"
say "  Protokoll:  journalctl -u pdf-forms"
say "  Angaben:    pdf-forms configure (Betreiber, Proxy, Cloudflare)"
say ""
say "Bitte Impressum, Datenschutzerklärung und Nutzungsbedingungen auf der Webseite lesen"
say "und prüfen, ob sie zum eigenen Betrieb passen (README.md, Abschnitt «Rechtliches»)."
