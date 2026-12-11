"""Tool-calling protocol and stateless Chat Completions transport."""

import json
import math
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http.client import HTTPException
from time import monotonic
from typing import Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_BATCH = 16
MAX_ARGUMENT_BYTES = 8192
MAX_RESPONSE_BYTES = 1024 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


class ProviderFailure(RuntimeError):
    def __init__(self, code: str, *, transient: bool = False):
        super().__init__(code)
        self.code = code
        self.transient = transient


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

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ProviderConfig":
        env = os.environ if env is None else env
        kind = env.get("LLM_PROVIDER", "openai").lower()
        default_base = {
            "openai": "https://api.openai.com/v1", "ollama": "http://localhost:11434/v1",
        }.get(kind, "")
        try:
            timeout = float(env.get("LLM_TIMEOUT", "30"))
        except ValueError:
            raise ProviderFailure("INVALID_PROVIDER_TIMEOUT") from None
        return cls(kind, env.get("LLM_MODEL", ""), env.get("LLM_BASE_URL") or default_base,
                   env.get("LLM_API_KEY", ""), timeout)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ChatCompletionsProvider:
    def __init__(self, config: ProviderConfig,
                 transport: Callable[[Request, float], bytes] | None = None):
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
        self._config = config
        self._gemini = base.hostname == "generativelanguage.googleapis.com"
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
        try:
            request = Request(self._endpoint, json.dumps(body, allow_nan=False).encode(),
                              headers=headers, method="POST")
            raw = self._transport(request, config.timeout)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (400, 422):
                raise ProviderFailure(f"TOOL_REQUEST_REJECTED_HTTP_{code}") from None
            raise ProviderFailure(f"PROVIDER_HTTP_{code}",
                                  transient=code in (408, 429) or 500 <= code < 600) from None
        except (URLError, OSError, HTTPException):
            raise ProviderFailure("PROVIDER_NETWORK_FAILURE", transient=True) from None
        except ValueError:
            raise ProviderFailure("INVALID_PROVIDER_REQUEST") from None

        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderFailure("PROVIDER_RESPONSE_TOO_LARGE")
        try:
            message = json.loads(raw)["choices"][0]["message"]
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


def build_provider(config: ProviderConfig | None = None, *, mock_script=None) -> Provider:
    config = ProviderConfig.from_env() if config is None else config
    if config.kind == "mock" and mock_script is not None:
        return ScriptedProvider(mock_script)
    if config.kind in {"openai", "ollama"}:
        return ChatCompletionsProvider(config)
    raise ProviderFailure("UNSUPPORTED_PROVIDER_CONFIGURATION")
