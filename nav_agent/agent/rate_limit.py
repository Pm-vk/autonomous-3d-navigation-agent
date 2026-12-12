"""Monotonic pacing for generation requests made by one provider instance."""

from collections import deque
from threading import Lock
from time import monotonic, sleep


class GenerationPacer:
    def __init__(self, limit: int, *, clock=monotonic, sleeper=sleep):
        self._limit = limit
        self._clock = clock
        self._sleep = sleeper
        self._starts: deque[float] = deque()
        self._lock = Lock()

    def acquire(self, on_wait=None) -> float:
        """Reserve one request slot and return the elapsed wait in seconds."""
        with self._lock:
            began = now = self._clock()
            while True:
                while self._starts and now >= self._starts[0] + 60:
                    self._starts.popleft()
                ready = self._starts[-1] + 60 / self._limit if self._starts else now
                if len(self._starts) >= self._limit:
                    ready = max(ready, self._starts[0] + 60)
                if now >= ready:
                    self._starts.append(now)
                    return now - began
                if on_wait is not None:
                    on_wait(ready - now)
                self._sleep(ready - now)
                now = self._clock()
