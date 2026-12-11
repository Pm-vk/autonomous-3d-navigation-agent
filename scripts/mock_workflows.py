"""Run the four assignment workflows offline through separate CLI processes."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
A_REQUEST = "Find three routes and recommend the shortest."
B_REQUEST = "Use case B obstacles and limit altitude to 4 m."
CLEARANCE_REQUEST = "Now find the route with the greatest clearance among the feasible routes."

WORKFLOWS = (
    ("A", "a", A_REQUEST, (
        (("generate_routes", {"strategy": "direct"}),),
        (("generate_routes", {"strategy": "diverse"}), ("finalize_result", {})),
    )),
    ("B", "a", B_REQUEST, (
        (("update_constraints", {"obstacle_case": "B", "max_altitude": 4}),
         ("generate_routes", {"strategy": "diverse"}), ("finalize_result", {})),
    )),
    ("B_clearance", "a", CLEARANCE_REQUEST, (
        (("update_constraints", {"preference": "clearance"}), ("generate_routes", {"strategy": "clearance"})),
        (("generate_routes", {"strategy": "diverse"}), ("finalize_result", {})),
    )),
    ("C", "c", A_REQUEST, (
        (("check_infeasibility", {}), ("finalize_result", {})),
    )),
)


def script_document(turns):
    return [
        [{"id": f"m{index}_{i}", "name": name, "arguments": args}
         for i, (name, args) in enumerate(turn)]
        for index, turn in enumerate(turns)
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    destination = parser.parse_args().out_dir.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="nav-mock-") as directory:
        cwd = Path(directory)
        script_path = cwd / "mock-script.json"
        env = {key: value for key, value in os.environ.items() if not key.startswith("LLM_")}
        env.update(LLM_PROVIDER="mock", LLM_MOCK_SCRIPT=str(script_path))
        for label, scene, request, turns in WORKFLOWS:
            script_path.write_text(json.dumps(script_document(turns)), encoding="utf-8")
            result = destination / f"mock_result_{label}.json"
            session = cwd / ("independent-c.json" if label == "C" else "session.json")
            subprocess.run(
                [sys.executable, str(ROOT / "run.py"), "--scene", str(ROOT / f"datasets/case_{scene}.json"),
                 "--request", request, "--out", str(result), "--session", str(session)],
                cwd=cwd, env=env, check=True,
            )
            status = json.loads(result.read_text(encoding="utf-8"))["status"]
            if status != ("infeasible" if label == "C" else "ok"):
                raise SystemExit(f"Unexpected offline result for {label}: {status}")
            print(f"Offline mock {label}: {status}")
        shutil.copyfile(cwd / "logs/agent.jsonl", destination / "mock_trace.jsonl")


if __name__ == "__main__":
    main()
