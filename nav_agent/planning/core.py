"""Planner contracts and invocation-local geometry/search budgets."""

import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop, heappush
from itertools import count

from ..domain import TOLERANCE_M, Box, Point, Scene, Waypoints
from ..geometry import segment_box_distance
from ..validation import inside_bounds


@dataclass(frozen=True, slots=True)
class PlanningConfig:
    grid_resolutions: tuple[float, ...] = (1.0, 0.5, 0.25)
    max_expanded_nodes: int = 2400
    max_search_states: int = 6000
    max_visibility_points: int = 160
    geometry_cache_size: int = 4096
    max_candidates: int = 16
    max_corridors: int = 12
    clearance_steps: int = 6

    def __post_init__(self):
        if (not isinstance(self.grid_resolutions, tuple) or not self.grid_resolutions
                or any(type(step) not in (float, int) or not math.isfinite(step) or step <= 0
                       for step in self.grid_resolutions)
                or any(a <= b for a, b in zip(self.grid_resolutions, self.grid_resolutions[1:]))):
            raise ValueError("grid_resolutions must be positive and strictly decreasing")
        for name in (
            "max_expanded_nodes", "max_search_states", "max_visibility_points",
            "geometry_cache_size", "max_candidates", "max_corridors", "clearance_steps",
        ):
            value = getattr(self, name)
            if type(value) is not int or value < (0 if name == "geometry_cache_size" else 1):
                raise ValueError(f"Invalid {name}")


@dataclass(frozen=True, slots=True)
class PlanningDiagnostics:
    expanded_nodes: int
    collision_checks: int
    broad_phase_checks: int
    geometry_cache_hits: int
    peak_search_states: int
    budget_exhausted: bool


@dataclass(frozen=True, slots=True)
class PlanningResult:
    candidates: tuple[Waypoints, ...]
    diagnostics: PlanningDiagnostics


class SearchContext:
    def __init__(self, scene: Scene, config: PlanningConfig):
        self.scene = scene
        self.config = config
        self.expanded_nodes = 0
        self.collision_checks = 0
        self.broad_phase_checks = 0
        self.peak_search_states = 0
        self.budget_exhausted = False
        self._distance = lru_cache(maxsize=config.geometry_cache_size)(self._measure)

    def _measure(self, a: Point, b: Point, box: Box) -> float:
        self.collision_checks += 1
        return segment_box_distance(a, b, box)

    def distance(self, a: Point, b: Point, box: Box) -> float:
        a, b = sorted((a, b))
        return self._distance(a, b, box)

    def edge(self, a: Point, b: Point, clearance: float) -> bool:
        if any(not inside_bounds(point, self.scene)
               or point[2] - self.scene.max_altitude > TOLERANCE_M for point in (a, b)):
            return False
        if clearance <= TOLERANCE_M:
            return True
        a, b = sorted((a, b))
        lower = tuple(map(min, zip(a, b)))
        upper = tuple(map(max, zip(a, b)))
        for obstacle in self.scene.obstacles:
            box = obstacle.box
            self.broad_phase_checks += 1
            bound = math.hypot(*(max(lo - hi_box, lo_box - hi, 0.0)
                                 for lo, hi, lo_box, hi_box
                                 in zip(lower, upper, box.minimum, box.maximum)))
            # Leave a tolerance margin around the threshold before pruning.
            if bound >= clearance + TOLERANCE_M:
                continue
            if clearance - self._distance(a, b, box) > TOLERANCE_M:
                return False
        return True

    def diagnostics(self) -> PlanningDiagnostics:
        return PlanningDiagnostics(
            self.expanded_nodes, self.collision_checks, self.broad_phase_checks,
            self._distance.cache_info().hits, self.peak_search_states, self.budget_exhausted,
        )

    def finish(self, paths: Iterable[Waypoints]) -> PlanningResult:
        return PlanningResult(tuple(paths), self.diagnostics())


def astar(
    context: SearchContext, start: Point, goal: Point,
    neighbors: Callable[[Point], Iterable[Point]], clearance: float,
    distance_limit: float, expansion_limit: int,
    edge_penalty: Callable[[Point, Point], float] | None = None,
) -> Waypoints | None:
    """Bound the queue, discovered states and total expansions.

    One label per point is exact for distance-only search. With corridor
    penalties a label with lower weighted cost can use more physical distance,
    so the penalized search is a heuristic candidate generator.
    """
    if (math.dist(start, goal) - distance_limit > TOLERANCE_M
            or not context.edge(start, start, clearance)
            or not context.edge(goal, goal, clearance)):
        return None
    if start == goal:
        return start, goal
    serial = count()
    queue = [(math.dist(start, goal), next(serial), 0.0, 0.0, start)]
    best = {start: 0.0}
    parents = {start: None}
    closed = set()
    stop = min(context.config.max_expanded_nodes, context.expanded_nodes + expansion_limit)
    while queue:
        _, _, cost, length, point = heappop(queue)
        if cost != best[point] or point in closed:
            continue
        if point == goal:
            route = []
            while point is not None:
                route.append(point)
                point = parents[point]
            return tuple(reversed(route))
        if context.expanded_nodes >= stop:
            context.budget_exhausted = True
            return None
        closed.add(point)
        context.expanded_nodes += 1
        for neighbor in neighbors(point):
            if neighbor == point or neighbor in closed:
                continue
            step = math.dist(point, neighbor)
            new_length = length + step
            heuristic = math.dist(neighbor, goal)
            if new_length + heuristic - distance_limit > TOLERANCE_M:
                continue
            new_cost = cost + step
            if edge_penalty is not None:
                new_cost += edge_penalty(point, neighbor)
            if new_cost >= best.get(neighbor, math.inf):
                continue
            if not context.edge(point, neighbor, clearance):
                continue
            if len(queue) >= context.config.max_search_states or (
                neighbor not in best and len(best) >= context.config.max_search_states
            ):
                context.budget_exhausted = True
                continue
            best[neighbor] = new_cost
            parents[neighbor] = point
            heappush(queue, (new_cost + heuristic, next(serial), new_cost, new_length, neighbor))
            context.peak_search_states = max(context.peak_search_states, len(best), len(queue))
    return None


def simplify(
    path: Waypoints, context: SearchContext, clearance: float,
    anchor: Point | None = None,
) -> Waypoints | None:
    """Find a minimum-link subsequence using certified shortcuts."""
    if len(path) == 2:
        return path if context.edge(*path, clearance) else None
    if anchor is not None and anchor in path[1:-1]:
        index = path.index(anchor, 1)
        before = simplify(path[:index + 1], context, clearance)
        after = simplify(path[index:], context, clearance)
        if before is not None and after is not None and len(before) + len(after) <= 31:
            return before[:-1] + after
        return None
    last = len(path) - 1
    if context.edge(path[0], path[last], clearance):
        return path[0], path[last]
    # Bound smoothing work for very long search paths. Ordinary paths use
    # every forward shortcut; long paths also try a sparse set of skip lengths.
    links = {last: (0, last)}
    for i in range(last - 1, -1, -1):
        if last <= 128:
            destinations: Iterator[int] = iter(range(i + 1, last + 1))
        else:
            destinations = iter(sorted({i + 1, last, *(min(i + 2**k, last)
                                                       for k in range(1, last.bit_length()))}))
        options = (
            (links[j][0] + 1, j) for j in destinations
            if j in links and links[j][0] < 29 and context.edge(path[i], path[j], clearance)
        )
        best = min(options, default=None, key=lambda option: (option[0], -option[1]))
        if best is not None:
            links[i] = best
    if 0 not in links:
        return None
    route = [path[0]]
    i = 0
    while i != last:
        i = links[i][1]
        route.append(path[i])
    return tuple(route)
