"""Validate candidates and compute the metrics used for ranking."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal, TypeAlias

from .domain import TOLERANCE_M, Point, Scene, Waypoints
from .geometry import segment_box_distance
from .scene_input import MalformedInput, parse_point

Failure: TypeAlias = Literal[
    "waypoints", "endpoints", "bounds", "altitude", "distance", "obstacle_clearance"
]


@dataclass(frozen=True, slots=True)
class RouteMetrics:
    length_m: float
    min_clearance_m: float


@dataclass(frozen=True, slots=True)
class ValidationResult:
    waypoints: Waypoints | None
    metrics: RouteMetrics | None
    failed_checks: tuple[Failure, ...]

    @property
    def valid(self) -> bool:
        return not self.failed_checks


def inside_bounds(point: Point, scene: Scene) -> bool:
    return all(
        lower - coordinate <= TOLERANCE_M and coordinate - upper <= TOLERANCE_M
        for coordinate, lower, upper in zip(point, scene.bounds.minimum, scene.bounds.maximum)
    )


def validate_route(candidate: object, scene: Scene) -> ValidationResult:
    if not isinstance(candidate, Sequence) or not 2 <= len(candidate) <= 30:
        return ValidationResult(None, None, ("waypoints",))
    try:
        waypoints = tuple(parse_point(value, "waypoint") for value in candidate)
    except MalformedInput:
        return ValidationResult(None, None, ("waypoints",))

    failed: list[Failure] = []
    if waypoints[0] != scene.start or waypoints[-1] != scene.goal:
        failed.append("endpoints")
    if any(not inside_bounds(point, scene) for point in waypoints):
        failed.append("bounds")
    if any(point[2] - scene.max_altitude > TOLERANCE_M for point in waypoints):
        failed.append("altitude")

    segments = tuple(pairwise(waypoints))
    try:
        length = math.fsum(math.dist(start, end) for start, end in segments)
    except OverflowError:
        length = math.inf
    if length - scene.max_distance > TOLERANCE_M:
        failed.append("distance")

    clearance = min(
        (segment_box_distance(start, end, obstacle.box)
         for start, end in segments for obstacle in scene.obstacles),
        default=math.inf,
    )
    if scene.clearance - clearance > TOLERANCE_M:
        failed.append("obstacle_clearance")
    return ValidationResult(waypoints, RouteMetrics(length, clearance), tuple(failed))
