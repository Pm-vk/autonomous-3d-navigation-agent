"""Request-scoped state and atomic updates to effective constraints."""

import json
import os
import re
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from ..domain import Obstacle, Scene
from ..infeasibility import InfeasibilityProof
from ..route_selection import CandidatePool, MeasuredRoute
from ..scene_input import parse_obstacles, parse_point
from ..validation import ValidationResult

MAX_ATTEMPTS = 12
MAX_TOOL_RETRIES = 3
MAX_OBSTACLE_FILE_BYTES = 2 * 1024 * 1024
_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
ErrorCode = Literal["MALFORMED_INPUT", "TOOL_FAILURE", "LLM_FAILURE", "OTHER"]


class ToolInputError(ValueError):
    """An expected and recoverable argument or constraint error."""


class TransientToolFailure(RuntimeError):
    """Explicit signal from an injected tool dependency that retry may help."""


class ObstacleLoader(Protocol):
    def load(self, case_id: str) -> tuple[Obstacle, ...]: ...


@dataclass(frozen=True, slots=True)
class DirectoryObstacles:
    """Resolve case identifiers only in the original scene directory."""

    directory: Path

    def load(self, case_id: str) -> tuple[Obstacle, ...]:
        if not _CASE_ID.fullmatch(case_id):
            raise ToolInputError("Invalid case identifier.")
        directory = None
        try:
            directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            name = f"case_{case_id.lower()}.json"
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ToolInputError("Obstacle case must be a regular file.")
                data = stream.read(MAX_OBSTACLE_FILE_BYTES + 1)
            if len(data) > MAX_OBSTACLE_FILE_BYTES:
                raise ToolInputError("Obstacle case exceeds the size limit.")
            document = json.loads(data)
            if not isinstance(document, dict):
                raise ToolInputError("Obstacle case must be a JSON object.")
            return parse_obstacles(document.get("obstacles"))
        except ToolInputError:
            raise
        except (OSError, ValueError, RecursionError):
            raise ToolInputError("Obstacle case could not be read or is malformed.") from None
        finally:
            if directory is not None:
                os.close(directory)


@dataclass(slots=True)
class AgentState:
    scene: Scene
    pool: CandidatePool = field(init=False)
    request_id: str = field(default_factory=lambda: uuid4().hex)
    attempts: int = 0
    turns: int = 0
    provider_calls: int = 0
    tool_calls: int = 0
    retries: int = 0
    revision: int = 0
    proof: InfeasibilityProof | None = None
    candidates: dict[str, ValidationResult] = field(default_factory=dict)
    _selected: tuple[MeasuredRoute, ...] | None = field(init=False, default=None)
    lifecycle: Literal["ready", "waiting_for_model", "executing_tools", "finished"] = "ready"

    def __post_init__(self):
        self.pool = CandidatePool(self.scene)

    def selected_routes(self) -> tuple[MeasuredRoute, ...]:
        if self._selected is None:
            self._selected = self.pool.select()
        return self._selected

    def invalidate_selection(self) -> None:
        self._selected = None

    def apply(self, changes: dict, loader: ObstacleLoader | None) -> tuple[str, ...]:
        patch = dict(changes)
        case = patch.pop("obstacle_case", None)
        for key in ("start", "goal"):
            if key in patch:
                patch[key] = parse_point(patch[key], key)
        if case is not None:
            if loader is None:
                raise ToolInputError("Obstacle cases are unavailable for this request.")
            patch["obstacles"] = loader.load(case)
        effective = replace(self.scene, **patch)
        changed = tuple(key for key in patch if getattr(effective, key) != getattr(self.scene, key))
        if changed:
            old_routes = self.pool.ranked()
            pool = CandidatePool(effective)
            if changed == ("preference",):
                pool.add(route.waypoints for route in old_routes)
            else:
                self.proof = None
                self.candidates.clear()
            self.scene = effective
            self.pool = pool
            self.invalidate_selection()
            self.revision += 1
        return changed
