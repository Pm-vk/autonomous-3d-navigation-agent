"""A locked, versioned session repository for CLI processes."""

import fcntl
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from ..domain import Scene
from ..scene_input import MalformedInput, parse_scene
from .files import atomic_json, open_regular, read_json

_HISTORY_LIMIT = 24
_FORMAT_VERSION = 1
_ID = re.compile("[a-f0-9]{32}")


class SessionError(ValueError):
    """The session cannot safely be read or updated."""


def _lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


@dataclass(frozen=True, slots=True)
class Session:
    id: str
    source: Path
    scene: Scene
    history: tuple[dict, ...] = ()

    @classmethod
    def new(cls, source: Path, scene: Scene) -> "Session":
        return cls(uuid4().hex, source, scene)

    @property
    def directory(self) -> Path:
        return self.source.parent

    def document(self, scene: Scene, summary: dict) -> dict:
        return {
            "schema_version": _FORMAT_VERSION, "session_id": self.id,
            "original_scene": {"id": self.scene.id, "path": str(self.source),
                               "directory": str(self.directory)},
            "effective_scene": {
                "id": scene.id, "bounds": {"min": scene.bounds.minimum, "max": scene.bounds.maximum},
                "start": scene.start, "goal": scene.goal, "max_altitude": scene.max_altitude,
                "max_distance": scene.max_distance, "clearance": scene.clearance,
                "preference": scene.preference,
                "obstacles": [{"id": item.id, "min": item.box.minimum, "max": item.box.maximum}
                              for item in scene.obstacles],
            },
            "history": [*self.history, summary][-_HISTORY_LIMIT:],
        }


def _parse_history(history: object) -> tuple[dict, ...]:
    if not isinstance(history, list) or len(history) > _HISTORY_LIMIT:
        raise SessionError("Session request history is malformed.")
    for item in history:
        if (not isinstance(item, dict) or set(item) != {"request_id", "status", "attempts", "preference"}
                or not isinstance(item["request_id"], str) or not _ID.fullmatch(item["request_id"])
                or item["status"] not in ("ok", "partial", "not_found", "infeasible")
                or item["preference"] not in ("shortest", "clearance")
                or type(item["attempts"]) is not int or not 0 <= item["attempts"] <= 12):
            raise SessionError("Session request history is malformed.")
    return tuple(history)


class SessionRepository:
    def __init__(self, path: Path):
        self.path = path

    @property
    def lock_path(self) -> Path:
        return _lock_path(self.path)

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = open_regular(self.lock_path, os.O_WRONLY | os.O_CREAT)
        deadline = monotonic() + 3.0
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if monotonic() >= deadline:
                        raise SessionError("Session is in use by another request.") from None
                    sleep(0.05)
            yield
        finally:
            os.close(fd)

    def load(self, source: Path) -> Session | None:
        try:
            data = read_json(self.path)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            raise SessionError("Session file could not be read or contains malformed JSON.") from None
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int:
            raise SessionError("Session schema version is missing or invalid.")
        if data["schema_version"] != _FORMAT_VERSION:
            raise SessionError("Session schema version is unsupported.")
        try:
            origin = data["original_scene"]
            if origin["path"] != str(source) or origin["directory"] != str(source.parent):
                raise SessionError("Session belongs to a different original scene.")
            scene = parse_scene(data["effective_scene"])
            identifier = data["session_id"]
            if not isinstance(identifier, str) or not _ID.fullmatch(identifier) or scene.id != origin["id"]:
                raise SessionError("Session identity is malformed.")
            return Session(identifier, source, scene, _parse_history(data["history"]))
        except (KeyError, TypeError, MalformedInput):
            raise SessionError("Session state is malformed.") from None

    def save(self, session: Session, scene: Scene, summary: dict) -> None:
        atomic_json(self.path, session.document(scene, summary))
