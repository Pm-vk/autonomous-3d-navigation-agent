"""Deterministic route generation strategies."""

import math
from collections.abc import Iterable
from heapq import nsmallest
from itertools import islice, product, zip_longest
from typing import Protocol

from ..domain import TOLERANCE_M, Point, Scene, Waypoints
from .core import PlanningConfig, PlanningResult, SearchContext, astar, simplify


class Planner(Protocol):
    def plan(self, scene: Scene, config: PlanningConfig = PlanningConfig()) -> PlanningResult:
        """Generate candidates using the effective constraints on the immutable scene."""


def _upper(scene: Scene) -> Point:
    x, y, z = scene.bounds.maximum
    return x, y, min(z, scene.max_altitude)


def _length(path: Waypoints) -> float:
    return sum(map(math.dist, path, path[1:]))


def _visibility_points(context: SearchContext, clearance: float) -> tuple[Point, ...]:
    scene = context.scene
    offset = clearance + 4 * TOLERANCE_M
    upper = _upper(scene)

    def around(obstacle):
        box = obstacle.box
        # Corridor-aligned face centers followed by 26 face/edge/corner sites.
        axes = []
        for lo, hi, a, b, low_bound, high_bound in zip(
            box.minimum, box.maximum, scene.start, scene.goal, scene.bounds.minimum, upper
        ):
            middle = min(hi, max(lo, 0.5 * a + 0.5 * b))
            axes.append((min(high_bound, max(low_bound, lo - offset)), middle,
                         min(high_bound, max(low_bound, hi + offset))))
        indices = sorted(product(range(3), repeat=3),
                         key=lambda item: (sum(i != 1 for i in item), item))
        for site in indices[1:]:
            yield tuple(axis[i] for axis, i in zip(axes, site))

    # Prefer obstacles near the direct corridor when the vertex cap is reached.
    # nsmallest avoids materializing a sorted copy of a large obstacle set.
    obstacles = nsmallest(
        context.config.max_visibility_points, scene.obstacles,
        key=lambda obj: context.distance(scene.start, scene.goal, obj.box),
    )
    points = {}
    for layer in zip_longest(*(around(obstacle) for obstacle in obstacles)):
        for point in layer:
            if (point is not None and point not in points and point not in (scene.start, scene.goal)
                    and math.dist(scene.start, point) + math.dist(point, scene.goal)
                    - scene.max_distance <= TOLERANCE_M
                    and context.edge(point, point, clearance)):
                points[point] = None
                if len(points) >= context.config.max_visibility_points:
                    return tuple(points)
    return tuple(points)


def _graph_route(
    context: SearchContext, points: tuple[Point, ...], clearance: float,
    expansion_limit: int, anchor: Point | None = None, penalty: float = 0.0,
) -> Waypoints | None:
    scene = context.scene

    def search(start, goal, limit, nodes):
        vertices = (*points, goal)
        return astar(context, start, goal, lambda _: vertices, clearance, limit, nodes,
                     edge_penalty if penalty else None)

    def edge_penalty(a, b):
        # A surcharge favors edges near the selected corridor anchor while
        # leaving the Euclidean distance heuristic admissible.
        midpoint = tuple(0.5 * x + 0.5 * y for x, y in zip(a, b))
        scale = max(math.dist(scene.start, scene.goal), 1.0)
        return penalty * math.dist(a, b) * min(1.0, math.dist(midpoint, anchor) / scale)

    if anchor is None:
        path = search(scene.start, scene.goal, scene.max_distance, expansion_limit)
    else:
        first = search(scene.start, anchor, scene.max_distance - math.dist(anchor, scene.goal),
                       max(1, expansion_limit // 2))
        if first is None:
            return None
        second = search(anchor, scene.goal, scene.max_distance - _length(first),
                        max(1, expansion_limit - expansion_limit // 2))
        path = None if second is None else first[:-1] + second
    return None if path is None else simplify(path, context, clearance, anchor)


class DirectPlanner:
    def plan(self, scene: Scene, config: PlanningConfig = PlanningConfig()) -> PlanningResult:
        return SearchContext(scene, config).finish(((scene.start, scene.goal),))


class VisibilityPlanner:
    def plan(self, scene: Scene, config: PlanningConfig = PlanningConfig()) -> PlanningResult:
        context = SearchContext(scene, config)
        points = _visibility_points(context, scene.clearance)
        path = _graph_route(context, points, scene.clearance, config.max_expanded_nodes)
        return context.finish(() if path is None else (path,))


_MOVES = tuple(move for move in product((-1, 0, 1), repeat=3) if any(move))


def _grid_route(context: SearchContext, step: float, limit: int) -> Waypoints | None:
    scene = context.scene
    lower = scene.bounds.minimum
    upper = _upper(scene)
    if any(lo > hi for lo, hi in zip(lower, upper)):
        return None
    spans = tuple((hi - lo) / step for lo, hi in zip(lower, upper))
    if any(not math.isfinite(span) or span >= 2**52 for span in spans):
        context.budget_exhausted = True
        return None
    counts = tuple(map(math.ceil, spans))
    start = scene.start
    goal = scene.goal

    def coordinates(index):
        return tuple(min(hi, lo + i * step) for i, lo, hi in zip(index, lower, upper))

    def indices(point):
        return tuple(n if x == hi else max(0, min(n, round((x - lo) / step)))
                     for x, lo, hi, n in zip(point, lower, upper, counts))

    def neighbors(point):
        yield goal
        index = indices(point)
        if point == start:
            yield coordinates(index)
        for delta in _MOVES:
            neighbor = tuple(i + d for i, d in zip(index, delta))
            if all(0 <= i <= n for i, n in zip(neighbor, counts)):
                yield coordinates(neighbor)

    path = astar(context, start, goal, neighbors, scene.clearance, scene.max_distance, limit)
    return None if path is None else simplify(path, context, scene.clearance)


class SparseGridPlanner:
    def plan(self, scene: Scene, config: PlanningConfig = PlanningConfig()) -> PlanningResult:
        context = SearchContext(scene, config)
        paths = {}
        for index, step in enumerate(config.grid_resolutions):
            if context.expanded_nodes >= config.max_expanded_nodes or len(paths) >= config.max_candidates:
                break
            remaining = config.max_expanded_nodes - context.expanded_nodes
            stages = len(config.grid_resolutions) - index
            path = _grid_route(context, step, max(1, remaining // stages))
            if path is not None:
                paths[path] = None
        return context.finish(paths)


class DiversePlanner:
    def plan(self, scene: Scene, config: PlanningConfig = PlanningConfig()) -> PlanningResult:
        context = SearchContext(scene, config)
        points = _visibility_points(context, scene.clearance)
        paths = {}

        def add(path):
            if path is not None:
                paths[path] = None

        attempts = config.max_corridors + 2
        allowance = max(1, config.max_expanded_nodes // attempts)
        add(_graph_route(context, points, scene.clearance, allowance))
        if len(paths) >= config.max_candidates:
            return context.finish(paths)
        midpoint = tuple(0.5 * a + 0.5 * b for a, b in zip(scene.start, scene.goal))

        axes = sorted(range(3), key=lambda axis: abs(scene.goal[axis] - scene.start[axis]))

        def anchors() -> Iterable[Point]:
            # Alternate face-centered detours on all axes, far sites first.
            for fraction in (1.0, 0.5):
                for axis in axes:
                    for wall in (scene.bounds.minimum[axis], _upper(scene)[axis]):
                        point = list(midpoint)
                        point[axis] = (1 - fraction) * midpoint[axis] + fraction * wall
                        yield tuple(point)
            yield from points

        viable = (point for point in dict.fromkeys(anchors())
                  if point not in (scene.start, scene.goal)
                  and context.edge(point, point, scene.clearance)
                  and math.dist(scene.start, point) + math.dist(point, scene.goal)
                  - scene.max_distance <= TOLERANCE_M)
        for anchor in islice(viable, config.max_corridors):
            add(_graph_route(context, points, scene.clearance, allowance, anchor, penalty=0.2))
            if len(paths) >= config.max_candidates or context.expanded_nodes >= config.max_expanded_nodes:
                return context.finish(paths)
        if scene.obstacles:
            target = scene.clearance + 0.3
            extra_points = _visibility_points(context, target)
            add(_graph_route(context, extra_points, target, allowance))
        return context.finish(paths)


class ClearancePlanner:
    def plan(self, scene: Scene, config: PlanningConfig = PlanningConfig()) -> PlanningResult:
        context = SearchContext(scene, config)
        if not scene.obstacles:
            path = _graph_route(context, (), scene.clearance, config.max_expanded_nodes)
            return context.finish(() if path is None else (path,))
        upper = min(context.distance(p, p, obstacle.box)
                    for p in (scene.start, scene.goal) for obstacle in scene.obstacles)
        upper = max(scene.clearance, upper) if math.isfinite(upper) else scene.clearance
        lower = scene.clearance
        paths = {}
        best_path = None
        for index in range(config.clearance_steps):
            if context.expanded_nodes >= config.max_expanded_nodes:
                break
            if index == 0:
                target = lower
            elif index == 1:
                target = upper
            else:
                target = lower + (upper - lower) / 2
            remaining = config.max_expanded_nodes - context.expanded_nodes
            limit = max(1, remaining // (config.clearance_steps - index))
            path = _graph_route(context, _visibility_points(context, target), target, limit)
            if path is None:
                if index != 0:
                    upper = target
            else:
                lower = target
                best_path = path
                paths[path] = None
            if upper - lower <= TOLERANCE_M and best_path is not None:
                break
        def quality(path):
            clearance = min(context.distance(a, b, obstacle.box)
                            for a, b in zip(path, path[1:]) for obstacle in scene.obstacles)
            return -clearance, _length(path), len(path), path

        return context.finish(sorted(paths, key=quality)[:config.max_candidates])
