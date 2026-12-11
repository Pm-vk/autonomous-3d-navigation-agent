"""Run with python3 -m benchmarks.planning."""

import argparse
import platform
import random
import statistics
import time
import tracemalloc
from dataclasses import replace
from itertools import combinations
from pathlib import Path

from nav_agent.domain import Box, Obstacle, Scene
from nav_agent.infeasibility import prove_infeasible
from nav_agent.planning import (
    ClearancePlanner, DirectPlanner, DiversePlanner, PlanningConfig, SparseGridPlanner,
    VisibilityPlanner,
)
from nav_agent.route_selection import CandidatePool, sampled_route_distance
from nav_agent.scene_input import load_scene
from nav_agent.validation import validate_route


def synthetic_scene(count: int, barrier: bool = False) -> Scene:
    rng = random.Random(812)
    middle = Obstacle("central", Box((13, 8, 0), (17, 12, 7)))
    if barrier:
        middle = Obstacle("wall", Box((13, 0, 0), (17, 20, 10)))
    obstacles = [middle]
    for index in range(1, count):
        x = rng.uniform(2, 27)
        y = rng.choice((rng.uniform(1, 5), rng.uniform(15, 18)))
        z = rng.uniform(0, 3)
        obstacles.append(Obstacle(f"box-{index}", Box((x, y, z), (x + 0.7, y + 0.6, z + 0.9))))
    return Scene(
        f"synthetic-{count}", Box((0, 0, 0), (30, 20, 12)), (2, 10, 3), (28, 10, 3),
        10, 55, 0.5, tuple(obstacles),
    )


def measure(scene, planner, config, repeats):
    measurements = []
    for _ in range(repeats):
        start = time.perf_counter()
        result = planner.plan(scene, config)
        measurements.append((time.perf_counter() - start) * 1000)
    tracemalloc.start()
    try:
        traced_result = planner.plan(scene, config)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert traced_result == result

    # Classification and independent validation are outside the timed planner.
    valid = sum(validate_route(path, scene).valid for path in result.candidates)
    proof = prove_infeasible(scene)
    if valid and proof:
        raise AssertionError(f"Planner contradicted proof: {proof}")
    status = "feasible" if valid else "infeasible" if proof else "unresolved"
    data = result.diagnostics
    return (
        status, statistics.median(measurements), data.expanded_nodes,
        data.collision_checks, data.broad_phase_checks, len(result.candidates),
        valid, peak / 1024, data.budget_exhausted,
    )


def public_metrics():
    datasets = Path(__file__).resolve().parents[1] / "datasets"
    for case in "abc":
        scene = load_scene(datasets / f"case_{case}.json")
        proof = prove_infeasible(scene)
        if proof:
            print(f"{scene.id}: {proof.code}. {proof.reason}")
            continue
        candidates = []
        for planner in (
            DirectPlanner(), VisibilityPlanner(), DiversePlanner(), ClearancePlanner(),
            SparseGridPlanner(),
        ):
            result = planner.plan(scene)
            for path in result.candidates:
                if not validate_route(path, scene).valid and not isinstance(planner, DirectPlanner):
                    raise AssertionError(f"{type(planner).__name__} returned an invalid route")
            candidates.extend(result.candidates)
        for preference in ("shortest", "clearance") if case == "b" else ("shortest",):
            pool = CandidatePool(replace(scene, preference=preference))
            pool.add(candidates)
            routes = pool.select()
            print(f"{scene.id} ({preference})")
            for route in routes:
                print(f"  {route.metrics.length_m:.6f} m length, "
                      f"{route.metrics.min_clearance_m:.6f} m clearance, "
                      f"{len(route.waypoints)} waypoints")
            distances = (sampled_route_distance(a.waypoints, b.waypoints)
                         for a, b in combinations(routes, 2))
            print("  Pairwise separation (m):", ", ".join(f"{d:.6f}" for d in distances))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--public", action="store_true", help="measure public case routes")
    args = parser.parse_args()
    if args.public:
        public_metrics()
        return
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    config = PlanningConfig(max_expanded_nodes=400, max_search_states=600,
                            max_visibility_points=64, geometry_cache_size=512,
                            max_corridors=6, max_candidates=8)
    print(f"Python {platform.python_version()} on {platform.platform()} ({args.repeats} repeats)")
    print("obstacles,strategy,outcome,median_ms,expanded,exact_box_checks,broad_phase_checks,"
          "candidates,valid,peak_kib,budget_cut")
    for count in (1, 10, 50, 100):
        for label, planner, barrier, options in (
            ("diverse", DiversePlanner(), False, config),
            ("grid-wall", SparseGridPlanner(), True, config),
            ("grid-tight-budget", SparseGridPlanner(), False,
             replace(config, max_expanded_nodes=1)),
        ):
            data = measure(synthetic_scene(count, barrier), planner, options, args.repeats)
            status, latency, expanded, checks, broad, candidates, valid, peak, cut = data
            print(f"{count},{label},{status},{latency:.2f},{expanded},{checks},{broad},"
                  f"{candidates},{valid},{peak:.1f},{cut}")


if __name__ == "__main__":
    main()
