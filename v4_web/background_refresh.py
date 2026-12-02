"""Serve-stale-while-refreshing for provider caches (plan P1).

When a cached provider response expires, the next visitor should not wait for
the upstream call (BBS "today" took ~2.6 s every 30 s). ``refresh_async`` runs
the fetch on a daemon thread, at most once per key at a time, while the caller
returns the stale copy. Callers still fetch synchronously when they have no
copy at all, or when the copy is far too old to show (``too_old``).
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger(__name__)
_in_flight: set[str] = set()
_lock = threading.Lock()


def refresh_async(key: str, fetch_and_store: Callable[[], None]) -> bool:
    """Start a background refresh for ``key`` unless one is running.

    Returns True if a refresh was started.
    """
    with _lock:
        if key in _in_flight:
            return False
        _in_flight.add(key)

    def run() -> None:
        try:
            fetch_and_store()
        except Exception:
            log.exception("Background refresh failed for %s", key)
        finally:
            with _lock:
                _in_flight.discard(key)

    threading.Thread(target=run, name=f"refresh:{key}", daemon=True).start()
    return True


def too_old(age_seconds: float, ttl_seconds: float, factor: float = 10.0) -> bool:
    """A stale copy older than ``factor`` lifetimes is not served."""
    return age_seconds > ttl_seconds * factor
