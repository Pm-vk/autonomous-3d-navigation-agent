import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from nav_agent.planning import DiversePlanner
from nav_agent.route_selection import CandidatePool
from nav_agent.scene_input import load_scene
from nav_agent.validation import validate_route
from scripts.mock_workflows import A_REQUEST, B_REQUEST, ROOT, WORKFLOWS, script_document

SCHEMA = json.loads((ROOT / "schema/result.schema.json").read_text())
VALIDATOR = Draft202012Validator(SCHEMA)
DATA = ROOT / "datasets"


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cwd = Path(directory.name)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("LLM_")}
        self.env.update(LLM_PROVIDER="mock", LLM_MOCK_SCRIPT="script.json",
                        PYTHONDONTWRITEBYTECODE="1")
        self.log = self.cwd / "logs/agent.jsonl"

    def invoke(self, *, case="a", scene=None, request=A_REQUEST, out="result.json", session=None,
               turns=None, raw=None, python_entry=None):
        script = raw if raw is not None else script_document(turns or WORKFLOWS[0][3])
        (self.cwd / "script.json").write_text(json.dumps(script))
        entry = [str(ROOT / "run.py")] if python_entry is None else ["-c", python_entry]
        env = self.env.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        command = [sys.executable, *entry, "--scene", str(scene or DATA / f"case_{case}.json"),
                   "--request", request, "--out", out]
        if session:
            command.extend(("--session", session))
        return subprocess.run(command, cwd=self.cwd, env=env, capture_output=True,
                              text=True, timeout=20)

    def result(self, process, out="result.json"):
        self.assertEqual(process.returncode, 0, process.stderr)
        value = json.loads((self.cwd / out).read_text())
        VALIDATOR.validate(value)
        self.assertTrue(not value["routes"] or value["recommended_route_id"] == value["routes"][0]["id"])
        return value

    def events(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_four_workflows_and_persistent_sessions(self):
        for label, case, request, turns in WORKFLOWS:
            with self.subTest(label=label):
                out = f"results/{label}.json"
                result = self.result(self.invoke(
                    case=case, request=request, turns=turns, out=out,
                    session="c.json" if case == "c" else "same.json",
                ), out)
                self.assertEqual(result["request"], request)
                self.assertEqual(result["status"], "infeasible" if case == "c" else "ok")
                if label != "C":
                    scene = load_scene(DATA / ("case_a.json" if label == "A" else "case_b.json"))
                    self.assertTrue(all(validate_route(route["waypoints"], scene).valid
                                        for route in result["routes"]))
                if label in ("B", "B_clearance"):
                    self.assertEqual(result["constraints_applied"]["max_altitude"], 4)
                    self.assertEqual(result["constraints_applied"]["obstacle_ids"], ["O1", "O2"])
                    self.assertEqual(result["scene_id"], "A")
                if label == "B_clearance":
                    self.assertEqual(result["preference"], "clearance")
                    self.assertGreater(result["routes"][0]["min_clearance_m"], 0.5)
        session = json.loads((self.cwd / "same.json").read_text())
        self.assertEqual(session["schema_version"], 1)
        self.assertEqual(session["original_scene"]["directory"], str(DATA))
        self.assertEqual(len(session["history"]), 3)
        self.assertEqual(session["effective_scene"]["preference"], "clearance")
        self.assertEqual(session["effective_scene"]["max_distance"], load_scene(DATA / "case_a.json").max_distance)
        independent = json.loads((self.cwd / "c.json").read_text())
        self.assertNotEqual(independent["session_id"], session["session_id"])
        events = self.events()
        self.assertEqual(len({e["request_id"] for e in events}), 4)
        self.assertEqual({e["session_id"] for e in events}, {session["session_id"], independent["session_id"]})
        for event in events:
            self.assertTrue(event["timestamp"].endswith("+00:00"))
            self.assertGreaterEqual(event["elapsed_ms"], 0)
        names = {e["event"] for e in events}
        self.assertTrue({"request_started", "request_completed", "provider_requested", "tool_requested",
                         "tool_responded", "candidate_rejected", "obstacles_replaced",
                         "infeasibility_checked", "session_committed", "finalized"} <= names)

    def test_malformed_scene_and_corrupt_or_incompatible_sessions(self):
        scene = self.cwd / "bad.json"
        scene.write_text('{"start":')
        outcome = self.result(self.invoke(scene=scene, request="  preserve  "))
        self.assertEqual(outcome["error"]["code"], "MALFORMED_INPUT")
        self.assertEqual(outcome["request"], "  preserve  ")
        session = self.cwd / "session.json"
        for content in ('{"bad"', '{"schema_version":9}', '{"schema_version":true}'):
            with self.subTest(content=content):
                session.write_text(content)
                outcome = self.result(self.invoke(session=session.name))
                self.assertEqual(outcome["error"]["code"], "MALFORMED_INPUT")
                self.assertEqual(session.read_text(), content)

    def test_provider_failure_rolls_back_prior_session_and_redacts(self):
        self.assertEqual(self.result(self.invoke(session="session.json"))["status"], "ok")
        path = self.cwd / "session.json"
        original = path.read_bytes()
        env_file = self.cwd / ".env"
        secret = "private-fixture-key-032"
        env_file.write_text(f"LLM_API_KEY={secret}\n")
        env_file.chmod(0o600)
        turns = script_document(WORKFLOWS[1][3])[:1]
        turns[0] = turns[0][:1]
        process = self.invoke(session=path.name, request=B_REQUEST,
                              raw=[*turns, {"failure": "transient"}, {"failure": "permanent"}])
        outcome = self.result(process)
        self.assertEqual(outcome["error"]["code"], "LLM_FAILURE")
        self.assertEqual(path.read_bytes(), original)
        self.assertTrue(any(e["event"] == "retry" for e in self.events()))
        self.assertNotIn(secret, process.stdout + process.stderr + self.log.read_text()
                         + (self.cwd / "result.json").read_text() + path.read_text())

    def test_tool_retry_exhaustion_via_subprocess_cli(self):
        wrapper = """
from nav_agent.agent.state import TransientToolFailure
from nav_agent.runtime.cli import main
class Unavailable:
    def plan(self, scene, config):
        raise TransientToolFailure("private exception fixture")
raise SystemExit(main(planners={"direct": Unavailable()}))
"""
        process = self.invoke(turns=((("generate_routes", {"strategy": "direct"}),),),
                              python_entry=wrapper, session="session.json")
        result = self.result(process)
        self.assertEqual(result["error"]["code"], "TOOL_FAILURE")
        self.assertEqual(result["attempts"], 4)
        self.assertFalse((self.cwd / "session.json").exists())
        self.assertEqual(sum(event["event"] == "retry" for event in self.events()), 3)
        self.assertNotIn("private exception fixture", process.stderr + self.log.read_text())

    def test_production_gemini_path_replays_signature_and_records_usage(self):
        (self.cwd / ".env").write_text(
            "LLM_PROVIDER=gemini\nLLM_MODEL=gemini-3.8-flash\n"
            "LLM_API_KEY=private-local-fixture\nLLM_TIMEOUT=120\nLLM_REASONING_EFFORT=low\n"
        )
        (self.cwd / ".env").chmod(0o600)
        self.env.pop("LLM_PROVIDER")
        self.env.pop("LLM_MOCK_SCRIPT")
        wrapper = """
import json
from nav_agent.agent.provider import ChatCompletionsProvider
from nav_agent.runtime.cli import main
count = 0
def fake_http(req, timeout):
    global count
    count += 1
    assert req.full_url == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert req.get_header("Authorization") == "Bearer private-local-fixture"
    body = json.loads(req.data)
    assert body["model"] == "gemini-3.8-flash"
    assert body["reasoning_effort"] == "low" and timeout == 120
    if count == 1:
        tool = dict(id="call_first", type="function",
                    function={"name": "generate_routes", "arguments": '{"strategy":"diverse"}'},
                    extra_content={"google": {"thought_signature": "opaque-signature-fixture"}})
    else:
        original = body["messages"][-2]["tool_calls"][0]
        assert original["extra_content"]["google"]["thought_signature"] == "opaque-signature-fixture"
        assert body["messages"][-1]["tool_call_id"] == "call_first"
        tool = dict(id="call_second", type="function",
                    function={"name": "finalize_result", "arguments": "{}"})
    return json.dumps({"choices": [{"message": {"role": "assistant", "tool_calls": [tool]}}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}).encode()
ChatCompletionsProvider._read = staticmethod(fake_http)
raise SystemExit(main())
"""
        process = self.invoke(python_entry=wrapper)
        result = self.result(process)
        self.assertEqual((result["status"], result["attempts"]), ("ok", 1))
        usage = [event["total_tokens"] for event in self.events() if event["event"] == "provider_usage"]
        self.assertEqual(usage, [12, 12])
        observed = self.log.read_text() + process.stdout + process.stderr
        self.assertNotIn("opaque-signature-fixture", observed)
        self.assertNotIn("private-local-fixture", observed)

    def test_planning_budget_and_partial_status(self):
        turns = (tuple(("generate_routes", {"strategy": "direct"}) for _ in range(13)),)
        blocked = self.result(self.invoke(turns=turns))
        self.assertEqual((blocked["status"], blocked["attempts"]), ("not_found", 12))
        doc = json.loads((DATA / "case_a.json").read_text())
        doc["obstacles"] = []
        clear = self.cwd / "clear.json"
        clear.write_text(json.dumps(doc))
        partial = self.result(self.invoke(scene=clear, turns=turns))
        self.assertEqual((partial["status"], partial["attempts"]), ("partial", 12))

    def test_invalid_configuration_and_output_failure_exit_codes(self):
        self.env["LLM_PROVIDER"] = "invalid"
        process = self.invoke(out="nested/new.json")
        result = self.result(process, out="nested/new.json")
        self.assertEqual(result["error"]["code"], "LLM_FAILURE")
        (self.cwd / "directory").mkdir()
        self.assertNotEqual(self.invoke(out="directory").returncode, 0)

    def test_output_cannot_overwrite_input_or_dotenv(self):
        path = self.cwd / ".env"
        path.write_text("LLM_PROVIDER=mock\n")
        self.assertNotEqual(self.invoke(out=".env").returncode, 0)
        self.assertEqual(path.read_text(), "LLM_PROVIDER=mock\n")
        source = self.cwd / "scene.json"
        source.write_text((DATA / "case_a.json").read_text())
        self.assertNotEqual(self.invoke(scene=source, out=source.name).returncode, 0)
        self.assertEqual(source.read_text(), (DATA / "case_a.json").read_text())


class RankingAuditTests(unittest.TestCase):
    def test_case_a_full_precision_clearance_precedes_waypoint_count(self):
        scene = load_scene(DATA / "case_a.json")
        pool = CandidatePool(scene)
        pool.add(DiversePlanner().plan(scene).candidates)
        first, second, _ = pool.select()
        self.assertEqual(first.metrics.length_m, second.metrics.length_m)
        self.assertEqual(round(first.metrics.min_clearance_m, 3),
                         round(second.metrics.min_clearance_m, 3))
        self.assertGreater(first.metrics.min_clearance_m, second.metrics.min_clearance_m)
        self.assertGreater(len(first.waypoints), len(second.waypoints))
