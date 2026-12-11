"""Sufficient mathematical certificates of geometric infeasibility."""

import math
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import product
from typing import Literal

from .domain import TOLERANCE_M, Scene
from .validation import validate_route

ProofCode = Literal["START_OR_GOAL_INVALID", "DISTANCE_LIMIT", "WALL_SEPARATES_START_GOAL"]


@dataclass(frozen=True, slots=True)
class InfeasibilityProof:
    code: ProofCode
    reason: str


def prove_infeasible(scene: Scene) -> InfeasibilityProof | None:
    for name, endpoint in (("Start", scene.start), ("Goal", scene.goal)):
        point_scene = replace(scene, start=endpoint, goal=endpoint)
        checks = validate_route((endpoint, endpoint), point_scene).failed_checks
        if checks:
            return InfeasibilityProof("START_OR_GOAL_INVALID",
                                      f"{name} fails: {', '.join(checks)}.")
    distance = math.dist(scene.start, scene.goal)
    if distance - scene.max_distance > TOLERANCE_M:
        return InfeasibilityProof(
            "DISTANCE_LIMIT",
            f"Straight-line distance {distance:.9g} m exceeds the {scene.max_distance:.9g} m limit.",
        )
    if scene.clearance <= TOLERANCE_M:
        return None

    # Round the allowed box outward and the blocked radius inward. Exact
    # rational corner comparisons then avoid manufacturing a near-tie proof.
    low = tuple(math.nextafter(x - TOLERANCE_M, -math.inf)
                for x in scene.bounds.minimum)
    x, y, z = scene.bounds.maximum
    high = tuple(math.nextafter(v + TOLERANCE_M, math.inf)
                 for v in (x, y, min(z, scene.max_altitude)))
    if not all(map(math.isfinite, (*low, *high))):
        return None
    radius = Fraction(math.nextafter(scene.clearance - TOLERANCE_M, 0.0))
    for axis, name in enumerate("xyz"):
        a, b = sorted((scene.start[axis], scene.goal[axis]))
        if a == b:
            continue
        middle = 0.5 * a + 0.5 * b
        for obstacle in scene.obstacles:
            box = obstacle.box
            plane = min(box.maximum[axis], max(box.minimum[axis], middle))
            if not a < plane < b:
                # Outside the slab, a separator within the clearance buffer
                # may still exist. Pick a representable plane across the gap.
                plane = math.nextafter(a, b) if plane <= a else math.nextafter(b, a)
            if not a < plane < b:
                continue
            intervals = [(plane,) if i == axis else (low[i], high[i]) for i in range(3)]

            def distance_squared(point):
                return sum(max(Fraction(lo) - Fraction(p), Fraction(p) - Fraction(hi), 0)**2
                           for p, lo, hi in zip(point, box.minimum, box.maximum))

            # Distance to a convex box is convex. A rectangle is the convex
            # hull of its corners, so their maximum bounds the whole plane.
            if all(distance_squared(corner) < radius**2 for corner in product(*intervals)):
                return InfeasibilityProof(
                    "WALL_SEPARATES_START_GOAL",
                    f"Obstacle {obstacle.id} forbids the entire allowed {name}={plane:.9g} m "
                    "cross-section separating the endpoints.",
                )
    return None
