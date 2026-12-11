"""Result contract validation at the filesystem boundary."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from ..agent.state import MAX_ATTEMPTS, ErrorCode
from ..domain import Scene
from ..agent.tools import constraints
from .files import atomic_json

_SCHEMA = Path(__file__).resolve().parents[2] / "schema" / "result.schema.json"


def error_result(request: str, code: ErrorCode, message: str, scene: Scene | None = None,
                 attempts: int = 0) -> dict:
    return {
        "schema_version": "1.0", "scene_id": scene.id if scene else "unknown",
        "request": request, "status": "error", "preference": scene.preference if scene else None,
        "constraints_applied": constraints(scene) if scene else None,
        "routes": [], "recommended_route_id": None, "attempts": attempts,
        "max_attempts": MAX_ATTEMPTS, "error": {"code": code, "message": message},
        "explanation": message,
    }


class ResultWriter:
    def __init__(self):
        schema = json.loads(_SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        self._validator = Draft202012Validator(schema)

    def write(self, path: Path, result: dict) -> None:
        self._validator.validate(result)
        routes = result["routes"]
        if ([route["rank"] for route in routes] != list(range(1, len(routes) + 1))
                or len({route["id"] for route in routes}) != len(routes)
                or result["recommended_route_id"] != (routes[0]["id"] if routes else None)):
            raise ValueError("Result rank or recommendation is inconsistent.")
        if (result.get("shortfall", {}).get("kind") == "budget_exhausted"
                and result["attempts"] != MAX_ATTEMPTS):
            raise ValueError("Search exhaustion requires all planning attempts.")
        atomic_json(path, result)
