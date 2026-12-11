import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from nav_agent.agent.provider import ChatCompletionsProvider, ProviderConfig, ProviderFailure
from nav_agent.agent.rate_limit import GenerationPacer


class FakeTime:
    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class RateLimitTests(unittest.TestCase):
    def test_four_starts_per_rolling_minute_and_fifteen_second_spacing(self):
        time = FakeTime()
        pacer = GenerationPacer(4, clock=time.clock, sleeper=time.sleep)
        starts = []
        for _ in range(10):
            pacer.acquire()
            starts.append(time.now)
        self.assertEqual(starts, list(range(0, 150, 15)))
        self.assertTrue(all(sum(start - 60 < other <= start for other in starts) <= 4
                            for start in starts))

    def test_failed_transport_counts_and_retry_after_and_daily_quota(self):
        time = FakeTime()
        pacer = GenerationPacer(4, clock=time.clock, sleeper=time.sleep)
        starts, timings = [], []

        def transport(*_):
            starts.append(time.now)
            if len(starts) == 1:
                raise HTTPError("https://example.invalid", 429, "", {"Retry-After": "8"},
                                io.BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}'))
            if len(starts) == 2:
                raise HTTPError("https://example.invalid", 429, "", {"Retry-After": "9"},
                                io.BytesIO(b'{"error":{"details":[{"violations":[{"quotaId":"RequestsPerDay"}]}]}}'))
            self.fail("Unexpected transport call")

        with patch("nav_agent.agent.provider.GenerationPacer", return_value=pacer):
            provider = ChatCompletionsProvider(
                ProviderConfig("openai", "fixture", "https://example.invalid/v1", requests_per_minute=4),
                transport=transport, transport_sink=timings.append,
            )
        with self.assertRaises(ProviderFailure) as limited:
            provider.complete((), ())
        self.assertTrue(limited.exception.transient)
        self.assertEqual(limited.exception.retry_after, 8)
        time.sleep(limited.exception.retry_after)
        with self.assertRaises(ProviderFailure) as daily:
            provider.complete((), ())
        self.assertEqual(daily.exception.code, "PROVIDER_QUOTA_EXHAUSTED")
        self.assertFalse(daily.exception.transient)
        self.assertEqual(starts, [0, 15])
        self.assertEqual(timings[1]["throttle_wait_ms"], 7000)

    def test_environment_rate_config_is_optional_and_validated(self):
        self.assertIsNone(ProviderConfig.from_env({}).requests_per_minute)
        self.assertEqual(ProviderConfig.from_env({"LLM_REQUESTS_PER_MINUTE": "4"}).requests_per_minute, 4)
        for value in ("0", "-1", "4.1", "1001"):
            with self.subTest(value=value), self.assertRaises(ProviderFailure):
                ProviderConfig.from_env({"LLM_REQUESTS_PER_MINUTE": value})
