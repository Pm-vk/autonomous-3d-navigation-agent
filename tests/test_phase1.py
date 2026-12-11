import math
import random
import unittest
from dataclasses import replace
from pathlib import Path

from nav_agent.domain import Box
from nav_agent.geometry import segment_box_distance
from nav_agent.scene_input import MalformedInput, load_scene, parse_scene
from nav_agent.validation import validate_route

ROOT = Path(__file__).resolve().parents[1]
UNIT_BOX = Box((0, 0, 0), (1, 1, 1))


class GeometryTests(unittest.TestCase):
    def test_intersection_between_clear_endpoints(self):
        self.assertEqual(segment_box_distance((-1, 0.5, 0.5), (2, 0.5, 0.5), UNIT_BOX), 0)

    def test_parallel_pass_at_exact_clearance(self):
        self.assertEqual(segment_box_distance((-2, 1.5, 1), (3, 1.5, 1), UNIT_BOX), 0.5)

    def test_diagonal_corner_minimum_inside_interval(self):
        start, end = (-2, 0, 0.5), (0, -2, 0.5)
        for a, b in ((start, end), (end, start)):
            self.assertAlmostEqual(segment_box_distance(a, b, UNIT_BOX), math.sqrt(2))

    def test_degenerate_segment_and_box(self):
        point = (2, 3, 4)
        self.assertAlmostEqual(segment_box_distance(point, point, UNIT_BOX), math.sqrt(14))
        self.assertEqual(segment_box_distance((-1, 0, 0), (1, 0, 0),
                                              Box((0, 0, 0), (0, 0, 0))), 0)

    def test_random_segments_against_independent_convex_search(self):
        for seed in (812, 2026):
            rng = random.Random(seed)
            for case in range(500):
                start, end, a, b = (
                    tuple(rng.uniform(-20, 20) for _ in range(3)) for _ in range(4)
                )
                box = Box(tuple(map(min, zip(a, b))), tuple(map(max, zip(a, b))))

                def distance_at(t):
                    point = tuple(x + t * (y - x) for x, y in zip(start, end))
                    return math.hypot(*(max(lo - p, p - hi, 0)
                                        for p, lo, hi in zip(point, box.minimum, box.maximum)))

                left, right = 0.0, 1.0
                for _ in range(100):
                    first = left + (right - left) / 3
                    second = right - (right - left) / 3
                    if distance_at(first) <= distance_at(second):
                        right = second
                    else:
                        left = first
                expected = min(distance_at(0), distance_at(1), distance_at((left + right) / 2))
                with self.subTest(seed=seed, case=case):
                    self.assertAlmostEqual(segment_box_distance(start, end, box),
                                           expected, delta=1e-11)


class SceneTests(unittest.TestCase):
    def test_load_supplied_scenes(self):
        for case in "abc":
            with self.subTest(case=case):
                self.assertEqual(load_scene(ROOT / f"datasets/case_{case}.json").id,
                                 case.upper())

    def test_malformed_scene_inputs(self):
        import json

        data = json.loads((ROOT / "datasets/case_a.json").read_text())
        for patch in (
            {"max_distance": 0}, {"clearance": -1}, {"max_altitude": math.inf},
            {"start": [True, 5, 2]}, {"goal": ["9", 5, 2]}, {"start": [1, 2]},
            {"bounds": {"min": [2, 0, 0], "max": [1, 1, 1]}},
            {"obstacles": data["obstacles"] * 2}, {"preference": "unknown"},
        ):
            with self.subTest(patch=patch), self.assertRaises(MalformedInput):
                parse_scene(data | patch)

    def test_outside_endpoint_is_loaded_for_later_infeasibility_proof(self):
        import json

        data = json.loads((ROOT / "datasets/case_a.json").read_text())
        scene = parse_scene(data | {"start": [-1, 0, 0]})
        self.assertIn("bounds", validate_route((scene.start, scene.goal), scene).failed_checks)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.scene = load_scene(ROOT / "datasets/case_a.json")

    def test_unseen_scene_and_full_precision_metrics(self):
        scene = replace(self.scene, id="unseen", obstacles=(), start=(0, 0, 0), goal=(2, 1, 0))
        result = validate_route((scene.start, (1, 1, 0), scene.goal), scene)
        self.assertTrue(result.valid)
        self.assertEqual(result.metrics.length_m, math.sqrt(2) + 1)
        self.assertEqual(result.metrics.min_clearance_m, math.inf)

    def test_route_through_obstacle_is_rejected(self):
        result = validate_route((self.scene.start, self.scene.goal), self.scene)
        self.assertEqual(result.failed_checks, ("obstacle_clearance",))
        self.assertEqual(result.metrics.min_clearance_m, 0)

    def test_zero_clearance_and_positive_requirements_at_tolerance(self):
        for clearance, valid in ((0, True), (1e-6, True), (1.001e-6, False)):
            scene = replace(self.scene, clearance=clearance)
            with self.subTest(clearance=clearance):
                result = validate_route((scene.start, scene.goal), scene)
                self.assertEqual(result.valid, valid)
                self.assertEqual(result.metrics.min_clearance_m, 0)

    def test_invalid_shape_and_endpoint_mismatch(self):
        start, goal = self.scene.start, self.scene.goal
        for route in ([start], [start] * 31, [start, (math.nan, 0, 0), goal]):
            with self.subTest(route=route):
                self.assertEqual(validate_route(route, self.scene).failed_checks, ("waypoints",))
        self.assertIn("endpoints", validate_route((goal, start), self.scene).failed_checks)

    def test_clearance_tolerance(self):
        scene = self.scene
        for offset, expected in ((0, True), (-0.5e-6, True), (-2e-6, False)):
            y = 7.5 + offset
            points = (scene.start, (2, y, 2), (8, y, 2), scene.goal)
            with self.subTest(offset=offset):
                result = validate_route(points, scene)
                self.assertEqual(result.valid, expected)
                self.assertAlmostEqual(result.metrics.min_clearance_m, 0.5 + offset)

    def test_bounds_altitude_and_distance_limits(self):
        scene = replace(self.scene, obstacles=(), max_altitude=4, max_distance=8)
        points = (scene.start, (10.1, 5, 4.1), scene.goal)
        self.assertEqual(validate_route(points, scene).failed_checks,
                         ("bounds", "altitude", "distance"))
        for offset, expected in ((0, True), (0.5e-6, True), (2e-6, False)):
            limited = replace(scene, max_distance=8 - offset)
            with self.subTest(offset=offset):
                self.assertEqual(validate_route((scene.start, scene.goal), limited).valid, expected)


if __name__ == "__main__":
    unittest.main()
