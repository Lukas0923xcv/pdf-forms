# PDF-Formulare

Eine Webanwendung zum Ausfüllen von PDF-Formularen. Man lädt ein PDF hoch, die Anwendung zeigt dessen Felder als Webformular und gibt das ausgefüllte PDF zurück. Das Original bleibt erhalten: gleiche Seiten, gleiches Seitenformat, gleiche Schriften und Vektorgrafik. Keine Seite wird in ein Bild umgewandelt.

Die Anwendung läuft auf dem eigenen Server. Sie braucht keinen Cloud-Dienst und keine KI-Schnittstelle, es entstehen keine laufenden Kosten.

## Was die Anwendung mit welchem PDF macht

Die Art wird pro Seite bestimmt.

| Seite | Verhalten |
|---|---|
| mit Formularfeldern (AcroForm) | Die Felder werden gelesen und als Formularfelder ausgefüllt. Sie bleiben bearbeitbar, ausser man wählt «Formularfelder einbetten». |
| ohne Formularfelder | Die Anwendung sucht Linien, Kästen, Tabellenzellen und Ankreuzfelder und beschriftet sie mit dem Text daneben. Die Werte kommen als Text in Helvetica auf die Seite. |
| gescannt (die Seite ist ein Bild) | Hier wird nichts erkannt. Die Felder zeichnet man in «Felder prüfen» von Hand ein. Die Werte kommen als Text über das Bild, das Bild selbst bleibt unverändert. |

## Ablauf

1. PDF wählen: eine Datei in das Fenster ziehen oder auswählen.
2. Felder prüfen: Die Seiten erscheinen mit einem Rahmen um jedes Feld. Rahmen lassen sich verschieben, in der Grösse ändern, löschen und neu aufziehen. Bezeichnung und Typ (Text, mehrzeilig, Datum, Kästchen, Auswahl) lassen sich ändern. Bei PDFs, die nur Formularfelder haben, entfällt der Schritt. Er bleibt über den Knopf «Felder prüfen» im Formular erreichbar.
3. Ausfüllen: Die Felder stehen als Webformular in Lesereihenfolge, nach Seiten gruppiert. Pflichtfelder sind markiert und werden vor dem Absenden geprüft.
4. PDF erstellen: Das ausgefüllte PDF wird als `<Name>_ausgefuellt.pdf` heruntergeladen.

## Installation auf Debian 13 (LXC)

Voraussetzungen: Debian 13 mit systemd, Root-Zugang und während der Installation Zugriff auf die Debian-Paketquellen und auf PyPI. Die Installation belegt rund 350 MB, der Dienst braucht im Leerlauf etwa 50 MB Arbeitsspeicher.

Als root im Container:

```bash
apt update && apt install -y git
```

```bash
git clone https://github.com/Lukas0923xcv/pdf-forms.git
```

```bash
cd pdf-forms && bash deploy/install.sh
```

Das Skript fragt nach dem Anmeldepasswort (mindestens 8 Zeichen) und nach einer Domain für HTTPS. Die Domain kann leer bleiben. Danach macht es Folgendes:

1. Es installiert `python3`, `python3-venv` und `ca-certificates`, mit Domain zusätzlich `caddy`.
2. Es legt den Systembenutzer `pdf-forms` an. Der Dienst läuft unter diesem Benutzer und hat keine Root-Rechte.
3. Es kopiert das Programm nach `/opt/pdf-forms/app` und installiert die Python-Pakete nach `/opt/pdf-forms/venv`.
4. Es schreibt `/etc/pdf-forms/config.json` (lesbar nur für root und den Dienst) und legt den Arbeitsordner `/var/lib/pdf-forms` an.
5. Es richtet den systemd-Dienst `pdf-forms` ein, startet ihn und prüft, ob die Anwendung antwortet.

Am Ende zeigt das Skript die Adresse an. Ohne Domain ist das `http://<IP des Containers>:8000`.

Ohne Rückfragen läuft die Installation, wenn das Passwort als Umgebungsvariable mitkommt:

```bash
PDF_FORMS_PASSWORD='ein langes Passwort' bash deploy/install.sh --domain formulare.example.org
```

### Aktualisieren

```bash
cd pdf-forms && git pull && bash deploy/install.sh
```

Das Skript fragt beim zweiten Lauf nichts mehr. Passwort und Einstellungen bleiben, der Dienst startet neu. Beim Neustart werden alle Sitzungen beendet und alle hochgeladenen PDFs gelöscht.

### Passwort ändern

```bash
pdf-forms set-password
```

```bash
systemctl restart pdf-forms
```

Es gibt ein einziges Passwort für alle, keine Benutzerkonten. Nach fünf falschen Eingaben von derselben Adresse ist die Anmeldung für diese Adresse fünf Minuten gesperrt.

### Betrieb

| Zweck | Befehl |
|---|---|
| Status | `systemctl status pdf-forms` |
| Protokoll | `journalctl -u pdf-forms` |
| Neustart | `systemctl restart pdf-forms` |
| Einstellungen anzeigen | `pdf-forms configure` |

## HTTPS

Ohne HTTPS geht das Passwort unverschlüsselt über das Netz, und jeder im selben Netz kann die PDFs mitlesen. Das ist nur in einem Netz vertretbar, dem man vertraut. Für HTTPS gibt es zwei Wege.

### Caddy im selben Container

`bash deploy/install.sh --domain formulare.example.org` installiert Caddy als Reverse Proxy. Caddy holt das Zertifikat von Let's Encrypt selbst. Dafür muss die Domain auf den Container zeigen, und die Ports 80 und 443 müssen aus dem Internet erreichbar sein. Die Anwendung lauscht dann nur noch auf `127.0.0.1:8000`. Eine vorhandene `/etc/caddy/Caddyfile` wird ersetzt und vorher als `Caddyfile.vor-pdf-forms` gesichert. Die Variante lässt sich auch nachträglich mit demselben Befehl einrichten.

Die Unit von Caddy aus dem Debian-Paket verwendet Mount-Namespaces. Startet Caddy in einem unprivilegierten LXC-Container nicht (`status=226/NAMESPACE` im Protokoll), fehlt dem Container die Option «Nesting». Der Dienst `pdf-forms` selbst kommt ohne aus. Das Installationsskript zeigt in diesem Fall die letzten Zeilen aus dem Protokoll von Caddy und nennt zwei Befehle: den für einen neuen Versuch nach der Korrektur und den, der die Anwendung ohne Caddy wieder direkt erreichbar macht.

### Eigener Reverse Proxy auf einem anderen Rechner

Die Installation ohne Domain lässt die Anwendung auf Port 8000 lauschen. Damit Cookies nur über HTTPS gehen und die Anmeldesperre die Adresse des Besuchers sieht statt die des Proxy:

```bash
pdf-forms configure --https yes --trusted-proxy 192.168.1.10
```

```bash
systemctl restart pdf-forms
```

`192.168.1.10` steht für die Adresse, von der aus der Proxy die Anwendung anspricht. Der Proxy muss `X-Forwarded-For` und `X-Forwarded-Proto` setzen und Uploads bis 51 MB durchlassen. Für nginx:

```nginx
location / {
    proxy_pass http://192.168.1.50:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 51m;
}
```

Mit `https yes` funktioniert die Anmeldung nur noch über den Proxy. Ein direkter Aufruf von `http://<IP>:8000` endet mit «Die Sitzung ist nicht mehr gültig», weil der Browser das Cookie über HTTP nicht zurückschickt.

## Einstellungen

Die Datei `/etc/pdf-forms/config.json` enthält den Hash des Passworts und den Schlüssel für die Sitzungs-Cookies. Sie gehört nicht in ein Backup, das andere lesen können, und nicht in ein Repository.

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `work_dir` | `/var/lib/pdf-forms` | Ordner für hochgeladene und erzeugte PDFs |
| `host` | `0.0.0.0`, mit Caddy `127.0.0.1` | Adresse, an die der Server gebunden wird |
| `port` | `8000` | Port des Servers. Ports unter 1024 kann der Dienst nicht öffnen. |
| `https` | `false`, mit Caddy `true` | Cookies nur über HTTPS |
| `trusted_proxy` | leer, mit Caddy `127.0.0.1` | Adresse des Reverse Proxy, dessen `X-Forwarded-*`-Angaben gelten |
| `max_upload_mb` | `50` | grösste Datei in MB |
| `max_pages` | `100` | grösste Seitenzahl |
| `session_minutes` | `60` | Minuten ohne Aktivität, nach denen Sitzung und Dateien gelöscht werden |

`work_dir`, `host`, `port`, `https` und `trusted_proxy` lassen sich mit `pdf-forms configure` setzen (`pdf-forms configure --help` zeigt die Optionen), die übrigen Werte direkt in der Datei. Jede Änderung gilt nach `systemctl restart pdf-forms`. Wer den Port ändert und Caddy verwendet, passt ihn auch in `/etc/caddy/Caddyfile` an.

## Grenzen

- Die Erkennung auf Seiten ohne Formularfelder arbeitet mit festen Regeln und trifft nicht jedes Formular. Deshalb kommt dort vor dem Ausfüllen immer «Felder prüfen». Erkannt werden Linien mit einer Beschriftung daneben, darüber oder darunter (auch getippte Unterstriche und Punktlinien), leere Kästen und Tabellenzellen, Reihen kleiner Kästchen für je ein Zeichen und Ankreuzfelder. Nicht erkannt werden Flächen, die nur farbig hinterlegt sind und keinen Rahmen haben. Mehrere Ankreuzfelder werden nur dann zu einer Auswahl zusammengefasst, wenn sie in einer Zeile stehen und Ja/Nein, Herr/Frau oder Ähnliches heissen oder rund sind.
- Bei Reihen von Zeichenkästchen und bei Feldern mit mehreren Schreiblinien setzt die Anwendung den Text in die einzelnen Kästchen und auf die einzelnen Linien. Das gilt, solange der Rahmen dort bleibt, wo die Erkennung ihn gesetzt hat. Nach dem Verschieben oder einer Grössenänderung richtet sich der Text am Rahmen aus.
- Auf gescannten Seiten wird nichts erkannt, und es gibt keine Texterkennung (OCR). Felder zeichnet man von Hand ein.
- Unterschriftsfelder füllt die Anwendung nicht aus. Sie bleiben leer.
- Geschrieben wird in Helvetica, schwarz, höchstens 11 Punkt. Text, der nicht in sein Feld passt, wird bis 5 Punkt verkleinert. Reicht auch das nicht, meldet das Formular das Feld.
- Skripte im PDF laufen nicht. Felder, die ein Formular aus anderen Feldern berechnet, aktualisieren sich erst in einem PDF-Programm.
- Reine XFA-Formulare (ohne AcroForm-Felder) werden abgelehnt.
- PDFs, die sich nur mit Passwort öffnen lassen oder deren Berechtigungen das Ausfüllen verbieten, werden abgelehnt. Bei allen anderen verschlüsselten PDFs bleibt die Verschlüsselung erhalten.
- Höchstens 50 MB und 100 Seiten pro PDF, höchstens 5 PDFs gleichzeitig pro Sitzung.
- Die Oberfläche ist für Bildschirme ab 1280 Pixel Breite gebaut.
- Geprüft ist die Ausgabe mit MuPDF (Darstellung und erneutes Einlesen der Werte). Mit Adobe Acrobat wurde nicht getestet.

## Datenschutz

Hochgeladene und erzeugte PDFs liegen nur im Arbeitsordner `/var/lib/pdf-forms`, den ausser root nur der Dienst lesen kann. Sie werden gelöscht

- beim Abmelden,
- nach 60 Minuten ohne Aktivität,
- beim Starten und beim Stoppen des Dienstes.

Als Aktivität zählt auch das Ausfüllen: Solange jemand im Formular tippt oder in «Felder prüfen» arbeitet, meldet sich die Seite alle paar Minuten beim Server. Die Eingaben selbst stehen bis zum Erstellen des PDF nur im Browser. Beim Neuladen oder Schliessen der Seite mit einem offenen Formular fragt der Browser deshalb nach.

Die Anwendung baut im Betrieb keine Verbindungen nach aussen auf. Es gibt keine Telemetrie, und die Webseite lädt nichts von fremden Servern. Das Protokoll enthält keine Dateinamen und keine Formularinhalte. Bei einem unerwarteten Fehler steht dort die Fehlermeldung des Programms.

## Entfernen

```bash
systemctl disable --now pdf-forms
```

```bash
rm -rf /opt/pdf-forms /etc/pdf-forms /var/lib/pdf-forms /etc/systemd/system/pdf-forms.service /usr/local/bin/pdf-forms
```

```bash
systemctl daemon-reload && userdel pdf-forms
```

Caddy und seine Konfiguration bleiben dabei stehen.

## Lokale Entwicklung

Gebraucht wird Python 3.12 oder 3.13.

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
python -m pdf_forms set-password
```

```bash
python -m pdf_forms serve
```

Die Anwendung läuft dann auf `http://127.0.0.1:8000`. `config.json` und der Ordner `work` entstehen im aktuellen Verzeichnis und stehen in `.gitignore`.

```bash
pytest
```

Die Test-PDFs in `tests/fixtures` erzeugt `python tests/fixtures/make_fixtures.py`.

Bei jedem Push auf `main` und bei jedem Pull Request laufen in GitHub Actions (`.github/workflows/tests.yml`) pytest unter Python 3.12 und 3.13 und shellcheck für `deploy/install.sh`. Der Installer selbst wird dort nicht ausgeführt.

## Lizenzen der Abhängigkeiten

PyMuPDF steht unter der AGPL 3.0 (alternativ gibt es eine kommerzielle Lizenz von Artifex). Wer die Anwendung anderen über das Netz anbietet, muss diesen Nutzern den Quelltext samt eigenen Änderungen zugänglich machen. Flask (BSD), waitress (ZPL), NumPy (BSD) und OpenCV (Apache 2.0) stellen keine solche Bedingung. Dieses Repository hat keine eigene Lizenzdatei.
