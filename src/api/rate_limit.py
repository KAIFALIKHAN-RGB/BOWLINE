"""Small in-memory rate limiter for the public demo deployment."""

from collections import deque
from threading import Lock
from time import monotonic


MAX_TRACKED_CLIENTS = 5000


class SlidingWindowRateLimiter:
    """Allow a bounded number of events per key inside a time window."""

    def __init__(self):
        self._events = {}
        self._lock = Lock()

    def allow(self, key, limit, window_seconds):
        """Return True and record the event when the key is under the limit."""
        if limit <= 0:
            return True

        now = monotonic()
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and now - events[0] >= window_seconds:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(now)
            if len(self._events) > MAX_TRACKED_CLIENTS:
                self._prune(now, window_seconds)
            return True

    def _prune(self, now, window_seconds):
        stale_keys = [
            key
            for key, events in self._events.items()
            if not events or now - events[-1] >= window_seconds
        ]
        for key in stale_keys:
            self._events.pop(key, None)


def client_address(request):
    """Identify the visitor behind the hosting proxy when possible.

    Use the rightmost forwarded address because the trusted proxy adds it.
    Earlier entries can be supplied by the client and must not set the key.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    forwarded_entries = [entry.strip() for entry in forwarded.split(",")]
    trusted_forwarded = next(
        (entry for entry in reversed(forwarded_entries) if entry), ""
    )
    if trusted_forwarded:
        return trusted_forwarded
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"
