"""Parse scene files at the application's input boundary."""

import json
import math
from pathlib import Path

from .domain import Box, Obstacle, Point, Scene


class MalformedInput(ValueError):
    """The scene does not conform to the input format."""


def finite_number(value: object, field: str) -> float:
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:
            pass
        else:
            if math.isfinite(number):
                return number
    raise MalformedInput(f"{field} must be a finite number")


def parse_point(value: object, field: str) -> Point:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise MalformedInput(f"{field} must contain three coordinates")
    x, y, z = value
    return (
        finite_number(x, f"{field}[0]"),
        finite_number(y, f"{field}[1]"),
        finite_number(z, f"{field}[2]"),
    )


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MalformedInput(f"{field} must be a nonempty string")
    return value


def _box(value: object, field: str) -> Box:
    if not isinstance(value, dict):
        raise MalformedInput(f"{field} must be an object")
    minimum = parse_point(value.get("min"), f"{field}.min")
    maximum = parse_point(value.get("max"), f"{field}.max")
    if any(low > high for low, high in zip(minimum, maximum)):
        raise MalformedInput(f"{field} has an inverted axis")
    return Box(minimum, maximum)


def parse_obstacles(value: object) -> tuple[Obstacle, ...]:
    if not isinstance(value, list):
        raise MalformedInput("obstacles must be an array")
    obstacles = []
    seen_ids = set()
    for index, item in enumerate(value):
        field = f"obstacles[{index}]"
        box = _box(item, field)
        identifier = _identifier(item.get("id"), f"{field}.id")
        if identifier in seen_ids:
            raise MalformedInput(f"Duplicate obstacle ID: {identifier}")
        seen_ids.add(identifier)
        obstacles.append(Obstacle(identifier, box))
    return tuple(obstacles)


def parse_scene(value: object) -> Scene:
    if not isinstance(value, dict):
        raise MalformedInput("Scene must be a JSON object")
    preference = value.get("preference", "shortest")
    if preference not in ("shortest", "clearance"):
        raise MalformedInput("preference must be shortest or clearance")
    max_distance = finite_number(value.get("max_distance"), "max_distance")
    clearance = finite_number(value.get("clearance"), "clearance")
    if max_distance <= 0 or clearance < 0:
        raise MalformedInput("max_distance must be positive and clearance nonnegative")
    return Scene(
        id=_identifier(value.get("id"), "id"),
        bounds=_box(value.get("bounds"), "bounds"),
        start=parse_point(value.get("start"), "start"),
        goal=parse_point(value.get("goal"), "goal"),
        max_altitude=finite_number(value.get("max_altitude"), "max_altitude"),
        max_distance=max_distance,
        clearance=clearance,
        obstacles=parse_obstacles(value.get("obstacles")),
        preference=preference,
    )


def load_scene(path: str | Path) -> Scene:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MalformedInput(f"Cannot read scene: {exc}") from exc
    return parse_scene(value)
