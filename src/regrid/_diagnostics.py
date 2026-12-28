"""Shared process-wide logging suppression for overlapping diagnostics."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock

_lock = Lock()
_active = 0
_previous = 0


@contextmanager
def suppress_logging() -> Iterator[None]:
    """Keep HTTPX request details suppressed until the last check finishes."""
    global _active, _previous
    with _lock:
        if not _active:
            _previous = logging.root.manager.disable
            logging.disable(max(_previous, logging.CRITICAL))
        _active += 1
    try:
        yield
    finally:
        with _lock:
            _active -= 1
            if not _active:
                logging.disable(_previous)
