"""Bounded retry for short SQLite write-lock conflicts."""
import time
from functools import wraps
from django.db import OperationalError

def retry_locked(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        for attempt in range(5):
            try:
                return function(*args, **kwargs)
            except OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 4:
                    raise
                time.sleep(.025 * (2 ** attempt))
    return wrapped
