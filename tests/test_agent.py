import json
import math
import tempfile
import unittest
from dataclasses import replace
from itertools import count
from pathlib import Path

from nav_agent.agent.provider import ProviderFailure, ScriptedProvider, ToolCall
from nav_agent.agent.result import UNBOUNDED_CLEARANCE_M
from nav_agent.agent.runner import AgentConfig, NavigationAgent
from nav_agent.agent.state import DirectoryObstacles, TransientToolFailure
from nav_agent.planning import DirectPlanner, PlanningDiagnostics, PlanningResult
from nav_agent.route_selection import distinct
from nav_agent.scene_input import load_scene
from nav_agent.validation import validate_route

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "datasets"
SCHEMA = json.loads((ROOT / "schema/result.schema.json").read_text())
DIAGNOSTICS = PlanningDiagnostics(0, 0, 0, 0, 0, False)
IDS = count()


def call(name, **arguments):
    return ToolCall(f"call_{next(IDS)}", name, json.dumps(arguments))


def generate(strategy):
    return call("generate_routes", strategy=strategy)


class FeedbackScript(ScriptedProvider):
    """Also capture the actual input messages for feedback and protocol assertions."""

    def __init__(self, script):
        super().__init__(script)
        self.messages = []

    def complete(self, messages, tools):
        self.messages.append(messages)
        return super().complete(messages, tools)

    def replies(self):
        return [json.loads(message.content) for message in self.messages[-1]
                if message.role == "tool"]


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.scene = load_scene(DATA / "case_a.json")
        self.events = []
        self.delays = []
        self.loader = DirectoryObstacles(DATA)

    def execute(self, script, *, request="Find three routes and recommend the shortest.",
                scene=None, **options):
        self.provider = FeedbackScript(script)
        outcome = NavigationAgent(
            self.provider, event_sink=self.events.append, sleeper=self.delays.append, **options
        ).run(request, scene or self.scene, obstacle_loader=self.loader)
        self.assert_result(outcome)
        return outcome

    def assert_result(self, outcome):
        result = outcome.result
        json.dumps(result, allow_nan=False)
        if Draft202012Validator is not None:
            Draft202012Validator(SCHEMA).validate(result)
        self.assertTrue(set(SCHEMA["required"]) <= result.keys())
        self.assertLessEqual(result["attempts"], 12)
        routes = result["routes"]
        self.assertEqual(result["recommended_route_id"], routes[0]["id"] if routes else None)
        for index, route in enumerate(routes, 1):
            self.assertEqual(route["rank"], index)
            self.assertTrue(validate_route(route["waypoints"], outcome.effective_scene).valid)
        for i, a in enumerate(routes):
            for b in routes[i + 1:]:
                self.assertTrue(distinct(a["waypoints"], b["waypoints"]))
        self.assertEqual(self.events[-1]["status"], result["status"])

    def test_required_mock_session_and_actual_feedback(self):
        a = self.execute([
            (call("inspect_scene"), generate("direct")),
            (call("validate_route", candidate_id="C1_1"), generate("diverse")),
            (call("get_valid_routes"), call("finalize_result")),
        ])
        self.assertEqual((a.result["status"], a.result["attempts"]), ("ok", 2))
        self.assertTrue(any(event["event"] == "candidate_rejected" for event in self.events))
        self.assertTrue(any(reply.get("failed_checks") == ["obstacle_clearance"]
                            for reply in self.provider.replies()))
        self.assertEqual(a.result["request"], "Find three routes and recommend the shortest.")

        b = self.execute([
            (call("update_constraints", obstacle_case="B", max_altitude=4), generate("direct")),
            (generate("diverse"), call("finalize_result")),
        ], request="Use case B obstacles and limit altitude to 4 m.", scene=a.effective_scene)
        case_b = load_scene(DATA / "case_b.json")
        self.assertEqual(b.effective_scene, replace(a.effective_scene, max_altitude=4,
                                                   obstacles=case_b.obstacles))
        self.assertEqual(b.result["status"], "ok")
        self.assertEqual(b.result["constraints_applied"]["obstacle_ids"],
                         [obstacle.id for obstacle in case_b.obstacles])

        clearance = self.execute([
            (call("update_constraints", preference="clearance"), generate("clearance")),
            (generate("diverse"), call("finalize_result")),
        ], request="Now find the route with the greatest clearance among the feasible routes.",
            scene=b.effective_scene)
        self.assertEqual(clearance.effective_scene, replace(b.effective_scene, preference="clearance"))
        self.assertEqual(clearance.result["status"], "ok")
        best = clearance.result["routes"][0]["min_clearance_m"]
        self.assertGreater(best, b.result["routes"][0]["min_clearance_m"])
        self.assertGreaterEqual(best, max(r["min_clearance_m"] for r in clearance.result["routes"]))

        c = self.execute([(call("check_infeasibility"), call("finalize_result"))],
                         scene=load_scene(DATA / "case_c.json"))
        self.assertEqual((c.result["status"], c.result["attempts"]), ("infeasible", 0))
        self.assertEqual(c.result["shortfall"]["code"], "WALL_SEPARATES_START_GOAL")

    def test_valid_routes_and_deterministic_recommendation(self):
        script = [(generate("diverse"), call("finalize_result"))]
        first = self.execute(script)
        second = self.execute(script)
        self.assertEqual(first.result, second.result)
        self.assertNotEqual(first.request_id, second.request_id)

    def test_valid_candidates_are_revalidated_and_old_ids_invalidated(self):
        outcome = self.execute([
            (generate("diverse"), call("update_constraints", max_distance=8.01),
             call("validate_route", candidate_id="C1_1"), call("get_valid_routes"),
             call("finalize_result")),
            (call("inspect_constraints"),),
        ], config=AgentConfig(max_turns=2))
        replies = self.provider.replies()
        self.assertIn({"error": "INVALID_ARGUMENTS", "message": "Unknown or stale candidate ID."},
                      replies)
        self.assertIn({"distinct_count": 0, "routes": []}, replies)
        self.assertEqual(outcome.result["attempts"], 1)
        self.assertEqual(outcome.result["status"], "error")

    def test_preference_only_retains_valid_geometry(self):
        outcome = self.execute([
            (generate("diverse"), call("update_constraints", preference="clearance"),
             call("get_valid_routes"), call("finalize_result")),
        ])
        self.assertEqual(outcome.result["status"], "ok")
        self.assertEqual(outcome.result["preference"], "clearance")

    def test_partial_and_not_found_consume_exactly_twelve(self):
        for scene, status in ((self.scene, "not_found"), (replace(self.scene, obstacles=()), "partial")):
            with self.subTest(status=status):
                outcome = self.execute([tuple(generate("direct") for _ in range(16))], scene=scene)
                self.assertEqual((outcome.result["status"], outcome.result["attempts"]), (status, 12))
                self.assertEqual(outcome.tool_calls, 16)
                self.assertEqual(outcome.result["shortfall"]["kind"], "budget_exhausted")
                if status == "partial":
                    self.assertEqual(outcome.result["routes"][0]["min_clearance_m"], UNBOUNDED_CLEARANCE_M)
                    self.assertTrue(math.isfinite(UNBOUNDED_CLEARANCE_M))

    def test_budget_is_not_reset_by_constraint_update(self):
        outcome = self.execute([
            tuple(generate("direct") for _ in range(8)),
            (call("update_constraints", max_distance=20), *(generate("direct") for _ in range(6))),
        ])
        self.assertEqual(outcome.result["attempts"], 12)
        self.assertEqual(outcome.result["constraints_applied"]["max_distance"], 20)

    def test_invalid_arguments_unknown_tool_and_premature_finalize_recover(self):
        outcome = self.execute([
            (call("finalize_result"), call("unknown_action"), generate("x"),
             ToolCall("malformed", "inspect_scene", "{"), call("inspect_scene", extra=True),
             ToolCall("duplicate_arguments", "update_constraints",
                      '{"max_altitude":4,"max_altitude":10}'),
             call("update_constraints", clearance=float("nan")),
             call("update_constraints", max_altitude=True)),
            (generate("diverse"), call("finalize_result")),
        ])
        replies = self.provider.replies()
        self.assertFalse(replies[0]["ready"])
        self.assertEqual(replies[1]["error"], "UNKNOWN_TOOL")
        self.assertTrue(all(reply["error"] == "INVALID_ARGUMENTS" for reply in replies[2:]))
        self.assertEqual((outcome.result["status"], outcome.result["attempts"]), ("ok", 1))

    def test_atomic_patch_updates_endpoints_distance_and_clearance(self):
        outcome = self.execute([
            (call("update_constraints", max_altitude=1, obstacle_case="missing"),
             call("update_constraints", start=[1, 4, 2], goal=[9, 4, 2],
                  max_distance=21, clearance=0.6), generate("diverse")),
            (call("finalize_result"),),
        ], config=AgentConfig(max_turns=2))
        self.assertEqual(outcome.effective_scene, replace(self.scene, start=(1, 4, 2), goal=(9, 4, 2),
                                                         max_distance=21, clearance=0.6))
        self.assertEqual(self.provider.replies()[0]["error"], "INVALID_ARGUMENTS")

    def test_obstacle_replacement_and_path_containment(self):
        outcome = self.execute([
            (call("load_obstacles", case_id="../b"), call("load_obstacles", case_id="b"),
             call("inspect_constraints")),
            (generate("diverse"), call("finalize_result")),
        ])
        self.assertEqual(outcome.effective_scene.max_altitude, self.scene.max_altitude)
        self.assertEqual(outcome.effective_scene.obstacles, load_scene(DATA / "case_b.json").obstacles)
        self.assertEqual(self.provider.replies()[0]["error"], "INVALID_ARGUMENTS")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "case_b.json"
            path.symlink_to(DATA / "case_b.json")
            with self.assertRaisesRegex(ValueError, "could not be read"):
                DirectoryObstacles(Path(directory)).load("b")

    def test_tool_fails_transiently_then_recovers_with_counted_invocations(self):
        class Flaky:
            calls = 0
            def plan(self, scene, config):
                self.calls += 1
                if self.calls < 4:
                    raise TransientToolFailure("private exception text")
                return DirectPlanner().plan(scene, config)

        planner = Flaky()
        outcome = self.execute([(generate("direct"),), tuple(generate("direct") for _ in range(8))],
                               planners={"direct": planner})
        self.assertEqual(outcome.result["status"], "not_found")
        self.assertEqual((outcome.result["attempts"], planner.calls, outcome.retries), (12, 12, 3))
        self.assertEqual(self.delays, [0.1, 0.2, 0.4])

    def test_tool_retries_exhausted_and_permanent_failure(self):
        for exc, attempts in ((TransientToolFailure, 4), (RuntimeError, 1)):
            class Failing:
                def plan(self, scene, config):
                    raise exc("private exception text")

            outcome = self.execute([(generate("direct"),)], planners={"direct": Failing()})
            self.assertEqual(outcome.result["error"]["code"], "TOOL_FAILURE")
            self.assertEqual(outcome.result["attempts"], attempts)
        self.assertNotIn("private exception text", json.dumps(self.events))

    def test_generator_retry_cannot_cross_twelfth_attempt(self):
        class LastAttemptFails:
            calls = 0
            def plan(self, scene, config):
                self.calls += 1
                if self.calls >= 12:
                    raise TransientToolFailure
                return PlanningResult((), DIAGNOSTICS)

        planner = LastAttemptFails()
        outcome = self.execute([tuple(generate("direct") for _ in range(13))],
                               planners={"direct": planner})
        self.assertEqual((planner.calls, outcome.result["attempts"], outcome.retries), (12, 12, 0))
        self.assertEqual(outcome.result["error"]["code"], "TOOL_FAILURE")

    def test_provider_failures_and_secret_redaction(self):
        secret = "privateKeyTestValue"
        outcome = self.execute([
            ProviderFailure(secret, transient=True),
            (ToolCall("privateKeyTestValue", "privateKeyTestValue", "{}"),),
            ProviderFailure(secret),
        ], request=f"Find a route. Secret fixture {secret}")
        self.assertEqual(outcome.result["error"]["code"], "LLM_FAILURE")
        self.assertEqual((outcome.provider_calls, outcome.turns, outcome.retries), (3, 2, 1))
        self.assertEqual(outcome.result["request"], f"Find a route. Secret fixture {secret}")
        self.assertNotIn(secret, json.dumps(self.events))

    def test_turn_limit_and_malformed_request(self):
        outcome = self.execute([(), (), ()], config=AgentConfig(max_turns=3, history_turns=1))
        self.assertEqual(outcome.result["error"]["code"], "LLM_FAILURE")
        self.assertEqual((outcome.turns, outcome.provider_calls, outcome.result["attempts"]), (3, 3, 0))
        self.assertIn('"empty_tool_turn": true', self.provider.messages[-1][1].content)
        malformed = self.execute([], request="  ")
        self.assertEqual(malformed.result["error"]["code"], "MALFORMED_INPUT")
        self.assertEqual(malformed.result["request"], "  ")
        self.assertEqual(malformed.provider_calls, 0)
