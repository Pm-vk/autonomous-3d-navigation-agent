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

    def test_gemini_replays_only_google_signature_on_original_call(self):
        signature = "opaque-signature-fixture"
        signed = ToolCall("first", "inspect_scene", "{}").wire()
        signed["extra_content"] = {"google": {"thought_signature": signature}, "unused": 1}
        unsigned = ToolCall("second", "get_valid_routes", "{}").wire()
        requests = []

        def transport(request, timeout):
            requests.append(json.loads(request.data))
            return response(signed, unsigned) if len(requests) == 1 else response()

        config = ProviderConfig("openai", "gemini-test",
                                "https://generativelanguage.googleapis.com/v1beta/openai/")
        provider = ChatCompletionsProvider(config, transport)
        prompt = Message("user", "Inspect the scene")
        calls = provider.complete((prompt,), ())
        self.assertNotIn(signature, repr(calls))
        provider.complete((prompt, Message("assistant", calls=calls),
                           Message("tool", "{}", call_id="first"),
                           Message("tool", "{}", call_id="second")), ())
        replay = requests[1]["messages"][1]["tool_calls"]
        self.assertEqual(replay[0]["extra_content"], {"google": {"thought_signature": signature}})
        self.assertEqual(replay[1], unsigned)
        self.assertEqual([message["tool_call_id"] for message in requests[1]["messages"][2:]],
                         ["first", "second"])

        for kind, url in (("openai", "https://api.openai.com/v1"),
                          ("ollama", "http://localhost:11434/v1")):
            def other_transport(request, timeout):
                assistant = json.loads(request.data)["messages"][0]
                self.assertNotIn("extra_content", assistant["tool_calls"][0])
                return response(signed)

            other = ChatCompletionsProvider(ProviderConfig(kind, "test", url), other_transport)
            parsed = other.complete((Message("assistant", calls=calls),), ())
            self.assertIsNone(parsed[0].thought_signature)

    def test_environment_defaults_and_injected_mock(self):
        for kind, base in (("openai", "https://api.openai.com/v1"),
                           ("ollama", "http://localhost:11434/v1")):
            config = ProviderConfig.from_env({"LLM_PROVIDER": kind, "LLM_MODEL": "demo"})
            self.assertEqual(config.base_url, base)
            self.assertIsInstance(build_provider(config), ChatCompletionsProvider)
        gemini = ProviderConfig.from_env({
            "LLM_PROVIDER": "openai", "LLM_MODEL": "gemini-test",
            "LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai/",
            "LLM_API_KEY": "google-fixture", "OPENAI_API_KEY": "stale-fixture",
            "OPENAI_BASE_URL": "https://other.example/v1", "OPENAI_MODEL": "stale-model",
        })
        self.assertEqual(gemini.api_key, "google-fixture")
        self.assertEqual(gemini.model, "gemini-test")
        self.assertIn("generativelanguage.googleapis.com", gemini.base_url)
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
