import math
import random
import unittest
from dataclasses import replace
from itertools import combinations, permutations
from pathlib import Path
from unittest.mock import patch

from nav_agent.domain import Box, Obstacle, Scene
from nav_agent.geometry import segment_box_distance
from nav_agent.infeasibility import prove_infeasible
from nav_agent.planning import (
    ClearancePlanner, DirectPlanner, DiversePlanner, PlanningConfig,
    SparseGridPlanner, VisibilityPlanner,
)
from nav_agent.planning.core import SearchContext, simplify
from nav_agent.route_selection import (
    CandidatePool, MeasuredRoute, distinct, rank_routes, sample_route,
    sampled_route_distance, select_distinct,
)
from nav_agent.scene_input import load_scene
from nav_agent.validation import RouteMetrics, validate_route

ROOT = Path(__file__).resolve().parents[1]


def public(case):
    return load_scene(ROOT / f"datasets/case_{case}.json")


def passage():
    return Scene(
        "passage", Box((-4.7, -3, -1), (5.3, 3, 1)),
        (-3.58, 0.36, -0.13), (4.02, 0.36, 0.17), 0.2, 15, 0.2,
        (
            Obstacle("lower", Box((-1, -3, -1), (1, 0.13, 1))),
            Obstacle("upper", Box((-1, 0.59, -1), (1, 3, 1))),
            Obstacle("entry", Box((-2.6, 0.25, -1), (-2.3, 0.65, 1))),
        ),
    )


class PlannerTests(unittest.TestCase):
    def assert_candidates_valid(self, result, scene):
        self.assertTrue(result.candidates)
        for candidate in result.candidates:
            check = validate_route(candidate, scene)
            self.assertTrue(check.valid, (candidate, check))
            self.assertLessEqual(len(candidate), 30)

    def test_direct_invalid_candidate_is_available_for_validation(self):
        scene = public("a")
        result = DirectPlanner().plan(scene)
        self.assertEqual(result.candidates, ((scene.start, scene.goal),))
        self.assertEqual(validate_route(result.candidates[0], scene).failed_checks,
                         ("obstacle_clearance",))

    def test_public_a_three_distinct_and_deterministic(self):
        scene = public("a")
        result = DiversePlanner().plan(scene)
        self.assertEqual(result, DiversePlanner().plan(scene))
        self.assert_candidates_valid(result, scene)
        pool = CandidatePool(scene)
        pool.add(result.candidates)
        selected = pool.select()
        self.assertEqual(len(selected), 3)
        for a, b in combinations(selected, 2):
            self.assertGreaterEqual(sampled_route_distance(a.waypoints, b.waypoints), 1.5)

    def test_public_b_respects_altitude_and_obstacles(self):
        scene = public("b")
        for planner in (VisibilityPlanner(), DiversePlanner(), ClearancePlanner()):
            with self.subTest(planner=type(planner)):
                self.assert_candidates_valid(planner.plan(scene), scene)
        baseline = VisibilityPlanner().plan(scene).candidates[0]
        clearance = ClearancePlanner().plan(scene).candidates[0]
        self.assertGreater(validate_route(clearance, scene).metrics.min_clearance_m,
                           validate_route(baseline, scene).metrics.min_clearance_m)

    def test_clearance_search_with_unreachable_endpoint_upper_bound(self):
        scene = replace(public("b"), max_distance=12)
        baseline = VisibilityPlanner().plan(scene).candidates[0]
        result = ClearancePlanner().plan(scene)
        self.assert_candidates_valid(result, scene)
        self.assertGreater(validate_route(result.candidates[0], scene).metrics.min_clearance_m,
                           validate_route(baseline, scene).metrics.min_clearance_m)

    def test_grid_refines_through_unseen_narrow_noninteger_passage(self):
        scene = passage()
        config = PlanningConfig(grid_resolutions=(1.0, 0.17, 0.09), max_expanded_nodes=4000)
        self.assertFalse(SparseGridPlanner().plan(
            scene, replace(config, grid_resolutions=(1.0,))).candidates)
        self.assert_candidates_valid(SparseGridPlanner().plan(scene, config), scene)

    def test_obstacle_free_and_endpoint_off_grid(self):
        scene = replace(passage(), obstacles=())
        for planner in (DirectPlanner(), VisibilityPlanner(), SparseGridPlanner(), ClearancePlanner()):
            with self.subTest(planner=type(planner)):
                result = planner.plan(scene)
                self.assert_candidates_valid(result, scene)
                self.assertEqual(result.candidates, ((scene.start, scene.goal),))

    def test_visibility_bypass_above_and_below(self):
        base = public("a")
        slab = Obstacle("slab", Box((4, 0, 3), (6, 10, 6)))
        for start_z, altitude, passes in (
            (5.5, 9, lambda p: p[2] >= 6.5),
            (3.5, 5, lambda p: p[2] <= 2.5),
        ):
            start, goal = (*base.start[:2], start_z), (*base.goal[:2], start_z)
            scene = replace(base, start=start, goal=goal, obstacles=(slab,), max_altitude=altitude)
            result = VisibilityPlanner().plan(scene)
            self.assert_candidates_valid(result, scene)
            self.assertTrue(any(passes(p) for p in result.candidates[0]))

    def test_budget_cap_and_no_proof_from_search_failure(self):
        scene = public("a")
        config = PlanningConfig(max_expanded_nodes=1, max_search_states=2,
                                geometry_cache_size=2)
        result = SparseGridPlanner().plan(scene, config)
        self.assertFalse(result.candidates)
        self.assertTrue(result.diagnostics.budget_exhausted)
        self.assertEqual(result.diagnostics.expanded_nodes, 1)
        self.assertLessEqual(result.diagnostics.peak_search_states, 2)
        self.assertIsNone(prove_infeasible(scene))

    def test_distance_limit_and_cache_are_scene_local(self):
        scene = public("a")
        blocked = replace(scene, max_distance=8.5)
        planner = VisibilityPlanner()
        first = planner.plan(scene)
        self.assertFalse(planner.plan(blocked).candidates)
        self.assertEqual(planner.plan(scene), first)
        self.assert_candidates_valid(first, scene)

    def test_broad_phase_matches_exhaustive_geometry(self):
        scene = public("b")
        context = SearchContext(scene, PlanningConfig(geometry_cache_size=3))
        rng = random.Random(92027)
        for _ in range(100):
            a, b = (tuple(rng.uniform(0, upper) for upper in (10, 10, 4))
                    for _ in range(2))
            threshold = rng.uniform(0, 2)
            expected = all(threshold - segment_box_distance(a, b, obstacle.box) <= 1e-6
                           for obstacle in scene.obstacles)
            self.assertEqual(context.edge(a, b, threshold), expected)
        self.assertGreater(context.diagnostics().broad_phase_checks,
                           context.diagnostics().collision_checks)

    def test_candidate_and_cache_limits(self):
        scene = public("a")
        config = PlanningConfig(max_candidates=1, geometry_cache_size=1)
        for planner in (DiversePlanner(), SparseGridPlanner(), ClearancePlanner()):
            self.assertLessEqual(len(planner.plan(scene, config).candidates), 1)
        with self.assertRaises(ValueError):
            PlanningConfig(grid_resolutions=(0.5, 1.0))

    def test_smoothing_exact_shortcuts_and_anchor_protection(self):
        scene = public("a")
        routed = VisibilityPlanner().plan(scene).candidates[0]
        path = tuple(point for point in routed for _ in range(10))
        context = SearchContext(scene, PlanningConfig())
        reduced = simplify(path, context, scene.clearance, routed[1])
        self.assertIn(routed[1], reduced)
        self.assertLessEqual(len(reduced), 30)
        self.assertTrue(validate_route(reduced, scene).valid)
        self.assertFalse(context.edge(scene.start, scene.goal, scene.clearance))

    def test_smoothing_rejects_overlength_chain_instead_of_truncating(self):
        class AdjacentEdges:
            def edge(self, a, b, clearance):
                return abs(a[0] - b[0]) == 1

        path = tuple((i, 0, 0) for i in range(31))
        self.assertIsNone(simplify(path, AdjacentEdges(), 0))


class ProofTests(unittest.TestCase):
    def test_public_c_is_proven_and_no_generated_detours(self):
        scene = public("c")
        self.assertEqual(prove_infeasible(scene).code, "WALL_SEPARATES_START_GOAL")
        self.assertFalse(VisibilityPlanner().plan(scene).candidates)

    def test_walls_on_all_axes_and_altitude_cap(self):
        for axis in range(3):
            a, b = [0.0] * 3, [0.0] * 3
            a[axis], b[axis] = -2, 2
            lo, hi = [-3.0] * 3, [3.0] * 3
            lo[axis], hi[axis] = -0.2, 0.2
            if axis != 2:
                hi[2] = 1
            scene = Scene("wall", Box((-3, -3, -3), (3, 3, 3)), tuple(a), tuple(b),
                          1 if axis != 2 else 3, 30, 0.5,
                          (Obstacle("barrier", Box(tuple(lo), tuple(hi))),))
            with self.subTest(axis=axis):
                proof = prove_infeasible(scene)
                self.assertEqual(proof.code, "WALL_SEPARATES_START_GOAL")
                self.assertIn("xyz"[axis] + "=", proof.reason)
                self.assertIsNone(prove_infeasible(replace(scene, clearance=0)))
                if axis != 2:
                    self.assertIsNone(prove_infeasible(replace(scene, max_altitude=3)))

    def test_inflated_aabb_corner_gap_does_not_certify_a_wall(self):
        scene = Scene("corner", Box((-3, 0, 0), (3, 2, 2)), (-2, 2, 2), (2, 2, 2),
                      2, 10, 0.5, (Obstacle("gap", Box((-1, 0, 0), (1, 1.6, 1.6))),))
        self.assertTrue(validate_route((scene.start, scene.goal), scene).valid)
        self.assertIsNone(prove_infeasible(scene))

    def test_exact_clearance_cross_section_tangent_and_endpoint_failures(self):
        scene = replace(public("c"), obstacles=(Obstacle("wall", Box((4, 0, 0), (6, 9.5, 10))),))
        self.assertIsNone(prove_infeasible(scene))
        self.assertEqual(prove_infeasible(replace(scene, goal=(5, 5, 2))).code,
                         "START_OR_GOAL_INVALID")
        self.assertEqual(prove_infeasible(replace(scene, max_distance=7.9)).code,
                         "DISTANCE_LIMIT")
        self.assertIsNone(prove_infeasible(replace(scene, max_distance=8 - 0.5e-6)))


class SelectionTests(unittest.TestCase):
    def test_sampling_endpoints_split_segments_and_reversal(self):
        a = ((0, 0, 0), (1.013, 0, 0))
        b = ((0, 0, 0), (0.193, 0, 0), (1.013, 0, 0))
        samples = tuple(sample_route(b))
        self.assertEqual(samples[0], b[0])
        self.assertEqual(samples[-1], b[-1])
        self.assertAlmostEqual(samples[10][0], 0.20)
        self.assertAlmostEqual(sampled_route_distance(a, b), 0, delta=1e-12)
        self.assertFalse(distinct(a, a))
        self.assertFalse(distinct(a, a[::-1]))

    def test_threshold_in_both_directions_and_memory_fallback(self):
        base = ((0, 0, 0), (1, 0, 0))
        for y, expected in ((1.49999, False), (1.5, True), (1.50001, True)):
            target = ((0, y, 0), (1, y, 0))
            self.assertEqual(distinct(base, target), expected)
            self.assertEqual(distinct(target, base), expected)
            with patch("nav_agent.route_selection.MAX_INDEXED_SAMPLES", 3):
                self.assertAlmostEqual(sampled_route_distance(base, target), y)
        detour = ((0, 0, 0), (0.5, 2, 0), (1, 0, 0))
        self.assertTrue(distinct(base, detour))
        self.assertTrue(distinct(detour, base))

    def test_index_matches_exhaustive_nearest_neighbors(self):
        a = ((0, 0, 0), (0.31, 0.8, 0.38), (1.1, 0, 0))
        b = ((0, 0, 0), (0.7, -0.6, 0.3), (1.1, 0, 0))
        source, target = tuple(sample_route(a)), tuple(sample_route(b))

        def directed(first, second):
            return max(min(math.dist(x, y) for y in second) for x in first)

        expected = max(directed(source, target), directed(target, source))
        with patch("nav_agent.route_selection.cKDTree", None):
            self.assertAlmostEqual(sampled_route_distance(a, b), expected, delta=1e-12)

    def test_find_three_when_first_rank_blocks_compatible_triple(self):
        routes = tuple(
            MeasuredRoute(((0, y, z), (1, y, z)), RouteMetrics(index + 1, 0.5))
            for index, (y, z) in enumerate(((0, 0), (1.3, 0), (-0.65, 1.126), (-0.65, -1.126)))
        )
        self.assertEqual(select_distinct(routes), routes[1:])

    def test_ranks_reanchor_after_diversity_removes_the_primary_anchor(self):
        a, b, c, d = (
            MeasuredRoute(((0, y, z), (1, y, z)), RouteMetrics(length, clearance))
            for (y, z), (length, clearance) in zip(
                ((0, 0), (1.3, 0), (-0.65, 1.126), (-0.65, -1.126)),
                ((5, 1), (5.0009, 0.8), (5.0017, 2), (8, 0.5)),
            )
        )
        pool = CandidatePool(public("a"))
        ordered = rank_routes((a, b, c, d), "shortest")
        self.assertEqual(ordered, (a, b, c, d))
        self.assertEqual(select_distinct(ordered), (b, c, d))
        with patch.object(pool, "ranked", return_value=ordered):
            self.assertEqual(pool.select(), (c, b, d))

    def test_ranking_anchored_ties_secondary_waypoints_and_lexical_order(self):
        paths = [((0, i, 0), (1, i, 0)) for i in range(4)]
        a, b, c, d = (
            MeasuredRoute(path, RouteMetrics(length, clearance))
            for path, (length, clearance) in zip(paths, ((5, 1), (5.001, 2), (5.0018, 3), (8, 3)))
        )
        for ordering in permutations((a, b, c, d)):
            self.assertEqual(rank_routes(ordering, "shortest"), (b, a, c, d))
            self.assertEqual(rank_routes(ordering, "clearance"), (c, d, b, a))
        long = MeasuredRoute((*a.waypoints[:1], (0.5, 0, 0), *a.waypoints[1:]), a.metrics)
        lexical = MeasuredRoute(paths[1], a.metrics)
        self.assertEqual(rank_routes((long, lexical, a), "shortest"), (a, lexical, long))
        infinite = MeasuredRoute(a.waypoints, RouteMetrics(1, math.inf))
        self.assertEqual(rank_routes((b, infinite), "clearance")[0], infinite)

    def test_pool_validates_and_enforces_capacity(self):
        scene = public("a")
        pool = CandidatePool(scene, capacity=3)
        pool.add((DirectPlanner().plan(scene).candidates[0],))
        self.assertFalse(pool.ranked())
        pool.add(DiversePlanner().plan(scene).candidates)
        self.assertEqual(len(pool.ranked()), 3)
        self.assertEqual(len(pool.select()), 3)


if __name__ == "__main__":
    unittest.main()
