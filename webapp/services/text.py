"""Deterministic OCR text normalization. Used only after spatial correspondence."""
from __future__ import annotations

import unicodedata

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\uFE63\uFF0D"), "-")
_CONFUSABLE = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1", "S": "5", "B": "8",
                             "Z": "2", "G": "6"})


def normalize(text: str | None) -> str:
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", text).translate(_DASHES)
    return "".join(value.split()).upper()


def confusable_form(text: str | None) -> str:
    return normalize(text).translate(_CONFUSABLE)


def compare(expected: str | None, observed: str | None) -> str:
    """Return match | confusable | mismatch | unavailable."""
    e, o = normalize(expected), normalize(observed)
    if not e or not o:
        return "unavailable"
    if e == o:
        return "match"
    if confusable_form(e) == confusable_form(o):
        return "confusable"
    return "mismatch"
