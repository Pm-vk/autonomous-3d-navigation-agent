"""Typed navigation tools and validation for their published JSON schemas."""

import json
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass

from ..domain import Scene
from ..infeasibility import prove_infeasible
from ..planning import (
    ClearancePlanner, DirectPlanner, DiversePlanner, Planner, PlanningConfig,
    SparseGridPlanner, VisibilityPlanner,
)
from ..validation import RouteMetrics, ValidationResult, validate_route
from .events import Events
from .provider import ToolDefinition
from .state import MAX_ATTEMPTS, AgentState, ObstacleLoader, ToolInputError

_POINT = {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}
_CASE = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$"}
_METRIC = {"type": "number"}


def _object(properties=None, required=(), *, nonempty=False) -> dict:
    schema = {"type": "object", "properties": properties or {},
              "required": list(required), "additionalProperties": False}
    if nonempty:
        schema["minProperties"] = 1
    return schema


def _decode(arguments: str, schema: dict) -> dict:
    def pairs(entries):
        result = dict(entries)
        if len(result) != len(entries):
            raise ValueError
        return result

    try:
        value = json.loads(arguments, object_pairs_hook=pairs)
        _validate(value, schema)
        return value
    except (ValueError, OverflowError, RecursionError):
        raise ToolInputError("Arguments must match the tool's JSON schema.") from None


def _validate(value, schema: dict) -> None:
    kind = schema["type"]
    if kind == "object":
        if (type(value) is not dict or set(value) - schema["properties"].keys()
                or set(schema["required"]) - value.keys()
                or len(value) < schema.get("minProperties", 0)):
            raise ValueError
        for name, field in value.items():
            _validate(field, schema["properties"][name])
    elif kind == "array":
        if type(value) is not list or not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError
        for item in value:
            _validate(item, schema["items"])
    elif kind == "number":
        if (type(value) not in (float, int) or not math.isfinite(value)
                or value < schema.get("minimum", -math.inf)
                or value <= schema.get("exclusiveMinimum", -math.inf)):
            raise ValueError
    elif kind == "string":
        if (type(value) is not str or ("enum" in schema and value not in schema["enum"])
                or ("pattern" in schema and not re.fullmatch(schema["pattern"], value))):
            raise ValueError
    else:
        raise ValueError


def default_planners() -> dict[str, Planner]:
    return {
        "direct": DirectPlanner(), "visibility": VisibilityPlanner(), "grid": SparseGridPlanner(),
        "diverse": DiversePlanner(), "clearance": ClearancePlanner(),
    }


def constraints(scene: Scene, *, obstacle_ids: bool = True) -> dict:
    data = {
        "start": list(scene.start), "goal": list(scene.goal), "max_altitude": scene.max_altitude,
        "max_distance": scene.max_distance, "clearance": scene.clearance,
    }
    if obstacle_ids:
        data["obstacle_ids"] = [obstacle.id for obstacle in scene.obstacles]
    return data


def metric_values(metrics: RouteMetrics) -> dict:
    return {
        "length_m": round(metrics.length_m, 3) if math.isfinite(metrics.length_m) else None,
        "min_clearance_m": round(metrics.min_clearance_m, 3)
        if math.isfinite(metrics.min_clearance_m) else None,
    }


def _validation_summary(candidate_id: str, result: ValidationResult) -> dict:
    return {"candidate_id": candidate_id, "valid": result.valid,
            "failed_checks": list(result.failed_checks),
            "metrics": metric_values(result.metrics) if result.metrics else None}


@dataclass(frozen=True, slots=True)
class _Tool:
    definition: ToolDefinition
    handler: Callable[..., dict]


class NavigationTools:
    def __init__(self, state: AgentState, planners: Mapping[str, Planner],
                 config: PlanningConfig, loader: ObstacleLoader | None, events: Events,
                 *, required_preference: str | None = None):
        self.state = state
        self.planners = planners
        self.config = config
        self.loader = loader
        self.events = events
        self.required_preference = required_preference
        self._tools = {}
        self._register("inspect_scene", "Inspect bounds and a bounded sample of obstacle boxes.",
                       _object(), self.inspect_scene)
        self._register("inspect_constraints", "Inspect current endpoints, limits and preference.",
                       _object(), self.inspect_constraints)
        self._register("update_constraints", "Apply only explicitly requested changes atomically.",
                       _object({
                           "start": _POINT, "goal": _POINT, "max_altitude": _METRIC,
                           "max_distance": {"type": "number", "exclusiveMinimum": 0},
                           "clearance": {"type": "number", "minimum": 0},
                           "preference": {"type": "string", "enum": ["shortest", "clearance"]},
                           "obstacle_case": _CASE,
                       }, nonempty=True), self.update_constraints)
        self._register("load_obstacles", "Replace only obstacles using a case identifier, e.g. B.",
                       _object({"case_id": _CASE}, ("case_id",)), self.load_obstacles)
        self._register("generate_routes", "Choose direct, visibility, grid, diverse or clearance. "
                       "Each invocation consumes one planning attempt and validates candidates.",
                       _object({"strategy": {"type": "string", "enum": list(planners)}},
                               ("strategy",)), self.generate_routes)
        self._register("validate_route", "Inspect exact validation of a generated candidate ID.",
                       _object({"candidate_id": {"type": "string", "pattern": "^C[0-9]+_[0-9]+$"}},
                               ("candidate_id",)), self.validate_candidate)
        self._register("check_infeasibility", "Check for a mathematical infeasibility certificate.",
                       _object(), self.check_infeasibility)
        self._register("get_valid_routes", "Inspect ranked metrics for up to three distinct routes.",
                       _object(), self.get_valid_routes)
        self._register("finalize_result", "Request finalization after a proof, three distinct "
                       "routes, or all planning attempts have been used.", _object(), self.finalize)

    def _register(self, name, description, parameters, handler):
        self._tools[name] = _Tool(ToolDefinition(name, description, parameters), handler)

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(tool.definition for tool in self._tools.values())

    def prepare(self, name: str, raw: str) -> tuple[Callable, dict]:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(name)
        return tool.handler, _decode(raw, tool.definition.parameters)

    def inspect_scene(self) -> dict:
        scene = self.state.scene
        return {"bounds": asdict(scene.bounds), "obstacle_count": len(scene.obstacles),
                "obstacles": [asdict(obstacle) for obstacle in scene.obstacles[:12]],
                "obstacles_truncated": len(scene.obstacles) > 12}

    def inspect_constraints(self) -> dict:
        scene = self.state.scene
        return {**constraints(scene, obstacle_ids=False), "preference": scene.preference,
                "obstacle_count": len(scene.obstacles), "revision": self.state.revision}

    def update_constraints(self, **changes) -> dict:
        changed = self.state.apply(changes, self.loader)
        self.events.emit("constraints_updated", changed=list(changed), revision=self.state.revision)
        if "obstacles" in changed:
            self.events.emit("obstacles_replaced", obstacle_count=len(self.state.scene.obstacles),
                             revision=self.state.revision)
        return {"changed": list(changed), **self.inspect_constraints()}

    def load_obstacles(self, case_id: str) -> dict:
        return self.update_constraints(obstacle_case=case_id)

    def generate_routes(self, strategy: str) -> dict:
        state = self.state
        if state.attempts >= MAX_ATTEMPTS:
            return {"error": "PLANNING_BUDGET_EXHAUSTED", "remaining": 0}
        state.attempts += 1
        self.events.emit("planning_budget_changed", attempts=state.attempts,
                         remaining=MAX_ATTEMPTS - state.attempts, strategy=strategy)
        result = self.planners[strategy].plan(state.scene, self.config)
        summaries = []
        accepted = []
        # Stage all validation results before committing any of this invocation.
        for index, route in enumerate(result.candidates, 1):
            checked = validate_route(route, state.scene)
            candidate_id = f"C{state.attempts}_{index}"
            summary = _validation_summary(candidate_id, checked)
            self.events.emit("candidate_validated" if checked.valid else "candidate_rejected",
                             **summary)
            summaries.append((candidate_id, checked, summary))
            if checked.valid:
                accepted.append(checked.waypoints)
        if accepted:
            state.pool.add(accepted)
            state.invalidate_selection()
        state.candidates.update((cid, checked) for cid, checked, _ in summaries)
        self.events.emit("candidates_generated", strategy=strategy, attempt=state.attempts,
                         candidate_count=len(summaries), valid_count=len(accepted))
        return {"attempt": state.attempts, "remaining": MAX_ATTEMPTS - state.attempts,
                "candidate_count": len(summaries), "valid_count": len(accepted),
                "candidates": [summary for _, _, summary in summaries[:5]],
                "diagnostics": asdict(result.diagnostics)}

    def validate_candidate(self, candidate_id: str) -> dict:
        result = self.state.candidates.get(candidate_id)
        if result is None:
            raise ToolInputError("Unknown or stale candidate ID.")
        if result.waypoints is not None:
            result = validate_route(result.waypoints, self.state.scene)
        summary = _validation_summary(candidate_id, result)
        self.events.emit("candidate_revalidated", **summary)
        return summary

    def check_infeasibility(self) -> dict:
        self.state.proof = prove_infeasible(self.state.scene)
        proof = self.state.proof
        self.events.emit("infeasibility_checked", proven=proof is not None,
                         proof_code=proof.code if proof else None)
        return {"proven": proof is not None,
                "proof": asdict(proof) if proof is not None else None}

    def get_valid_routes(self) -> dict:
        routes = self.state.selected_routes()
        return {"distinct_count": len(routes),
                "routes": [{"rank": i, **metric_values(route.metrics)}
                           for i, route in enumerate(routes, 1)]}

    def finalize(self) -> dict:
        state = self.state
        if self.required_preference and state.scene.preference != self.required_preference:
            return {"ready": False, "reason": "Apply the requested ranking preference with update_constraints.",
                    "required_preference": self.required_preference,
                    "effective_preference": state.scene.preference}
        selected = state.selected_routes()
        if state.proof is not None or len(selected) == 3 or state.attempts == MAX_ATTEMPTS:
            return {"ready": True}
        return {"ready": False, "reason": "Continue planning or check for a proof.",
                "remaining": MAX_ATTEMPTS - state.attempts, "distinct_count": len(selected)}
