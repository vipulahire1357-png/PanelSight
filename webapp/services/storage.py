"""Private, immutable image evidence storage."""
import hashlib
import os
import uuid
from pathlib import Path
from django.conf import settings

def digest(data):
    return hashlib.sha256(data).hexdigest()

def evidence_path(relative):
    root = Path(settings.MEDIA_ROOT).resolve()
    path = (root / relative).resolve()
    if root not in path.parents:
        raise ValueError("Invalid evidence path.")
    return path

def write_evidence(relative, data):
    path = evidence_path(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            os.rename(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def read_evidence(relative, expected_hash):
    data = evidence_path(relative).read_bytes()
    if digest(data) != expected_hash:
        raise ValueError("Evidence integrity check failed.")
    return data

