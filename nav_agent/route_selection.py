"""Full-precision ranking and sampled pairwise route selection."""

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import combinations, islice, pairwise

from .domain import Point, Preference, Scene, Waypoints
from .validation import RouteMetrics, validate_route

try:
    from scipy.spatial import cKDTree
except ImportError:
    cKDTree = None

SAMPLE_SPACING_M = 0.02
DISTINCTNESS_M = 1.5
PRIMARY_TIE_M = 0.001
MAX_INDEXED_SAMPLES = 12_000


@dataclass(frozen=True, slots=True)
class MeasuredRoute:
    waypoints: Waypoints
    metrics: RouteMetrics


def sample_route(path: Waypoints) -> Iterator[Point]:
    """Sample on a regular cumulative arc-length grid and include both ends."""
    yield path[0]
    traversed = 0.0
    index = 1
    for a, b in pairwise(path):
        length = math.dist(a, b)
        if length == 0:
            continue
        end = traversed + length
        while (distance := SAMPLE_SPACING_M * index) < end:
            fraction = (distance - traversed) / length
            yield tuple(a_i + fraction * (b_i - a_i) for a_i, b_i in zip(a, b))
            index += 1
        traversed = end
    if len(path) > 1:
        yield path[-1]


class _KDTree:
    """Dependency-free exact nearest-neighbor index for bounded sample sets."""

    def __init__(self, points: list[Point], depth: int = 0):
        self.axis = depth % 3
        points.sort(key=lambda point: point[self.axis])
        middle = len(points) // 2
        self.point = points[middle]
        self.left = _KDTree(points[:middle], depth + 1) if middle else None
        self.right = _KDTree(points[middle + 1:], depth + 1) if middle + 1 < len(points) else None

    def nearest(self, query: Point, best: float = math.inf) -> float:
        best = min(best, math.dist(query, self.point))
        delta = query[self.axis] - self.point[self.axis]
        near, far = (self.left, self.right) if delta < 0 else (self.right, self.left)
        if near is not None and best:
            best = near.nearest(query, best)
        if far is not None and abs(delta) < best:
            best = far.nearest(query, best)
        return best


def _directed_distances(source: Waypoints, target: Waypoints) -> Iterator[float]:
    points = list(islice(sample_route(target), MAX_INDEXED_SAMPLES + 1))
    if len(points) > MAX_INDEXED_SAMPLES:
        # Retain exact sampling for long routes and cap memory even when the
        # target cannot fit in the index. Re-scan it per query.
        del points
        for query in sample_route(source):
            yield min(math.dist(query, point) for point in sample_route(target))
    elif cKDTree is not None:
        tree = cKDTree(points)
        queries = iter(sample_route(source))
        while batch := list(islice(queries, 512)):
            yield from tree.query(batch)[0]
    else:
        tree = _KDTree(points)
        for query in sample_route(source):
            yield tree.nearest(query)


def sampled_route_distance(a: Waypoints, b: Waypoints) -> float:
    return max(max(_directed_distances(a, b)), max(_directed_distances(b, a)))


def distinct(a: Waypoints, b: Waypoints) -> bool:
    if a == b:
        return False
    return (any(distance >= DISTINCTNESS_M for distance in _directed_distances(a, b))
            or any(distance >= DISTINCTNESS_M for distance in _directed_distances(b, a)))


def rank_routes(routes: Iterable[MeasuredRoute], preference: Preference) -> tuple[MeasuredRoute, ...]:
    if preference == "shortest":
        def primary(route):
            return route.metrics.length_m

        def secondary(route):
            return -route.metrics.min_clearance_m
    else:
        def primary(route):
            return -route.metrics.min_clearance_m

        def secondary(route):
            return route.metrics.length_m

    ordered = sorted(routes, key=primary)
    ranked = []
    start = 0
    while start < len(ordered):
        anchor = primary(ordered[start])
        end = start + 1
        while end < len(ordered):
            value = primary(ordered[end])
            if value != anchor and value > anchor + PRIMARY_TIE_M:
                break
            end += 1
        ranked.extend(sorted(ordered[start:end], key=lambda r: (
            secondary(r), len(r.waypoints), r.waypoints,
        )))
        start = end
    return tuple(ranked)


def select_distinct(ranked: tuple[MeasuredRoute, ...]) -> tuple[MeasuredRoute, ...]:
    compatible = {}

    def pair(a, b):
        key = (a, b)
        if key not in compatible:
            compatible[key] = distinct(ranked[a].waypoints, ranked[b].waypoints)
        return compatible[key]

    for size in range(min(3, len(ranked)), 0, -1):
        for indices in combinations(range(len(ranked)), size):
            if all(pair(a, b) for a, b in combinations(indices, 2)):
                return tuple(ranked[i] for i in indices)
    return ()


class CandidatePool:
    """Store validated routes for a single effective scene and retain diversity."""

    def __init__(self, scene: Scene, capacity: int = 24):
        if type(capacity) is not int or capacity < 3:
            raise ValueError("Candidate pool must hold at least three routes")
        self._scene = scene
        self.capacity = capacity
        self._routes: dict[Waypoints, MeasuredRoute] = {}

    def add(self, candidates: Iterable[Waypoints]) -> None:
        for path in candidates:
            result = validate_route(path, self._scene)
            if not result.valid or result.waypoints in self._routes:
                continue
            route = MeasuredRoute(result.waypoints, result.metrics)
            self._routes[route.waypoints] = route
            if len(self._routes) > self.capacity:
                ranked = rank_routes(self._routes.values(), self._scene.preference)
                retained = dict.fromkeys((*select_distinct(ranked), *ranked))
                self._routes = {r.waypoints: r for r in list(retained)[:self.capacity]}

    def ranked(self) -> tuple[MeasuredRoute, ...]:
        return rank_routes(self._routes.values(), self._scene.preference)

    def select(self) -> tuple[MeasuredRoute, ...]:
        selected = select_distinct(self.ranked())
        # Diversity can remove the anchor of a primary tie group. Anchor
        # again on the returned subset so its ranks follow the result rules.
        return rank_routes(selected, self._scene.preference)
