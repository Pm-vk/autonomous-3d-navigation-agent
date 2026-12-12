"""Tool-calling protocol and stateless Chat Completions transport."""

import json
import math
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http.client import HTTPException
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from time import monotonic
from typing import Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .rate_limit import GenerationPacer

MAX_BATCH = 16
MAX_ARGUMENT_BYTES = 8192
MAX_RESPONSE_BYTES = 1024 * 1024
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
_PROVIDER_ADVICE = {
    "INVALID_PROVIDER_CONFIGURATION": "Check the model, API endpoint, reasoning effort and timeout configuration.",
    "INVALID_PROVIDER_TIMEOUT": "LLM_TIMEOUT must be a number between 0 and 120 seconds.",
    "UNSUPPORTED_PROVIDER_CONFIGURATION": "Select openai, gemini, ollama, or a configured offline mock.",
    "PROVIDER_AUTH_FAILURE": "The endpoint rejected authentication or project access. Check the credential and permissions.",
    "PROVIDER_MODEL_UNAVAILABLE": "The model is unavailable to the configured project or endpoint. Check the model name and access.",
    "PROVIDER_QUOTA_EXHAUSTED": "The project has exhausted its quota or has no allocation for this model.",
    "PROVIDER_RATE_LIMITED": "The endpoint is temporarily rate limited. Retry after the rate window resets.",
    "PROVIDER_HTTP_429": "The endpoint returned HTTP 429. Check its quota and rate limits before retrying.",
    "PROVIDER_TIMEOUT": "The provider request timed out. Check endpoint availability and LLM_TIMEOUT.",
    "PROVIDER_NETWORK_FAILURE": "The provider could not be reached. Check the endpoint and network.",
}

_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


class ProviderFailure(RuntimeError):
    def __init__(self, code: str, *, transient: bool = False, retry_after: float | None = None):
        super().__init__(code)
        self.code = code
        self.transient = transient
        self.retry_after = retry_after

    @property
    def advice(self) -> str:
        return _PROVIDER_ADVICE.get(self.code, "The model could not complete a tool-calling turn.")


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str
    thought_signature: str | None = field(default=None, repr=False)

    def wire(self, *, include_signature: bool = True) -> dict:
        data = {
            "id": self.id, "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }
        if include_signature and self.thought_signature is not None:
            data["extra_content"] = {"google": {"thought_signature": self.thought_signature}}
        return data


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    calls: tuple[ToolCall, ...] = ()
    call_id: str | None = None

    def wire(self, *, include_signature: bool = True) -> dict:
        data = {"role": self.role, "content": self.content}
        if self.calls:
            data["tool_calls"] = [call.wire(include_signature=include_signature) for call in self.calls]
        if self.call_id is not None:
            data["tool_call_id"] = self.call_id
        return data


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict

    def wire(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters,
        }}


class Provider(Protocol):
    def complete(self, messages: Sequence[Message],
                 tools: Sequence[ToolDefinition]) -> tuple[ToolCall, ...]:
        """Return native tool calls in their original order."""


def validate_batch(calls: tuple[ToolCall, ...]) -> None:
    if not isinstance(calls, tuple) or len(calls) > MAX_BATCH:
        raise ProviderFailure("INVALID_TOOL_BATCH")
    ids = set()
    for call in calls:
        if (not isinstance(call, ToolCall)
                or not isinstance(call.id, str) or not _IDENTIFIER.fullmatch(call.id)
                or not isinstance(call.name, str) or not _IDENTIFIER.fullmatch(call.name)
                or not isinstance(call.arguments, str)
                or len(call.arguments.encode("utf-8", errors="surrogatepass")) > MAX_ARGUMENT_BYTES
                or call.id in ids):
            raise ProviderFailure("MALFORMED_TOOL_CALL")
        ids.add(call.id)


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    kind: str
    model: str = ""
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    timeout: float = 30.0
    reasoning_effort: str = ""
    requests_per_minute: int | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ProviderConfig":
        env = os.environ if env is None else env
        kind = env.get("LLM_PROVIDER", "openai").lower()
        default_base = {
            "openai": "https://api.openai.com/v1", "ollama": "http://localhost:11434/v1",
            "gemini": GEMINI_BASE,
        }.get(kind, "")
        try:
            timeout = float(env.get("LLM_TIMEOUT", "30"))
        except ValueError:
            raise ProviderFailure("INVALID_PROVIDER_TIMEOUT") from None
        rpm = env.get("LLM_REQUESTS_PER_MINUTE", "").strip()
        if rpm and (not re.fullmatch(r"[0-9]{1,4}", rpm) or not 1 <= int(rpm) <= 1000):
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        return cls(kind, env.get("LLM_MODEL", ""), env.get("LLM_BASE_URL") or default_base,
                   env.get("LLM_API_KEY", ""), timeout, env.get("LLM_REASONING_EFFORT", "").strip().lower(),
                   int(rpm) if rpm else None)


def _http_failure(exc: HTTPError, *, retry_ceiling: float = 5) -> ProviderFailure:
    status = exc.code
    with exc:
        try:
            envelope = json.loads(exc.read(16_384))
            if isinstance(envelope, list):
                envelope = envelope[0] if envelope else {}
            error = envelope.get("error", {})
            code = error.get("code") or error.get("type")
            provider_status = error.get("status")
            details = error.get("details", [])
            quota_ids = [
                violation.get("quotaId", "").lower() for item in details
                for violation in item.get("violations", [])
            ]
            zero_quota = bool(re.search(r"limit:\s*0\b", error.get("message", ""), re.I))
            retry_hint = next((item.get("retryDelay") for item in details
                               if str(item.get("@type", "")).endswith("RetryInfo")), None)
        except (ValueError, OSError, AttributeError, TypeError, RecursionError):
            code, provider_status, quota_ids, zero_quota, retry_hint = None, None, [], False, None
        header = exc.headers.get("Retry-After", "") if exc.headers is not None else ""
        try:
            retry_after = float(header)
            if not math.isfinite(retry_after) or retry_after < 0:
                retry_after = None
        except (AttributeError, ValueError, TypeError):
            retry_after = None
            if header:
                try:
                    deadline = parsedate_to_datetime(header)
                    if deadline.tzinfo is not None:
                        retry_after = max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())
                except (ValueError, TypeError, OverflowError):
                    pass
        if retry_after is None and isinstance(retry_hint, str):
            seconds = re.fullmatch(r"([0-9]{1,9}(?:\.[0-9]{1,9})?)s", retry_hint)
            if seconds:
                retry_after = float(seconds[1])

    if status == 429:
        if (code in ("insufficient_quota", "billing_hard_limit_reached", "quota_exceeded")
                or zero_quota or any("perday" in item for item in quota_ids)):
            return ProviderFailure("PROVIDER_QUOTA_EXHAUSTED")
        if code == "rate_limit_exceeded" or any(
            "perminute" in item or "persecond" in item for item in quota_ids
        ) or retry_after is not None:
            return ProviderFailure("PROVIDER_RATE_LIMITED",
                                   transient=retry_after is None or retry_after <= retry_ceiling,
                                   retry_after=retry_after)
        return ProviderFailure("PROVIDER_HTTP_429", transient=True)
    if status in (401, 403) or provider_status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
        return ProviderFailure("PROVIDER_AUTH_FAILURE")
    if status == 404 or code in ("model_not_found", "model_not_available"):
        return ProviderFailure("PROVIDER_MODEL_UNAVAILABLE")
    if status in (400, 422):
        return ProviderFailure(f"TOOL_REQUEST_REJECTED_HTTP_{status}")
    return ProviderFailure(f"PROVIDER_HTTP_{status}",
                           transient=(status == 408 or 500 <= status < 600)
                           and (retry_after is None or retry_after <= retry_ceiling),
                           retry_after=retry_after)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ChatCompletionsProvider:
    def __init__(self, config: ProviderConfig,
                 transport: Callable[[Request, float], bytes] | None = None,
                 usage_sink: Callable[[dict], None] | None = None,
                 transport_sink: Callable[[dict], None] | None = None,
                 wait_sink: Callable[[float], None] | None = None):
        try:
            base = urlsplit(config.base_url)
        except ValueError:
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION") from None
        if (not config.model.strip() or not math.isfinite(config.timeout)
                or not 0 < config.timeout <= 120 or base.scheme not in {"http", "https"}
                or not base.hostname or base.username is not None or base.password is not None
                or base.query or base.fragment or any(
                    not 33 <= ord(char) <= 126 for char in config.base_url
                ) or any(not 33 <= ord(char) <= 126 for char in config.api_key)):
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        effort = config.reasoning_effort
        if effort not in {"", "none", "minimal", "low", "medium", "high", "xhigh"}:
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        self._gemini = base.hostname == "generativelanguage.googleapis.com"
        if config.kind == "gemini" and (not self._gemini or base.scheme != "https"):
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        if self._gemini and base.scheme != "https":
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        if config.api_key and base.scheme != "https" and base.hostname not in {
            "localhost", "127.0.0.1", "::1",
        }:
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        model = config.model.lower()
        if self._gemini and re.search(r"(?:^|/)gemini-(?:2\.5|[34](?:[.-]|$))", model):
            accepted = {"low", "medium", "high"}
            if model.startswith("gemini-2.5"):
                accepted.add("minimal")
                if "flash" in model:
                    accepted.add("none")
            elif model.startswith("gemini-4"):
                accepted |= {"minimal"}
                if model.startswith(("gemini-4-neon", "gemini-4-hydrogen")):
                    accepted.add("xhigh")
            if effort and effort not in accepted:
                raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
            self._effort = effort
        elif (base.hostname == "api.openai.com" and "-chat-" not in model
              and re.match(r"(?:gpt-[56](?:[.-]|$)|o[134](?:[.-]|$))", model)):
            self._effort = effort
        else:
            self._effort = ""
        self._config = config
        self._usage_sink = usage_sink
        self._transport_sink = transport_sink
        self._wait_sink = wait_sink
        rpm = config.requests_per_minute
        if rpm is not None and (type(rpm) is not int or not 1 <= rpm <= 1000):
            raise ProviderFailure("INVALID_PROVIDER_CONFIGURATION")
        self._pacer = GenerationPacer(rpm) if rpm is not None else None
        self._endpoint = config.base_url.rstrip("/") + "/chat/completions"
        self._transport = transport if transport is not None else self._read

    @staticmethod
    def _read(request: Request, timeout: float) -> bytes:
        deadline = monotonic() + timeout
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            raw = bytearray()
            while len(raw) <= MAX_RESPONSE_BYTES:
                if monotonic() >= deadline:
                    raise TimeoutError
                chunk = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            return bytes(raw)

    def complete(self, messages, tools) -> tuple[ToolCall, ...]:
        config = self._config
        headers = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        body = {
            "model": config.model,
            "messages": [message.wire(include_signature=self._gemini) for message in messages],
            "tools": [tool.wire() for tool in tools], "tool_choice": "auto", "stream": False,
        }
        if self._effort:
            body["reasoning_effort"] = self._effort
        try:
            request = Request(self._endpoint, json.dumps(body, allow_nan=False).encode(),
                              headers=headers, method="POST")
            waited = self._pacer.acquire(self._wait_sink) if self._pacer is not None else 0.0
            started = monotonic()
            try:
                raw = self._transport(request, config.timeout)
            finally:
                if self._transport_sink is not None:
                    self._transport_sink({
                        "throttle_wait_ms": round(waited * 1000, 3),
                        "http_duration_ms": round((monotonic() - started) * 1000, 3),
                    })
        except HTTPError as exc:
            raise _http_failure(exc, retry_ceiling=120 if self._pacer is not None else 5) from None
        except (URLError, OSError, HTTPException) as exc:
            cause = exc.reason if isinstance(exc, URLError) else exc
            code = "PROVIDER_TIMEOUT" if isinstance(cause, TimeoutError) else "PROVIDER_NETWORK_FAILURE"
            # A timed-out generation may already have run upstream.
            raise ProviderFailure(code, transient=code != "PROVIDER_TIMEOUT") from None
        except ValueError:
            raise ProviderFailure("INVALID_PROVIDER_REQUEST") from None

        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderFailure("PROVIDER_RESPONSE_TOO_LARGE")
        try:
            envelope = json.loads(raw)
            message = envelope["choices"][0]["message"]
            if message["role"] != "assistant":
                raise ValueError
            calls = message.get("tool_calls", [])
            if not isinstance(calls, list) or len(calls) > MAX_BATCH:
                raise ValueError
            if message.get("function_call") is not None:
                raise ProviderFailure("LEGACY_FUNCTION_CALL_UNSUPPORTED")
            if any(call["type"] != "function" for call in calls):
                raise ValueError
            result = tuple(self._parse_call(call) for call in calls)
        except (ValueError, TypeError, IndexError, KeyError, RecursionError):
            raise ProviderFailure("MALFORMED_PROVIDER_RESPONSE") from None
        validate_batch(result)
        usage = envelope.get("usage")
        if self._usage_sink is not None and isinstance(usage, dict):
            counts = {key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                      if type(usage.get(key)) is int and usage[key] >= 0}
            response_model = envelope.get("model")
            if (isinstance(response_model, str)
                    and (response_model == config.model or response_model.startswith(config.model + "-"))
                    and (not config.api_key or config.api_key not in response_model)):
                counts["model"] = response_model
            if counts:
                self._usage_sink(counts)
        return result

    def _parse_call(self, call: dict) -> ToolCall:
        signature = None
        if self._gemini and "extra_content" in call:
            extra = call["extra_content"]
            if isinstance(extra, dict) and isinstance(extra.get("google"), dict):
                signature = extra["google"].get("thought_signature")
                if signature is not None and (not isinstance(signature, str) or not signature):
                    raise ValueError("Invalid Gemini continuation metadata")
        return ToolCall(call["id"], call["function"]["name"],
                        call["function"]["arguments"], signature)


class ScriptedProvider:
    """Deterministic offline provider driven by an injected test script."""

    def __init__(self, script: Sequence[tuple[ToolCall, ...] | ProviderFailure]):
        self._script = iter(script)

    def complete(self, messages, tools) -> tuple[ToolCall, ...]:
        response = next(self._script, None)
        if response is None:
            raise ProviderFailure("MOCK_SCRIPT_EXHAUSTED")
        if isinstance(response, ProviderFailure):
            raise response
        validate_batch(response)
        return response


def build_provider(config: ProviderConfig | None = None, *, mock_script=None,
                   usage_sink: Callable[[dict], None] | None = None,
                   transport_sink: Callable[[dict], None] | None = None,
                   wait_sink: Callable[[float], None] | None = None) -> Provider:
    config = ProviderConfig.from_env() if config is None else config
    if config.kind == "mock" and mock_script is not None:
        return ScriptedProvider(mock_script)
    if config.kind in {"openai", "gemini", "ollama"}:
        return ChatCompletionsProvider(config, usage_sink=usage_sink, transport_sink=transport_sink,
                                       wait_sink=wait_sink)
    raise ProviderFailure("UNSUPPORTED_PROVIDER_CONFIGURATION")
