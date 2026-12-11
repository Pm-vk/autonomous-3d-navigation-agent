"""Append-only JSON Lines events with request and session correlation."""

import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from .files import open_regular


class JsonlLog:
    def __init__(self, path: Path, request_id: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = os.fdopen(open_regular(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND), "ab")
        self._start = monotonic()
        self._request_id = request_id
        self.session_id: str | None = None

    def __enter__(self) -> "JsonlLog":
        return self

    def __exit__(self, *args) -> None:
        self._stream.close()

    def __call__(self, data: dict) -> None:
        record = {
            **data, "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": self._request_id, "session_id": self.session_id,
            "elapsed_ms": round((monotonic() - self._start) * 1000, 3),
        }
        line = (json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n").encode()
        fcntl.flock(self._stream, fcntl.LOCK_EX)
        try:
            self._stream.write(line)
            self._stream.flush()
        finally:
            fcntl.flock(self._stream, fcntl.LOCK_UN)

    def event(self, name: str, **fields) -> None:
        self({"event": name, **fields})

    def sync(self) -> None:
        os.fsync(self._stream.fileno())
