"""Deterministic assembly of the assignment result contract."""

import math
import sys

from .state import MAX_ATTEMPTS, AgentState, ErrorCode
from .tools import constraints

UNBOUNDED_CLEARANCE_M = sys.float_info.max
_VALID_CHECKS = dict.fromkeys(("obstacle_clearance", "bounds", "altitude", "distance"), True)


def assemble(state: AgentState, request: str, *,
             error: tuple[ErrorCode, str] | None = None) -> dict:
    scene = state.scene
    data = {
        "schema_version": "1.0", "scene_id": scene.id, "request": request,
        "preference": scene.preference, "constraints_applied": constraints(scene),
        "routes": [], "recommended_route_id": None,
        "attempts": state.attempts, "max_attempts": MAX_ATTEMPTS,
    }
    if error is not None:
        code, message = error
        data.update(status="error", error={"code": code, "message": message}, explanation=message)
        return data

    selected = state.selected_routes()
    if state.proof is not None:
        if selected:
            raise RuntimeError("A proof conflicts with accepted routes")
        proof = state.proof
        data.update(status="infeasible", explanation=proof.reason,
                    shortfall={"kind": "proven", "code": proof.code, "reason": proof.reason})
        return data
    if len(selected) < 3 and state.attempts != MAX_ATTEMPTS:
        raise RuntimeError("A search result requires three routes or the full planning budget")

    for rank, route in enumerate(selected, 1):
        clearance = route.metrics.min_clearance_m
        data["routes"].append({
            "id": f"R{rank}", "rank": rank, "waypoints": [list(point) for point in route.waypoints],
            "length_m": round(route.metrics.length_m, 3),
            "min_clearance_m": round(clearance, 3) if math.isfinite(clearance)
            else UNBOUNDED_CLEARANCE_M,
            "validation": {"status": "valid", "checks": dict(_VALID_CHECKS)},
        })
    if len(selected) == 3:
        data["status"] = "ok"
    else:
        data["status"] = "partial" if selected else "not_found"
        reason = f"The full {MAX_ATTEMPTS}-attempt search found {len(selected)} distinct valid routes."
        data["shortfall"] = {"kind": "budget_exhausted", "code": "SEARCH_BUDGET_EXHAUSTED",
                             "reason": reason}

    if selected:
        recommended = data["routes"][0]
        data["recommended_route_id"] = recommended["id"]
        clearance = selected[0].metrics.min_clearance_m
        reported = (f"{recommended['min_clearance_m']:.3f} m" if math.isfinite(clearance)
                    else "unbounded in the obstacle-free scene" if not scene.obstacles
                    else "above the finite numeric range")
        data["explanation"] = (
            f"R1 ranks first by {scene.preference} among {len(selected)} distinct valid routes. "
            f"Its length is {recommended['length_m']:.3f} m and minimum clearance is {reported}."
        )
    else:
        data["explanation"] = data["shortfall"]["reason"]
    return data
