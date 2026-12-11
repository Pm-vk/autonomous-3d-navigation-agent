import copy
import unittest
from fractions import Fraction

from nav_agent.domain import Box
from nav_agent.geometry import segment_box_distance
from scripts.verify_live import (
    ROOT, WORKFLOWS, Draft202012Validator, expected_scene, read, segment_gap2, verify,
)


class IndependentVerificationTests(unittest.TestCase):
    def setUp(self):
        self.validator = Draft202012Validator(read(ROOT / "schema/result.schema.json"))

    def fixture(self, name):
        path = ROOT / "examples/mock_results" / name.replace("result_", "mock_result_")
        return read(path)

    def check(self, name, result):
        return verify(result, expected_scene(name), WORKFLOWS[name][1], self.validator)

    def test_existing_fixtures_and_wall_certificate(self):
        for name in WORKFLOWS:
            with self.subTest(name=name):
                checked = self.check(name, self.fixture(name))
                if name == "result_C.json":
                    self.assertEqual(checked["proof"], "axis 0, plane 5 m, obstacle wall")
                else:
                    self.assertEqual(len(checked["routes"]), 3)

    def test_exact_face_and_interior_vertex_distances(self):
        obstacle = {"min": [0, 0, 0], "max": [1, 1, 1]}
        self.assertEqual(segment_gap2((-1, 0, 0), (2, 0, 0), obstacle), 0)
        self.assertEqual(segment_gap2((-2, 0, 0), (0, -2, 0), obstacle), Fraction(2))
        self.assertEqual(segment_gap2((-1, 2, 1), (2, 2, 1), obstacle), Fraction(1))

    def test_constant_coordinate_does_not_create_spurious_clearance_tie_break(self):
        box = Box((4, 3, 0), (6, 7, 5))
        for y in (2.5, 7.5):
            a, b = (3.699461006503781, y, 2), (9.794423111972709, y, 2)
            self.assertEqual(segment_box_distance(a, b, box), 0.5)

    def test_ignores_validation_flags_and_rejects_bad_metrics_or_rank(self):
        name = "result_A.json"
        result = self.fixture(name)
        stale = copy.deepcopy(result)
        stale["routes"][0]["waypoints"] = [[1, 5, 2], [9, 5, 2]]
        with self.assertRaisesRegex(ValueError, "Continuous clearance"):
            self.check(name, stale)
        stale = copy.deepcopy(result)
        stale["routes"][0]["length_m"] -= 0.01
        with self.assertRaisesRegex(ValueError, "Serialized metrics"):
            self.check(name, stale)
        first, second, third = result["routes"]
        first["rank"], second["rank"] = 2, 1
        result["routes"] = [second, first, third]
        result["recommended_route_id"] = second["id"]
        with self.assertRaisesRegex(ValueError, "Rank differs"):
            self.check(name, result)
