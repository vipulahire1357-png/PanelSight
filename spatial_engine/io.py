"""Bounded JSON input and collision-safe output for offline evidence."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .exceptions import SpatialInputError

MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_PERCEPTION_BYTES = 25 * 1024 * 1024


def _constant(_value):
    raise ValueError("Non-finite numbers are not allowed")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def parse_json(raw: str | bytes, *, limit: int = MAX_JSON_BYTES):
    try:
        if len(raw) > limit or (isinstance(raw, str) and len(raw.encode("utf-8")) > limit):
            raise ValueError("JSON exceeds the size limit")
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw, parse_constant=_constant, object_pairs_hook=_unique)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise SpatialInputError("Invalid or oversized JSON input") from exc


def read_json(path: str | Path, *, limit: int = MAX_JSON_BYTES):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(limit + 1)
    except OSError as exc:
        raise SpatialInputError("JSON file is missing or unreadable") from exc
    return parse_json(raw, limit=limit)


def write_new(path: str | Path, data: bytes) -> Path:
    """Publish a complete new file without replacing an existing destination."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".spatial-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # A hard link publishes atomically and fails if the destination already exists.
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def write_json_new(path: str | Path, obj) -> Path:
    return write_new(path, json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False).encode("utf-8"))
