"""Log output that keeps visitors out of the log.

The application's own messages name no files, addresses or form values.
Exceptions are a risk: their message can quote a file name, a path or a
piece of a document. The formatter writes the traceback without the
message, and masks anything that reads as an IP address, also in messages
of libraries.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import traceback

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_CANDIDATE = re.compile(r"[0-9A-Fa-f][0-9A-Fa-f:.]{5,}[0-9A-Fa-f]")


def mask_addresses(text: str) -> str:
    def replace(match: re.Match) -> str:
        token = match.group(0)
        try:
            ipaddress.ip_address(token)
        except ValueError:
            return token
        return "[Adresse]"
    return _CANDIDATE.sub(replace, text)


class PrivateFormatter(logging.Formatter):
    def formatException(self, ei) -> str:
        kind, _value, tb = ei
        name = f"{kind.__module__}.{kind.__qualname__}" if kind else "Exception"
        frames = "".join(traceback.format_tb(tb)) if tb else ""
        return f"Traceback (most recent call last):\n{frames}{name} (Meldung ausgeblendet)"

    def format(self, record: logging.LogRecord) -> str:
        return mask_addresses(super().format(record))


def setup(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(PrivateFormatter(FORMAT))
    logging.basicConfig(level=level, handlers=[handler], force=True)
