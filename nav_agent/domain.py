"""Scene data and route types shared by planning and validation."""

from dataclasses import dataclass
from typing import Literal, TypeAlias

Point: TypeAlias = tuple[float, float, float]
Waypoints: TypeAlias = tuple[Point, ...]
Preference: TypeAlias = Literal["shortest", "clearance"]
TOLERANCE_M = 1e-6


@dataclass(frozen=True, slots=True)
class Box:
    minimum: Point
    maximum: Point


@dataclass(frozen=True, slots=True)
class Obstacle:
    id: str
    box: Box


@dataclass(frozen=True, slots=True)
class Scene:
    id: str
    bounds: Box
    start: Point
    goal: Point
    max_altitude: float
    max_distance: float
    clearance: float
    obstacles: tuple[Obstacle, ...]
    preference: Preference = "shortest"
