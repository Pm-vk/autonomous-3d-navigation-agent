"""Structured observability sink for request-scoped agent events."""

from collections.abc import Callable
from time import monotonic

EventSink = Callable[[dict], None]


class Events:
    def __init__(self, request_id: str, sink: EventSink | None):
        self._request_id = request_id
        self._sink = sink
        self._start = monotonic()

    def emit(self, event: str, **fields) -> None:
        if self._sink is not None:
            self._sink({
                "event": event, "request_id": self._request_id,
                "elapsed_ms": round((monotonic() - self._start) * 1000, 3), **fields,
            })
