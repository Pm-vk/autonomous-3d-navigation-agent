"""Independently verify saved workflows without importing the planner or agent."""

import argparse
import json
import math
import sys
from fractions import Fraction
from itertools import combinations, pairwise, product
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError

ROOT = Path(__file__).resolve().parents[1]
TOL = Fraction(1, 1_000_000)
A_REQUEST = "Find three routes and recommend the shortest."
WORKFLOWS = {
    "result_A.json": ("a", A_REQUEST),
    "result_B.json": ("b", "Use case B obstacles and limit altitude to 4 m."),
    "result_B_clearance.json": ("b", "Now find the route with the greatest clearance among the feasible routes."),
    "result_C.json": ("c", A_REQUEST),
}


def read(path):
    def reject(value):
        raise ValueError(f"Nonfinite JSON literal: {value}")
    return json.loads(path.read_text(), parse_constant=reject)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def gap2(point, bounds):
    return sum(max(lo - x, x - hi, 0)**2 for x, (lo, hi) in zip(point, bounds))


def segment_gap2(start, end, obstacle):
    """Find the exact rational minimum over every affine region."""
    a = tuple(map(Fraction, start))
    b = tuple(map(Fraction, end))
    direction = tuple(y - x for x, y in zip(a, b))
    bounds = tuple(zip(map(Fraction, obstacle["min"]), map(Fraction, obstacle["max"])))
    cuts = {Fraction(0), Fraction(1)}
    for origin, delta, faces in zip(a, direction, bounds):
        if delta:
            cuts.update(t for face in faces if 0 < (t := (face - origin) / delta) < 1)

    def at(t):
        return tuple(x + t * d for x, d in zip(a, direction))

    ordered = sorted(cuts)
    best = min(gap2(at(t), bounds) for t in ordered)
    for left, right in pairwise(ordered):
        middle = at((left + right) / 2)
        active = [(x - (lo if m < lo else hi), d)
                  for x, d, m, (lo, hi) in zip(a, direction, middle, bounds)
                  if not lo <= m <= hi]
        curvature = sum(d*d for _, d in active)
        if curvature:
            t = -sum(offset*d for offset, d in active) / curvature
            if left < t < right:
                best = min(best, gap2(at(t), bounds))
    return best


def samples(path):
    yield path[0]
    offset, index = 0.0, 1
    for a, b in pairwise(path):
        length = math.dist(a, b)
        while index * 0.02 < offset + length:
            fraction = (index * 0.02 - offset) / length
            yield tuple(x + fraction * (y - x) for x, y in zip(a, b))
            index += 1
        offset += length
    yield path[-1]


def separation(a, b):
    left, right = tuple(samples(a)), tuple(samples(b))
    return max(max(min(math.dist(x, y) for y in target) for x in source)
               for source, target in ((left, right), (right, left)))


def expected_scene(filename):
    case, _ = WORKFLOWS[filename]
    scene = read(ROOT / "datasets" / f"case_{case}.json")
    if case == "b":
        scene["id"] = "A"
    if filename == "result_B_clearance.json":
        scene["preference"] = "clearance"
    return scene


def point_allowed(point, scene):
    bounds = zip(point, scene["bounds"]["min"], scene["bounds"]["max"])
    return all(Fraction(lo) - TOL <= x <= Fraction(hi) + TOL for x, lo, hi in bounds) and (
        point[2] <= Fraction(scene["max_altitude"]) + TOL
    )


def proof(result, scene):
    code = result["shortfall"]["code"]
    start, goal = scene["start"], scene["goal"]
    radius = Fraction(scene["clearance"]) - TOL
    if code == "DISTANCE_LIMIT":
        require(sum((Fraction(g) - Fraction(s))**2 for s, g in zip(start, goal))
                > (Fraction(scene["max_distance"]) + TOL)**2, "False distance proof")
    elif code == "START_OR_GOAL_INVALID":
        require(any(not point_allowed(p, scene) or (radius > 0 and any(
            segment_gap2(p, p, obstacle) < radius**2 for obstacle in scene["obstacles"]
        )) for p in (start, goal)), "Neither endpoint violates the constraints")
    elif code == "WALL_SEPARATES_START_GOAL":
        # Search individual obstacle slabs for a plane whose entire allowed
        # rectangle is forbidden. Convexity bounds separation by its corners.
        low = [Fraction(x) - TOL for x in scene["bounds"]["min"]]
        high = [Fraction(x) + TOL for x in scene["bounds"]["max"]]
        high[2] = min(high[2], Fraction(scene["max_altitude"]) + TOL)
        for axis in range(3):
            a, b = sorted((Fraction(start[axis]), Fraction(goal[axis])))
            for obstacle in scene["obstacles"]:
                bounds = tuple(zip(map(Fraction, obstacle["min"]), map(Fraction, obstacle["max"])))
                lo, hi = max(a, bounds[axis][0]), min(b, bounds[axis][1])
                plane = (lo + hi) / 2
                if lo <= hi and a < plane < b and radius > 0:
                    corners = product(*[(plane,) if j == axis else (low[j], high[j]) for j in range(3)])
                    if all(gap2(p, bounds) < radius**2 for p in corners):
                        return f"axis {axis}, plane {float(plane):g} m, obstacle {obstacle['id']}"
        raise ValueError("No independent separating slab certificate")
    else:
        raise ValueError(f"Unrecognized infeasibility proof: {code}")
    return code


def verify(result, scene, request, validator):
    validator.validate(result)
    require(result["scene_id"] == scene["id"] and result["request"] == request, "Scene or request mismatch")
    status = result["status"]
    if status == "error":
        raise ValueError(f"Live workflow failed: {result['error']['code']}: {result['error']['message']}")
    expected = {key: scene[key] for key in ("start", "goal", "max_altitude", "max_distance", "clearance")}
    expected["obstacle_ids"] = [box["id"] for box in scene["obstacles"]]
    require(result["constraints_applied"] == expected, "Effective constraints mismatch")
    require(result["preference"] == scene["preference"], "Effective preference mismatch")
    routes = result["routes"]
    require(result["recommended_route_id"] == (routes[0]["id"] if routes else None), "Wrong recommendation")
    require(len({r["id"] for r in routes}) == len(routes), "Duplicate route IDs")
    if status in ("not_found", "partial"):
        require(result["shortfall"]["kind"] == "budget_exhausted" and result["attempts"] == 12
                and result["shortfall"]["code"] == "SEARCH_BUDGET_EXHAUSTED",
                "Shortfall lacks required attempt evidence")
    measured = []
    for rank, route in enumerate(routes, 1):
        path = route["waypoints"]
        require(route["rank"] == rank, "Noncontiguous ranks")
        require(path[0] == scene["start"] and path[-1] == scene["goal"], "Endpoint mismatch")
        require(all(point_allowed(point, scene) for point in path), "Bounds or altitude violation")
        length = math.fsum(math.dist(a, b) for a, b in pairwise(path))
        require(Fraction(length) <= Fraction(scene["max_distance"]) + TOL, "Distance violation")
        squared = min((segment_gap2(a, b, box) for a, b in pairwise(path) for box in scene["obstacles"]),
                      default=None)
        limit = Fraction(scene["clearance"]) - TOL
        require(squared is None or limit <= 0 or squared >= limit**2, "Continuous clearance violation")
        clearance = math.sqrt(squared) if squared is not None else sys.float_info.max
        require(round(length, 3) == route["length_m"] and round(clearance, 3) == route["min_clearance_m"],
                "Serialized metrics do not match independently recomputed metrics")
        measured.append((length, clearance, path))
    distances = [separation(a[2], b[2]) for a, b in combinations(measured, 2)]
    require(all(value >= 1.5 for value in distances), "Pairwise diversity violation")

    def primary(entry):
        return entry[0] if scene["preference"] == "shortest" else -entry[1]

    def tie(entry):
        length, clearance, path = entry
        return (-clearance if scene["preference"] == "shortest" else length, len(path), path)

    remaining = sorted(measured, key=primary)
    ranked = []
    while remaining:
        boundary = primary(remaining[0]) + 0.001
        group = [entry for entry in remaining if primary(entry) <= boundary]
        ranked.extend(sorted(group, key=tie))
        remaining = remaining[len(group):]
    require(ranked == measured, "Rank differs under independently recomputed full-precision metrics")
    return {"status": status, "attempts": result["attempts"],
            "routes": [{"length": length, "clearance": clearance, "waypoints": len(path)}
                       for length, clearance, path in measured],
            "pairwise_separation_m": distances, "proof": proof(result, scene) if status == "infeasible" else None}


def verify_trace(path, directory):
    groups = {}
    for raw in path.read_text().splitlines():
        event = json.loads(raw)
        require("timestamp" in event and "elapsed_ms" in event, "Missing trace timestamps")
        groups.setdefault(event["request_id"], []).append(event)
    successful = []
    for events in groups.values():
        completed = [event for event in events if event["event"] == "request_completed"]
        require(len(completed) == 1, "Trace request has no unique completion event")
        if completed[0]["status"] != "error":
            successful.append((events, completed[0]))
    results = []
    for name in WORKFLOWS:
        try:
            result = read(directory / name)
        except FileNotFoundError:
            continue
        if result["status"] != "error":
            results.append((name, result))
    require(len(successful) == len(results), "Trace and result counts disagree")
    sessions = {}
    for (name, result), (events, completed) in zip(results, successful):
        require((completed["status"], completed["attempts"]) == (result["status"], result["attempts"]),
                f"{name}: trace and result disagree")
        calls = [event for event in events if event["event"] == "tool_requested"]
        responses = [event for event in events if event["event"] == "tool_responded"]
        require(calls and len(responses) == len(calls), f"{name}: incomplete tool exchange")
        require(any(event["event"] == "provider_response" and event["tool_count"] > 0 for event in events),
                f"{name}: no observed native model tool request")
        attempts = [event["attempts"] for event in events if event["event"] == "planning_budget_changed"]
        expected_attempts = list(range(1, result["attempts"] + 1))
        require(attempts == expected_attempts, f"{name}: inconsistent accumulated attempts")
        require(any(event["event"] == "finalized" for event in events), f"{name}: missing finalization")
        if result["routes"]:
            require(any(event["event"] == "candidate_validated" for event in events),
                    f"{name}: missing route validation")
        if result["status"] == "infeasible":
            require(any(event["event"] == "infeasibility_checked" and event["proven"]
                        and event["proof_code"] == result["shortfall"]["code"] for event in events),
                    f"{name}: missing proof trace")
        if name in {"result_B.json", "result_B_clearance.json"}:
            changed = {field for event in events if event["event"] == "constraints_updated"
                       for field in event["changed"]}
            expected = {"obstacles", "max_altitude"} if name == "result_B.json" else {"preference"}
            require(changed == expected, f"{name}: unexpected constraint mutation in trace")
        sessions[name] = completed["session_id"]
    if "result_A.json" in sessions:
        shared = sessions["result_A.json"]
        require(shared is not None and all(
            sessions[name] == shared for name in ("result_B.json", "result_B_clearance.json")
            if name in sessions
        ), "Trace does not establish session continuity")
        if "result_C.json" in sessions:
            require(sessions["result_C.json"] != shared, "Case C shared the original session")
    return len(results), len(groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=ROOT / "results")
    parser.add_argument("--trace", type=Path, help="check the raw JSONL capture alongside the results")
    args = parser.parse_args()
    validator = Draft202012Validator(read(ROOT / "schema/result.schema.json"))
    failed = False
    for filename, (_, request) in WORKFLOWS.items():
        try:
            report = verify(read(args.directory / filename), expected_scene(filename), request, validator)
        except FileNotFoundError:
            print(f"{filename}: PENDING: no submission result", file=sys.stderr)
            failed = True
        except (ValueError, OSError, ValidationError) as exc:
            print(f"{filename}: FAIL: {exc}", file=sys.stderr)
            failed = True
        else:
            print(f"{filename}: {json.dumps(report)}")
    if args.trace:
        try:
            completed, requests = verify_trace(args.trace, args.directory)
            print(f"Trace: reconciled {completed} completed workflows across {requests} requests.")
        except (ValueError, OSError) as exc:
            print(f"Trace: FAIL: {exc}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
