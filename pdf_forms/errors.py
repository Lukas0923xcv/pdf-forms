"""Errors shown to the user. All messages are German with Swiss spelling."""

from __future__ import annotations


class AppError(Exception):
    """An error with a stable code and a message that can be shown as is."""

    def __init__(self, code: str, message: str, status: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}

    def to_dict(self) -> dict:
        data = {"code": self.code, "message": self.message}
        if self.details:
            data["details"] = self.details
        return data


def not_pdf() -> AppError:
    return AppError("not_pdf", "Die Datei ist kein PDF.")


def damaged_pdf() -> AppError:
    return AppError("damaged_pdf", "Das PDF ist beschädigt und kann nicht gelesen werden.")


def encrypted_pdf() -> AppError:
    return AppError(
        "encrypted_pdf",
        "Das PDF ist mit einem Passwort verschlüsselt und kann nicht geöffnet werden. "
        "Bitte entfernen Sie zuerst den Passwortschutz.",
    )


def restricted_pdf() -> AppError:
    return AppError(
        "restricted_pdf",
        "Das PDF ist geschützt und erlaubt kein Ausfüllen. Bitte verwenden Sie eine ungeschützte Fassung.",
    )


def xfa_only() -> AppError:
    return AppError(
        "xfa_only",
        "Das PDF ist ein dynamisches XFA-Formular. Dieses Format wird nicht unterstützt.",
    )


def empty_pdf() -> AppError:
    return AppError("empty_pdf", "Das PDF enthält keine Seiten.")


def too_many_pages(count: int, limit: int) -> AppError:
    return AppError(
        "too_many_pages",
        f"Das PDF hat {count} Seiten. Erlaubt sind höchstens {limit}.",
    )


def too_large(limit_mb: int) -> AppError:
    return AppError("too_large", f"Die Datei ist zu gross. Erlaubt sind höchstens {limit_mb} MB.", status=413)


def no_fields() -> AppError:
    return AppError(
        "no_fields",
        "Im PDF wurden keine Felder gefunden. Unter «Felder prüfen» können Sie Felder von Hand hinzufügen.",
    )


def not_found() -> AppError:
    return AppError("not_found", "Das Dokument wurde nicht gefunden oder ist abgelaufen.", status=404)


def invalid_request(message: str = "Die Anfrage ist ungültig.") -> AppError:
    return AppError("invalid_request", message)


def validation(details: dict[str, str]) -> AppError:
    return AppError(
        "validation",
        "Bitte prüfen Sie die markierten Felder.",
        status=422,
        details={"fields": details},
    )


def bad_signature() -> AppError:
    return AppError("bad_signature", "Die Unterschrift ist kein gültiges PNG-Bild.")


def session_expired() -> AppError:
    return AppError(
        "session_expired",
        "Die Sitzung ist abgelaufen, die Dateien wurden gelöscht. Bitte laden Sie das PDF erneut hoch.",
        status=401,
    )


def too_many_requests(limit: int) -> AppError:
    return AppError(
        "too_many_requests",
        f"Von Ihrer Adresse kamen in der letzten Stunde mehr als {limit} Uploads und erzeugte Dateien. "
        "Bitte versuchen Sie es später erneut.",
        status=429,
    )


def busy() -> AppError:
    return AppError(
        "busy",
        "Der Dienst ist gerade ausgelastet. Bitte versuchen Sie es in einigen Minuten erneut.",
        status=503,
    )


def bad_csrf() -> AppError:
    return AppError(
        "bad_csrf",
        "Die Sitzung ist nicht mehr gültig. Bitte laden Sie die Seite neu.",
        status=403,
    )


def not_ready() -> AppError:
    return AppError("not_ready", "Das PDF wird noch untersucht.", status=409)


def no_file() -> AppError:
    return AppError("no_file", "Es wurde keine Datei übermittelt.")


def internal() -> AppError:
    return AppError("internal", "Es ist ein unerwarteter Fehler aufgetreten.", status=500)


def unreadable_pdf() -> AppError:
    return AppError("unreadable_pdf", "Das PDF konnte nicht verarbeitet werden.", status=422)


def copy_not_allowed() -> AppError:
    return AppError(
        "copy_not_allowed",
        "Das PDF ist geschützt und erlaubt nicht, Inhalte herauszukopieren. Bitte verwenden Sie eine ungeschützte Fassung.",
    )


def assemble_not_allowed() -> AppError:
    return AppError(
        "assemble_not_allowed",
        "Das PDF ist geschützt und erlaubt nicht, Seiten zu verändern. Bitte verwenden Sie eine ungeschützte Fassung.",
    )


def not_office() -> AppError:
    return AppError(
        "not_office",
        "Die Datei ist kein Office-Dokument. Erlaubt sind Word (.docx, .doc), Excel (.xlsx, .xls), "
        "PowerPoint (.pptx, .ppt), OpenDocument (.odt, .ods, .odp) und RTF.",
    )


def not_image() -> AppError:
    return AppError("not_image", "Die Datei ist kein JPG- oder PNG-Bild.")


def image_too_large() -> AppError:
    return AppError("image_too_large", "Ein Bild hat zu viele Pixel. Erlaubt sind höchstens 100 Megapixel.")


def too_many_files(limit: int) -> AppError:
    return AppError("too_many_files", f"Bitte höchstens {limit} Dateien auf einmal auswählen.")


def tool_missing() -> AppError:
    return AppError("tool_missing", "Diese Umwandlung ist auf diesem Server nicht eingerichtet.", status=503)


def conversion_failed() -> AppError:
    return AppError("conversion_failed", "Die Datei konnte nicht umgewandelt werden.", status=422)


def conversion_timeout() -> AppError:
    return AppError(
        "conversion_timeout",
        "Die Umwandlung hat zu lange gedauert und wurde abgebrochen. Bitte versuchen Sie es mit einer kleineren Datei.",
        status=422,
    )


def modify_not_allowed() -> AppError:
    return AppError(
        "modify_not_allowed",
        "Das PDF ist geschützt und erlaubt keine Änderungen. Bitte verwenden Sie eine ungeschützte Fassung.",
    )


def already_protected() -> AppError:
    return AppError(
        "already_protected",
        "Das PDF ist bereits geschützt. Entfernen Sie zuerst den bestehenden Schutz.",
    )


def not_protected() -> AppError:
    return AppError("not_protected", "Das PDF ist nicht geschützt. Es gibt nichts zu entfernen.")


def wrong_password() -> AppError:
    return AppError("wrong_password", "Das Passwort stimmt nicht.")


def owner_password_needed() -> AppError:
    return AppError(
        "owner_password_needed",
        "Mit diesem Passwort lässt sich das PDF öffnen, aber die Einschränkungen (etwa für Drucken oder Kopieren) "
        "bleiben. Um sie aufzuheben, braucht es das Passwort des Besitzers.",
    )
