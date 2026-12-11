import io
import json
import unittest
from urllib.error import HTTPError, URLError

from nav_agent.agent.provider import (
    ChatCompletionsProvider, Message, ProviderConfig, ProviderFailure, ToolCall, ToolDefinition,
    build_provider,
)


def response(*calls):
    return json.dumps({"choices": [{"message": {
        "role": "assistant", "content": "unused private text", "tool_calls": list(calls),
    }}]}).encode()


class ProviderTests(unittest.TestCase):
    def test_chat_completion_replays_native_messages_and_normalizes_batches(self):
        first = ToolCall("call_1", "inspect_scene", "{}")
        second = ToolCall("call_2", "get_valid_routes", "{}")

        def transport(request, timeout):
            self.assertEqual(request.full_url, "https://model.example/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"), "Bearer local-test-value")
            self.assertEqual(timeout, 2.5)
            body = json.loads(request.data)
            self.assertEqual(body["model"], "configured-model")
            self.assertEqual(body["tool_choice"], "auto")
            self.assertEqual(body["messages"][1]["tool_calls"], [first.wire()])
            self.assertEqual(body["messages"][2]["tool_call_id"], first.id)
            self.assertFalse(body["tools"][0]["function"]["parameters"]["additionalProperties"])
            return response(first.wire(), second.wire())

        config = ProviderConfig("openai", "configured-model", "https://model.example/v1/",
                                "local-test-value", 2.5)
        provider = ChatCompletionsProvider(config, transport)
        history = (Message("user", "test"), Message("assistant", calls=(first,)),
                   Message("tool", "{}", call_id=first.id))
        tools = (ToolDefinition("inspect_scene", "Inspect", {"additionalProperties": False}),)
        self.assertEqual(provider.complete(history, tools), (first, second))
        self.assertNotIn("local-test-value", repr(config))

    def test_environment_defaults_and_injected_mock(self):
        for kind, base in (("openai", "https://api.openai.com/v1"),
                           ("ollama", "http://localhost:11434/v1")):
            config = ProviderConfig.from_env({"LLM_PROVIDER": kind, "LLM_MODEL": "demo"})
            self.assertEqual(config.base_url, base)
            self.assertIsInstance(build_provider(config), ChatCompletionsProvider)
        mock = build_provider(ProviderConfig("mock"), mock_script=[()])
        self.assertEqual(mock.complete((), ()), ())
        with self.assertRaises(ProviderFailure):
            mock.complete((), ())
        for env in ({"LLM_PROVIDER": "invalid"}, {"LLM_TIMEOUT": "nan"},
                    {"LLM_TIMEOUT": "secret-test-value"}, {"LLM_MODEL": "demo",
                    "LLM_BASE_URL": "https://user:password@model.example"}):
            with self.assertRaises(ProviderFailure) as ctx:
                build_provider(ProviderConfig.from_env(env))
            self.assertNotIn("secret-test-value", str(ctx.exception))
            self.assertNotIn("password", str(ctx.exception))

    def test_malformed_duplicate_and_unsupported_responses(self):
        call = ToolCall("call_1", "inspect_scene", "{}").wire()
        for payload, code in (
            (b"{", "MALFORMED_PROVIDER_RESPONSE"),
            (response(call, call), "MALFORMED_TOOL_CALL"),
            (response({**call, "type": "unsupported"}), "MALFORMED_PROVIDER_RESPONSE"),
            (b'{"choices":[{"message":{"role":"assistant","function_call":{}}}]}',
             "LEGACY_FUNCTION_CALL_UNSUPPORTED"),
            (response({"id": "no_name"}), "MALFORMED_PROVIDER_RESPONSE"),
        ):
            with self.subTest(code=code), self.assertRaises(ProviderFailure) as ctx:
                self.provider(lambda *_: payload).complete((), ())
            self.assertEqual(ctx.exception.code, code)

    def test_http_and_transport_errors_are_sanitized(self):
        for exc, retry in [(HTTPError("http://example", 429, "secret", {}, io.BytesIO(b"secret")), True),
                           (HTTPError("http://example", 400, "secret", {}, io.BytesIO(b"secret")), False),
                           (URLError("secret"), True)]:
            def transport(*_):
                raise exc
            with self.assertRaises(ProviderFailure) as ctx:
                self.provider(transport).complete((), ())
            self.assertEqual(ctx.exception.transient, retry)
            self.assertNotIn("secret", str(ctx.exception))

    @staticmethod
    def provider(transport):
        return ChatCompletionsProvider(
            ProviderConfig("ollama", "demo", "http://localhost:11434/v1"),
            transport,
        )
