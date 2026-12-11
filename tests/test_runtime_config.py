import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from nav_agent.agent.provider import ChatCompletionsProvider, Message, ProviderConfig, ProviderFailure
from nav_agent.runtime.config import ConfigurationError, load_environment


class ProductionConfigTests(unittest.TestCase):
    def test_env_precedence_and_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / ".env"
            file.write_text('LLM_PROVIDER=gemini\nLLM_API_KEY="fixture-value"\n'
                            'LLM_MODEL=gemini-3.8-flash # comment\nOTHER_SECRET=untouched\n')
            file.chmod(0o600)
            env = load_environment(file, {"LLM_MODEL": "override", "OPENAI_API_KEY": "ignored"})
            self.assertEqual(env, {"LLM_PROVIDER": "gemini", "LLM_API_KEY": "fixture-value",
                                   "LLM_MODEL": "override"})
            file.chmod(0o644)
            with self.assertRaisesRegex(ConfigurationError, "group and other"):
                load_environment(file, {})
            file.unlink()
            self.assertEqual(load_environment(file, {"LLM_PROVIDER": "mock"}), {"LLM_PROVIDER": "mock"})

    def test_env_does_not_execute_shell_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / ".env"
            target = Path(directory) / "target"
            target.write_text("LLM_API_KEY=$(touch-file)\n")
            target.chmod(0o600)
            self.assertEqual(load_environment(target, {})["LLM_API_KEY"], "$(touch-file)")
            file.symlink_to(target)
            with self.assertRaises(ConfigurationError):
                load_environment(file, {})

    def test_reasoning_for_supported_adapters_and_usage_allowlist(self):
        scenarios = [
            ("gemini", "", "gemini-3.8-flash", True),
            ("openai", "https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.8-flash", True),
            ("openai", "", "gpt-6.1-terra", True),
            ("openai", "", "gpt-4o-mini", False),
            ("openai", "https://example.invalid/v1", "gpt-6.1-terra", False),
            ("ollama", "", "gemini-ish", False),
        ]
        for kind, endpoint, model, sends_effort in scenarios:
            with self.subTest(kind=kind, endpoint=endpoint, model=model):
                config = ProviderConfig.from_env({
                    "LLM_PROVIDER": kind, "LLM_BASE_URL": endpoint, "LLM_MODEL": model,
                    "LLM_REASONING_EFFORT": "low", "LLM_TIMEOUT": "120",
                })
                usage = []

                def transport(req, timeout):
                    request = json.loads(req.data)
                    self.assertEqual(request.get("reasoning_effort"), "low" if sends_effort else None)
                    self.assertEqual(timeout, 120)
                    return b'{"choices":[{"message":{"role":"assistant"}}],"usage":{"total_tokens":2,"secret":"fixture"}}'

                provider = ChatCompletionsProvider(config, transport, usage.append)
                self.assertEqual(provider.complete((Message("user", "test"),), ()), ())
                self.assertEqual(usage, [{"total_tokens": 2}])

    def test_safe_http_error_codes_and_retries(self):
        cases = [
            (429, {"code": "insufficient_quota"}, {}, "PROVIDER_QUOTA_EXHAUSTED", False),
            (429, {"status": "RESOURCE_EXHAUSTED", "message": "limit: 0 fixture"},
             {}, "PROVIDER_QUOTA_EXHAUSTED", False),
            (429, {"code": "rate_limit_exceeded"}, {"Retry-After": "2"}, "PROVIDER_RATE_LIMITED", True),
            (429, {"code": "rate_limit_exceeded"}, {"Retry-After": "60"}, "PROVIDER_RATE_LIMITED", False),
            (429, {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"}]},
             {}, "PROVIDER_RATE_LIMITED", False),
            (429, {"status": "RESOURCE_EXHAUSTED", "details": [{"violations": [
                {"quotaId": "GenerateRequestsPerDayPerProject"}]}]},
             {}, "PROVIDER_QUOTA_EXHAUSTED", False),
            (401, {"message": "private fixture"}, {}, "PROVIDER_AUTH_FAILURE", False),
            (404, {"status": "NOT_FOUND"}, {}, "PROVIDER_MODEL_UNAVAILABLE", False),
        ]
        config = ProviderConfig("openai", "fixture", "https://example.invalid/v1")
        for status, payload, headers, expected, retry in cases:
            with self.subTest(expected=expected, payload=payload):
                def transport(*_):
                    raise HTTPError("https://example.invalid/v1", status, "private fixture",
                                    headers, io.BytesIO(json.dumps({"error": payload}).encode()))

                with self.assertRaises(ProviderFailure) as ctx:
                    ChatCompletionsProvider(config, transport).complete((), ())
                self.assertEqual((ctx.exception.code, ctx.exception.transient), (expected, retry))
                self.assertNotIn("private fixture", ctx.exception.advice)

        def timeout(*_):
            raise TimeoutError("private fixture")

        with self.assertRaises(ProviderFailure) as ctx:
            ChatCompletionsProvider(config, timeout).complete((), ())
        self.assertEqual(ctx.exception.code, "PROVIDER_TIMEOUT")
        self.assertFalse(ctx.exception.transient)
