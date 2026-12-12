"""Bounded autonomous tool-calling loop with request-local state."""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep

from ..domain import Scene
from ..planning import Planner, PlanningConfig
from .events import EventSink, Events
from .provider import Message, Provider, ProviderFailure, validate_batch
from .result import assemble
from .state import (
    MAX_ATTEMPTS, MAX_TOOL_RETRIES, AgentState, ObstacleLoader, ToolInputError,
    TransientToolFailure,
)
from .tools import NavigationTools, default_planners

_SYSTEM_PROMPT = Path(__file__).with_name("system_prompt.md").read_text(encoding="utf-8")
_PROVIDER_CODES = {
    "PROVIDER_AUTH_FAILURE", "PROVIDER_MODEL_UNAVAILABLE", "PROVIDER_QUOTA_EXHAUSTED",
    "PROVIDER_RATE_LIMITED", "PROVIDER_TIMEOUT",
    "INVALID_TOOL_BATCH", "MALFORMED_TOOL_CALL", "MOCK_SCRIPT_EXHAUSTED",
    "PROVIDER_NETWORK_FAILURE", "INVALID_PROVIDER_REQUEST", "PROVIDER_RESPONSE_TOO_LARGE",
    "LEGACY_FUNCTION_CALL_UNSUPPORTED", "MALFORMED_PROVIDER_RESPONSE",
}


# Recognize a narrow affirmative form so the controller can detect when the
# model confuses the clearance planner with the requested ranking preference.
_CLEARANCE_REQUEST = re.compile(
    r"^\s*(?:now\s+)?(?:please\s+)?(?:find|recommend|prioriti[sz]e|rank)\b"
    r"[^.!?]*?\b(?:greatest|maximum|highest)\s+clearance\b", re.IGNORECASE,
)
_NEGATED = re.compile(r"\b(?:not|never|avoid|instead of|rather than)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class AgentConfig:
    max_turns: int = 24
    history_turns: int = 6
    provider_retries: int = 2

    def __post_init__(self):
        limits = ((self.max_turns, 1, 60), (self.history_turns, 1, 12),
                  (self.provider_retries, 0, 3))
        if any(type(value) is not int or not low <= value <= high for value, low, high in limits):
            raise ValueError("Invalid bounded agent configuration")


@dataclass(frozen=True, slots=True)
class AgentRun:
    result: dict
    effective_scene: Scene
    request_id: str
    turns: int
    provider_calls: int
    tool_calls: int
    retries: int
    elapsed_ms: float


class NavigationAgent:
    def __init__(self, provider: Provider, *, planners: Mapping[str, Planner] | None = None,
                 config: AgentConfig = AgentConfig(), planning: PlanningConfig = PlanningConfig(),
                 event_sink: EventSink | None = None, sleeper: Callable[[float], None] = sleep):
        self._provider = provider
        self._planners = dict(default_planners() if planners is None else planners)
        self._config = config
        self._planning = planning
        self._sink = event_sink
        self._sleep = sleeper

    def run(self, request: str, scene: Scene, *,
            obstacle_loader: ObstacleLoader | None = None, request_id: str | None = None) -> AgentRun:
        state = AgentState(scene) if request_id is None else AgentState(scene, request_id=request_id)
        events = Events(state.request_id, self._sink)
        started = monotonic()
        match = _CLEARANCE_REQUEST.match(request) if isinstance(request, str) else None
        required_preference = "clearance" if match and not _NEGATED.search(match[0]) else None
        tools = NavigationTools(state, self._planners, self._planning, obstacle_loader, events,
                                required_preference=required_preference)
        history: list[tuple[Message, ...]] = []

        def finish(error=None):
            if error is None and required_preference and state.scene.preference != required_preference:
                error = ("LLM_FAILURE", "The agent did not apply the requested clearance ranking preference.")
            state.lifecycle = "finished"
            result = assemble(state, request if isinstance(request, str) else "", error=error)
            elapsed = round((monotonic() - started) * 1000, 3)
            events.emit("finalized", status=result["status"], attempts=state.attempts,
                        turns=state.turns, provider_calls=state.provider_calls,
                        tool_calls=state.tool_calls, retries=state.retries,
                        error_code=result.get("error", {}).get("code"))
            return AgentRun(result, state.scene, state.request_id, state.turns,
                            state.provider_calls, state.tool_calls, state.retries, elapsed)

        if not isinstance(request, str) or not request.strip() or len(request) > 8192:
            return finish(("MALFORMED_INPUT", "Request must contain 1–8192 characters of text."))

        for _ in range(self._config.max_turns):
            state.turns += 1
            state.lifecycle = "waiting_for_model"
            events.emit("agent_turn", turn=state.turns, attempts=state.attempts,
                        lifecycle=state.lifecycle)
            snapshot = {
                "turn": state.turns, "max_turns": self._config.max_turns,
                "attempts": state.attempts, "remaining_attempts": MAX_ATTEMPTS - state.attempts,
                "effective_constraints": tools.inspect_constraints(),
                "required_ranking_preference": required_preference,
                "empty_tool_turn": bool(history and not history[-1]),
            }
            messages = (
                Message("system", _SYSTEM_PROMPT), Message("system", json.dumps(snapshot)),
                Message("user", request), *(message for turn in history for message in turn),
            )
            try:
                calls = self._complete(messages, tools, state, events)
            except ProviderFailure as exc:
                return finish(("LLM_FAILURE", exc.advice))
            state.lifecycle = "executing_tools"
            exchange = [Message("assistant", calls=calls)] if calls else []
            for call in calls:
                response, fatal = self._execute(call, tools, state, events)
                if fatal:
                    return finish(("TOOL_FAILURE", "A tool failed and could not be recovered."))
                if call.name == "finalize_result" and response.get("ready"):
                    return finish()
                exchange.append(Message("tool", json.dumps(response, allow_nan=False), call_id=call.id))
            history.append(tuple(exchange))
            if len(history) > self._config.history_turns:
                history.pop(0)
            if state.attempts == MAX_ATTEMPTS:
                return finish()
        if state.proof is not None or len(state.selected_routes()) == 3:
            return finish()
        return finish(("LLM_FAILURE", "The agent turn budget expired before a valid terminal result."))

    def _complete(self, messages, tools, state, events):
        for attempt in range(self._config.provider_retries + 1):
            state.provider_calls += 1
            start = monotonic()
            events.emit("provider_requested", provider_call=state.provider_calls, turn=state.turns)
            try:
                calls = self._provider.complete(messages, tools.definitions)
                validate_batch(calls)
                events.emit("provider_response", tool_count=len(calls),
                            duration_ms=round((monotonic() - start) * 1000, 3))
                return calls
            except ProviderFailure as exc:
                code = exc.code if (
                    exc.code in _PROVIDER_CODES or re.fullmatch(
                        r"(PROVIDER_HTTP|TOOL_REQUEST_REJECTED_HTTP)_[0-9]{3}", exc.code)
                ) else "PROVIDER_FAILURE"
                events.emit("provider_failure", code=code, transient=exc.transient,
                            duration_ms=round((monotonic() - start) * 1000, 3))
                if not exc.transient or attempt == self._config.provider_retries:
                    raise
                self._retry("provider", attempt, state, events, exc.retry_after)
            except Exception:
                events.emit("provider_failure", code="UNEXPECTED_PROVIDER_FAILURE", transient=False)
                raise ProviderFailure("UNEXPECTED_PROVIDER_FAILURE") from None

    def _execute(self, call, tools, state, events):
        state.tool_calls += 1
        start = monotonic()
        # Publish only trusted names, counters and structured tool outcome codes.
        known = any(item.name == call.name for item in tools.definitions)
        name = call.name if known else "unknown"
        events.emit("tool_requested", tool=name, turn=state.turns, tool_index=state.tool_calls)

        def respond(data, fatal=False):
            events.emit("tool_responded", tool=name, tool_index=state.tool_calls,
                        outcome=data.get("error", "OK"), fatal=fatal,
                        **{key: data[key] for key in ("ready", "valid_count", "proven")
                           if key in data},
                        duration_ms=round((monotonic() - start) * 1000, 3))
            return data, fatal

        try:
            handler, arguments = tools.prepare(call.name, call.arguments)
        except KeyError:
            return respond({"error": "UNKNOWN_TOOL"})
        except ToolInputError as exc:
            return respond({"error": "INVALID_ARGUMENTS", "message": str(exc)})

        for attempt in range(MAX_TOOL_RETRIES + 1):
            try:
                result = handler(**arguments)
                return respond(result)
            except ToolInputError as exc:
                return respond({"error": "INVALID_ARGUMENTS", "message": str(exc)})
            except TransientToolFailure:
                if attempt == MAX_TOOL_RETRIES or (
                    name == "generate_routes" and state.attempts == MAX_ATTEMPTS
                ):
                    return respond({"error": "TRANSIENT_TOOL_FAILURE_EXHAUSTED"}, fatal=True)
                self._retry(name, attempt, state, events)
            except Exception:
                return respond({"error": "PERMANENT_TOOL_FAILURE"}, fatal=True)

    def _retry(self, target, attempt, state, events, retry_after=None):
        delay = max(0.1 * 2**attempt, retry_after or 0.0)
        state.retries += 1
        events.emit("retry", target=target, retry=attempt + 1, delay_s=delay)
        self._sleep(delay)
