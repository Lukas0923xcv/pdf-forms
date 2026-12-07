# PDF-Formulare

Eine Webanwendung zum Ausfüllen von PDF-Formularen. Man lädt ein PDF hoch, die Anwendung zeigt dessen Felder als Webformular und gibt das ausgefüllte PDF zurück. Das Original bleibt erhalten: gleiche Seiten, gleiches Seitenformat, gleiche Schriften und Vektorgrafik. Keine Seite wird in ein Bild umgewandelt.

Dazu kommen weitere Werkzeuge: Text und Unterschrift, Schwärzen, PDF in Word, Office in PDF, Bilder in PDF, PDF in Bilder, PDFs zusammenfügen, PDF teilen, Seiten bearbeiten, Seitenzahlen, Passwort setzen und entfernen, Wasserzeichen und Metadaten entfernen. Die Seite heisst für Besucher «PDF-Werkzeuge».

Die Anwendung läuft auf dem eigenen Server und ist ohne Anmeldung für alle nutzbar. Sie braucht keinen Cloud-Dienst und keine KI-Schnittstelle, es entstehen keine laufenden Kosten. Impressum, Datenschutzerklärung, Nutzungsbedingungen und eine Seite mit Quellcode und Lizenzen gehören dazu.

Lizenz: GNU Affero General Public License, Version 3 oder neuer (`LICENSE`). Die Anwendung verwendet PyMuPDF, das unter derselben Lizenz steht.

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

Oben rechts löscht «Dateien löschen» alle Dateien der eigenen Sitzung auf dem Server. Auf der Startseite stehen zwei Beispiel-PDFs zum Ausprobieren, eines mit und eines ohne Formularfelder. Sie entstehen mit `python scripts/make_samples.py`.

## Weitere Werkzeuge

Die Startseite zeigt alle Werkzeuge. Jedes hat eine eigene Adresse (zum Beispiel `/#pdf-in-word`), die sich verlinken lässt.

| Werkzeug | Was passiert | Ergebnis |
|---|---|---|
| Text und Unterschrift | Grosse Seitenvorschau, auf der man Rahmen setzt: Text (6 bis 48 Punkt, Helvetica, als echter Text) oder eine Unterschrift. Die Unterschrift wird im Browser gezeichnet oder als JPG/PNG hochgeladen, ein heller Hintergrund wird dabei transparent. Sie kommt als Bild mit ihren Proportionen in den Rahmen. | `<Name>_ergaenzt.pdf` |
| Schwärzen | Rahmen von Hand ziehen oder alle Stellen eines Suchbegriffs markieren lassen. Unter den Balken entfernt PyMuPDF Text, die Pixel von Bildern, Vektorgrafik, die ganz darunter liegt, sowie Formularfelder, Kommentare und Links, die einen Balken berühren. Danach prüft die Anwendung, dass dort kein Zeichen übrig ist, und schreibt das PDF neu, ohne frühere Fassungen. | `<Name>_geschwaerzt.pdf` |
| PDF in Word | pdf2docx baut Text, Tabellen und Bilder als Word-Dokument nach. Das Layout kann abweichen, gescannte Seiten bleiben Bilder. | `<Name>.docx` |
| Office in PDF | LibreOffice wandelt Word (.docx, .doc), Excel (.xlsx, .xls), PowerPoint (.pptx, .ppt), OpenDocument (.odt, .ods, .odp) und .rtf um. Makros laufen nicht, externe Verknüpfungen werden nicht geladen. | `<Name>.pdf` |
| PDFs zusammenfügen | 2 bis 20 PDFs in wählbarer Reihenfolge. Die Seiten werden unverändert übernommen. | `<Name>_zusammengefuegt.pdf` |
| Seiten bearbeiten | Vorschau aller Seiten, Seiten löschen, drehen und verschieben. Inhalt und Formularfelder bleiben, wie sie sind. | `<Name>_bearbeitet.pdf` |
| Bilder in PDF | Bis 50 JPG- oder PNG-Bilder, ein Bild pro Seite, eingepasst in A4 oder in Bildgrösse. JPG-Daten werden nicht neu komprimiert. | `<Name>.pdf` |
| PDF in Bilder | Jede Seite als PNG mit 150 dpi (längste Seite höchstens 4000 Pixel). | `<Name>_seiten.zip` |
| PDF teilen | Nach Seitenbereichen (`1-3, 5, 8-10`), in einzelne Seiten oder alle n Seiten. Ein einzelner Bereich gibt ein PDF. | `<Name>_teile.zip` oder `<Name>_auszug.pdf` |
| Seitenzahlen einfügen | Unten oder oben, links, Mitte oder rechts, als «3», «Seite 3», «3 von 12» oder «Seite 3 von 12». Startzahl, Grösse und «erste Seite auslassen» sind wählbar. Auf gedrehten Seiten steht die Zahl aufrecht. | `<Name>_nummeriert.pdf` |
| Wasserzeichen | Ein Text bis 60 Zeichen, diagonal, oben oder unten, in drei Deckkraftstufen, auf jeder Seite über dem Inhalt. | `<Name>_wasserzeichen.pdf` |
| Passwort setzen | AES-256 mit einem Passwort zum Öffnen (4 bis 100 Zeichen). Drucken, Kopieren und Formulare ausfüllen lassen sich einzeln erlauben. Ohne eigenes Besitzerpasswort hebt das Öffnungspasswort auch die Einschränkungen auf. | `<Name>_geschuetzt.pdf` |
| Passwort entfernen | Nur mit dem Passwort. Einschränkungen wie «Drucken verboten» hebt nur das Besitzerpasswort auf, das Öffnungspasswort allein genügt dafür nicht. | `<Name>_entsperrt.pdf` |
| Metadaten entfernen | Entfernt Dokumentinformationen (Autor, Titel, Programm, Daten), XMP-Metadaten, angehängte Dateien, JavaScript, Vorschaubilder und frühere Fassungen. Die Seite zeigt danach, was gefunden wurde. Seiteninhalt und Formularwerte bleiben. | `<Name>_bereinigt.pdf` |

PDFs, deren Berechtigungen das Kopieren von Inhalten verbieten, nimmt «PDF in Word» und «PDF in Bilder» nicht an. PDFs, die das Zusammenstellen von Seiten verbieten, nehmen «PDFs zusammenfügen», «PDF teilen» und «Seiten bearbeiten» nicht an, solche, die Änderungen verbieten, «Seitenzahlen», «Wasserzeichen» und «Metadaten entfernen». PDFs, die Änderungen verbieten, nehmen auch «Text und Unterschrift» und «Schwärzen» nicht an. PDFs mit Öffnungspasswort nimmt nur «Passwort entfernen» an.

Passwörter gehen dem Umwandlungsprozess über eine Pipe zu. Sie landen weder in einer Datei noch im Protokoll und sind nach dem Vorgang vergessen.

Jede Umwandlung läuft in einem eigenen Prozess mit Zeitlimit (5 Minuten), Grenzen für Rechenzeit und Dateigrösse und, wo der Kernel es dem Dienst erlaubt, ohne Netzwerk. Ein präpariertes Dokument kann so weder den Dienst lahmlegen noch Daten von anderswo nachladen. Höchstens zwei Umwandlungen laufen gleichzeitig, weitere warten.

## Installation auf Debian 13 (LXC)

Voraussetzungen: Debian 13 mit systemd, Root-Zugang und während der Installation Zugriff auf die Debian-Paketquellen und auf PyPI. Die Installation belegt rund 900 MB, davon etwa 500 MB für LibreOffice (Writer, Calc, Impress) und seine Schriften. Der Dienst braucht im Leerlauf etwa 55 MB Arbeitsspeicher, eine Umwandlung mit LibreOffice oder pdf2docx kurzzeitig 200 bis 500 MB. Für den Container sind 1 GB Arbeitsspeicher sinnvoll.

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

Das Skript fragt nach Name und E-Mail des Betreibers, freiwillig nach seiner Postadresse und nach einer Domain für HTTPS. Die Angaben zum Betreiber erscheinen öffentlich in Impressum, Datenschutzerklärung und Nutzungsbedingungen. Die Domain kann leer bleiben. Danach macht es Folgendes:

1. Es installiert `python3`, `python3-venv` und `ca-certificates`, für «Office in PDF» `libreoffice-writer-nogui`, `libreoffice-calc-nogui` und `libreoffice-impress-nogui` mit den Schriften `fonts-liberation`, `fonts-crosextra-carlito`, `fonts-crosextra-caladea` und `fonts-dejavu-core`, mit Domain zusätzlich `caddy`. Lässt sich LibreOffice nicht installieren, läuft die Installation weiter, und die Startseite zeigt «Office in PDF» als nicht eingerichtet.
2. Es legt den Systembenutzer `pdf-forms` an. Der Dienst läuft unter diesem Benutzer und hat keine Root-Rechte.
3. Es kopiert das Programm samt Lizenz, README, Installer und Tests nach `/opt/pdf-forms/app` und installiert die Python-Pakete nach `/opt/pdf-forms/venv`. Aus diesem Ordner baut die Seite den Quellcode, den sie zum Herunterladen anbietet.
4. Es schreibt `/etc/pdf-forms/config.json` (lesbar nur für root und den Dienst) und legt den Arbeitsordner `/var/lib/pdf-forms` an.
5. Es richtet den systemd-Dienst `pdf-forms` ein, startet ihn und prüft, ob die Anwendung antwortet.

Am Ende zeigt das Skript die Adresse an. Ohne Domain ist das `http://<IP des Containers>:8000`.

Ohne Rückfragen läuft die Installation, wenn die Angaben als Umgebungsvariablen mitkommen:

```bash
PDF_FORMS_OPERATOR_NAME='Vorname Nachname' PDF_FORMS_OPERATOR_EMAIL='kontakt@example.org' bash deploy/install.sh --domain formulare.example.org
```

### Aktualisieren

```bash
cd pdf-forms && git pull && bash deploy/install.sh
```

Das Skript fragt beim zweiten Lauf nichts mehr. Die Einstellungen bleiben, der Dienst startet neu. Beim Neustart werden alle Sitzungen beendet und alle hochgeladenen PDFs gelöscht. Fehlen die Angaben zum Betreiber (bei einer Installation aus der Zeit mit Passwort), fragt das Skript danach. Ein früher gesetztes Passwort wird nicht mehr verwendet und verschwindet aus der Konfiguration, sobald `pdf-forms configure` dort etwas ändert.

### Angaben zum Betreiber ändern

```bash
pdf-forms configure --operator-name 'Vorname Nachname' --operator-email 'kontakt@example.org'
```

Die Postadresse ist freiwillig. Setzen mit `--operator-address 'Strasse 1, 8000 Ort'`, entfernen mit `--operator-address ''`.

```bash
systemctl restart pdf-forms
```

### Betrieb

| Zweck | Befehl |
|---|---|
| Status | `systemctl status pdf-forms` |
| Protokoll | `journalctl -u pdf-forms` |
| Neustart | `systemctl restart pdf-forms` |
| Einstellungen anzeigen | `pdf-forms configure` |

## HTTPS

Ohne HTTPS gehen PDFs und Eingaben unverschlüsselt über das Netz, und jeder auf dem Weg kann sie mitlesen. Für eine Seite im Internet kommt das nicht in Frage. Für HTTPS gibt es zwei Wege.

### Caddy im selben Container

`bash deploy/install.sh --domain formulare.example.org` installiert Caddy als Reverse Proxy. Caddy holt das Zertifikat von Let's Encrypt selbst. Dafür muss die Domain auf den Container zeigen, und die Ports 80 und 443 müssen aus dem Internet erreichbar sein. Die Anwendung lauscht dann nur noch auf `127.0.0.1:8000`. Eine vorhandene `/etc/caddy/Caddyfile` wird ersetzt und vorher als `Caddyfile.vor-pdf-forms` gesichert. Die Variante lässt sich auch nachträglich mit demselben Befehl einrichten.

Die Unit von Caddy aus dem Debian-Paket verwendet Mount-Namespaces. Startet Caddy in einem unprivilegierten LXC-Container nicht (`status=226/NAMESPACE` im Protokoll), fehlt dem Container die Option «Nesting». Der Dienst `pdf-forms` selbst kommt ohne aus. Das Installationsskript zeigt in diesem Fall die letzten Zeilen aus dem Protokoll von Caddy und nennt zwei Befehle: den für einen neuen Versuch nach der Korrektur und den, der die Anwendung ohne Caddy wieder direkt erreichbar macht.

### Eigener Reverse Proxy auf einem anderen Rechner

Die Installation ohne Domain lässt die Anwendung auf Port 8000 lauschen. Damit Cookies nur über HTTPS gehen und die Grenze pro Adresse die Adresse des Besuchers sieht statt die des Proxy:

```bash
pdf-forms configure --https yes --trusted-proxy 192.168.1.10
```

```bash
systemctl restart pdf-forms
```

`192.168.1.10` steht für die Adresse, von der aus der Proxy die Anwendung anspricht. Der Proxy muss `X-Forwarded-For` und `X-Forwarded-Proto` setzen und Uploads bis 51 MB durchlassen. Im Nginx Proxy Manager steht dafür bei «Scheme» `http`, auch wenn die Seite selbst über HTTPS läuft. Für nginx:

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

Mit `https yes` funktioniert die Seite nur noch über den Proxy. Ein direkter Aufruf von `http://<IP>:8000` endet beim Hochladen mit «Die Sitzung ist abgelaufen», weil der Browser das Cookie über HTTP nicht zurückschickt.

### Cloudflare vor dem eigenen Proxy

Läuft die Seite zusätzlich über Cloudflare (orange Wolke im DNS), stehen zwei Proxys hintereinander. Dann gehören zwei Einstellungen dazu:

```bash
pdf-forms configure --trusted-proxy-count 2 --cloudflare yes
```

```bash
systemctl restart pdf-forms
```

`--trusted-proxy-count 2` lässt die Anwendung die Adresse des Besuchers aus `X-Forwarded-For` lesen. Mit dem Standardwert 1 sähe sie die Adresse eines Cloudflare-Servers, und alle Besucher, die über denselben Cloudflare-Server kommen, teilten sich die Grenze pro Adresse. Wer den eigenen Proxy unter Umgehung von Cloudflare direkt anspricht, kann mit diesem Wert eine falsche Adresse angeben und so die Grenze pro Adresse umgehen. Die Grenze für alle Besucher zusammen gilt trotzdem.

`--cloudflare yes` nimmt Cloudflare in die Datenschutzerklärung auf. Cloudflare entschlüsselt den Verkehr und sieht hochgeladene PDFs und Eingaben im Klartext. Wer das nicht will, stellt den DNS-Eintrag auf «DNS only» (graue Wolke) und `--cloudflare no`.

## Einstellungen

Die Datei `/etc/pdf-forms/config.json` enthält den Schlüssel für die Sitzungs-Cookies. Sie gehört nicht in ein Backup, das andere lesen können, und nicht in ein Repository.

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `work_dir` | `/var/lib/pdf-forms` | Ordner für hochgeladene und erzeugte PDFs |
| `host` | `0.0.0.0`, mit Caddy `127.0.0.1` | Adresse, an die der Server gebunden wird |
| `port` | `8000` | Port des Servers. Ports unter 1024 kann der Dienst nicht öffnen. |
| `https` | `false`, mit Caddy `true` | Cookies nur über HTTPS |
| `trusted_proxy` | leer, mit Caddy `127.0.0.1` | Adresse des Reverse Proxy, dessen `X-Forwarded-*`-Angaben gelten |
| `trusted_proxy_count` | `1` | Proxys hintereinander, `2` für Cloudflare vor dem eigenen Proxy |
| `max_upload_mb` | `50` | grösste Datei in MB |
| `max_pages` | `100` | grösste Seitenzahl |
| `session_minutes` | `60` | Minuten ohne Aktivität, nach denen Sitzung und Dateien gelöscht werden |
| `limit_per_hour` | `60` | Uploads und erstellte PDFs pro IP-Adresse und Stunde |
| `max_documents` | `30` | PDFs, die alle Besucher zusammen gleichzeitig auf dem Server haben dürfen |
| `operator_name`, `operator_email` | leer | Betreiber für Impressum und Datenschutzerklärung. Ohne diese Angaben startet der Dienst nicht. |
| `operator_address` | leer | Postadresse des Betreibers, freiwillig |
| `cloudflare` | `false` | Cloudflare in der Datenschutzerklärung nennen |

`work_dir`, `host`, `port`, `https`, `trusted_proxy`, `trusted_proxy_count`, die Angaben zum Betreiber und `cloudflare` lassen sich mit `pdf-forms configure` setzen (`pdf-forms configure --help` zeigt die Optionen), die übrigen Werte direkt in der Datei. Jede Änderung gilt nach `systemctl restart pdf-forms`. Wer den Port ändert und Caddy verwendet, passt ihn auch in `/etc/caddy/Caddyfile` an.

## Grenzen

- Die Erkennung auf Seiten ohne Formularfelder arbeitet mit festen Regeln und trifft nicht jedes Formular. Deshalb kommt dort vor dem Ausfüllen immer «Felder prüfen». Erkannt werden Linien mit einer Beschriftung daneben, darüber oder darunter (auch getippte Unterstriche und Punktlinien), leere Kästen und Tabellenzellen, Reihen kleiner Kästchen für je ein Zeichen und Ankreuzfelder. Nicht erkannt werden Flächen, die nur farbig hinterlegt sind und keinen Rahmen haben. Mehrere Ankreuzfelder werden nur dann zu einer Auswahl zusammengefasst, wenn sie in einer Zeile stehen und Ja/Nein, Herr/Frau oder Ähnliches heissen oder rund sind.
- Bei Reihen von Zeichenkästchen und bei Feldern mit mehreren Schreiblinien setzt die Anwendung den Text in die einzelnen Kästchen und auf die einzelnen Linien. Das gilt, solange der Rahmen dort bleibt, wo die Erkennung ihn gesetzt hat. Nach dem Verschieben oder einer Grössenänderung richtet sich der Text am Rahmen aus.
- Auf gescannten Seiten wird nichts erkannt, und es gibt keine Texterkennung (OCR). Felder zeichnet man von Hand ein.
- Unterschriftsfelder füllt «Formular ausfüllen» nicht aus. Sie bleiben leer. Eine Unterschrift setzt man danach mit «Text und Unterschrift».
- Eine eingefügte Unterschrift ist ein Bild, keine qualifizierte elektronische Signatur.
- «Schwärzen» findet mit der Suche nur Text, der als Text im PDF steht. Auf gescannten Seiten markiert man von Hand, entfernt werden dort die Pixel unter dem Balken.
- Geschrieben wird in Helvetica, schwarz, höchstens 11 Punkt. Text, der nicht in sein Feld passt, wird bis 5 Punkt verkleinert. Reicht auch das nicht, meldet das Formular das Feld.
- Skripte im PDF laufen nicht. Felder, die ein Formular aus anderen Feldern berechnet, aktualisieren sich erst in einem PDF-Programm.
- Reine XFA-Formulare (ohne AcroForm-Felder) werden abgelehnt.
- PDFs, die sich nur mit Passwort öffnen lassen oder deren Berechtigungen das Ausfüllen verbieten, werden abgelehnt. Bei allen anderen verschlüsselten PDFs bleibt die Verschlüsselung erhalten.
- Höchstens 50 MB pro Vorgang (bei mehreren Dateien zusammen) und 100 Seiten, höchstens 5 Vorgänge gleichzeitig pro Sitzung. Ein sechster löscht den ältesten.
- Pro IP-Adresse höchstens 60 Uploads und erzeugte Dateien pro Stunde (`limit_per_hour`). Ein Upload, der kein PDF ist, zählt mit, ein Ausfüllversuch mit Fehlern im Formular nicht. Alle Besucher zusammen haben höchstens 30 Vorgänge gleichzeitig auf dem Server (`max_documents`). Ist das erreicht oder sind auf der Platte weniger als 512 MB frei, lehnt die Seite neue Uploads ab, bis Platz frei wird.
- «Office in PDF» ersetzt fehlende Schriften durch ähnliche. Dokumente mit Arial, Times New Roman, Calibri oder Cambria behalten dank der mitinstallierten Ersatzschriften ihre Zeilenumbrüche, bei anderen Schriften können Umbrüche wandern.
- «PDF in Word» erkennt keinen Text in gescannten Seiten und baut komplexe Layouts nur näherungsweise nach.
- Die Oberfläche ist für Bildschirme ab 1280 Pixel Breite gebaut.
- Geprüft ist die Ausgabe mit MuPDF (Darstellung und erneutes Einlesen der Werte). Mit Adobe Acrobat wurde nicht getestet.

## Datenschutz

Hochgeladene und erzeugte Dateien liegen nur im Arbeitsordner `/var/lib/pdf-forms`, den ausser root nur der Dienst lesen kann. Sie werden gelöscht

- mit «Dateien löschen», für die jeweilige Datei auch mit «Neues PDF», «Weitere Datei» und beim Wechsel zu einem anderen Werkzeug,
- nach 60 Minuten ohne Aktivität,
- beim Starten und beim Stoppen des Dienstes.

Als Aktivität zählt auch das Ausfüllen: Solange jemand im Formular tippt oder in «Felder prüfen» arbeitet, meldet sich die Seite alle paar Minuten beim Server. Die Eingaben selbst stehen bis zum Erstellen des PDF nur im Browser. Beim Neuladen oder Schliessen der Seite mit einem offenen Formular fragt der Browser deshalb nach.

Eine Sitzung entsteht auf dem Server erst mit dem ersten Upload. Wer die Seite nur ansieht, bekommt ein Cookie mit einem Sicherheitsmerkmal und hinterlässt sonst nichts. IP-Adressen hält die Anwendung nur im Arbeitsspeicher, um die Grenze pro Stunde zu zählen, und vergisst sie nach einer Stunde.

Die Anwendung baut im Betrieb keine Verbindungen nach aussen auf. Es gibt keine Telemetrie, und die Webseite lädt nichts von fremden Servern. Das Protokoll enthält keine Dateinamen, keine Formularinhalte und keine IP-Adressen. Bei einem unerwarteten Fehler steht dort die Fehlermeldung des Programms.

## Rechtliches

Die Seite bringt vier Seiten mit, die in der Fusszeile verlinkt sind: `/impressum`, `/datenschutz`, `/nutzungsbedingungen` und `/lizenzen`. Die Texte setzen die Angaben zum Betreiber, die Löschfrist und die Grenzen aus der Konfiguration ein. Sie sind für einen kostenlosen Betrieb in der Schweiz geschrieben, der auch Besuchende aus der EU erreicht. Eine Rechtsberatung ersetzen sie nicht. Vor dem Betrieb gehören sie gelesen und mit dem eigenen Aufbau verglichen:

- Die Datenschutzerklärung sagt, dass der vorgeschaltete Webserver Aufrufe protokolliert und die Protokolle löscht, sobald sie nicht mehr gebraucht werden. Das muss zur Einstellung des eigenen Proxy passen, zum Beispiel zur Aufbewahrung der Zugriffsprotokolle im Nginx Proxy Manager.
- Läuft die Seite über Cloudflare, gehört `--cloudflare yes` gesetzt (siehe «Cloudflare vor dem eigenen Proxy»).
- Sicherungen des Containers, etwa Backups in Proxmox, können PDFs enthalten, die zum Zeitpunkt der Sicherung in Arbeit waren. Die Datenschutzerklärung erwähnt keine Sicherungen. Deshalb gehört `/var/lib/pdf-forms` aus den Backups ausgeschlossen.

Die Anwendung steht unter der GNU Affero General Public License. Wer sie im Netz anbietet, muss den Besuchern den Quellcode der laufenden Fassung zugänglich machen, auch mit eigenen Änderungen. Das übernimmt `/quellcode.tar.gz`: Die Seite packt dafür die Dateien, aus denen der Dienst läuft. `/lizenzen` nennt zudem die verwendeten Komponenten mit Version, Lizenz und Quelle.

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
python -m pdf_forms configure --operator-name 'Vorname Nachname' --operator-email 'kontakt@example.org'
```

```bash
python -m pdf_forms serve
```

Die Anwendung läuft dann auf `http://127.0.0.1:8000`. `config.json` und der Ordner `work` entstehen im aktuellen Verzeichnis und stehen in `.gitignore`.

```bash
pytest
```

Die Test-PDFs in `tests/fixtures` erzeugt `python tests/fixtures/make_fixtures.py`.

Die Tests für «Office in PDF» brauchen LibreOffice (`soffice` im Pfad) und werden sonst übersprungen.

Bei jedem Push auf `main` und bei jedem Pull Request laufen in GitHub Actions (`.github/workflows/tests.yml`) pytest unter Python 3.12 und 3.13, mit LibreOffice, und shellcheck für `deploy/install.sh`. Der Installer selbst wird dort nicht ausgeführt.

## Lizenzen der Abhängigkeiten

PyMuPDF steht unter der AGPL 3.0 (alternativ gibt es eine kommerzielle Lizenz von Artifex). Wer die Anwendung anderen über das Netz anbietet, muss diesen Nutzern den Quelltext samt eigenen Änderungen zugänglich machen. Deshalb steht auch dieses Repository unter der AGPL. Flask (BSD), waitress (ZPL), NumPy (BSD), OpenCV (Apache 2.0), pdf2docx (MIT), python-docx (MIT), fontTools (MIT) und lxml (BSD) stellen keine solche Bedingung. LibreOffice (MPL 2.0) kommt als Debian-Paket und läuft als eigenes Programm. Die vollständige Liste mit Versionen zeigt `/lizenzen`.
