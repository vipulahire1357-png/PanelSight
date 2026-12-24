"""Secret redaction helpers for logs, exceptions and exported files."""
from __future__ import annotations

import logging
import re
from typing import Iterable

_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{6,}")
_KEYLIKE = re.compile(r"(?i)((?:api[_-]?key|authorization|x-api-key)\s*[\"']?\s*[:=]\s*[\"']?)([^\s\"',}]{4,})")
MASK = "***REDACTED***"


def redact(text: object, secrets: Iterable[str] = ()) -> str:
    """Remove known secrets and credential-looking tokens from text."""
    out = str(text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, MASK)
    out = _BEARER.sub(lambda m: m.group(1) + MASK, out)
    out = _KEYLIKE.sub(lambda m: m.group(1) + MASK, out)
    return out


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secrets from formatted messages."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call
            return True
        record.msg = redact(message, self._secrets)
        record.args = ()
        return True


def install_redaction(secrets: Iterable[str] = (), logger: logging.Logger | None = None) -> None:
    """Attach a redacting filter to all handlers of the given (root) logger."""
    target = logger or logging.getLogger()
    filt = RedactingFilter(secrets)
    target.addFilter(filt)
    for handler in target.handlers:
        handler.addFilter(filt)
