"""Exercise credential failover without contacting the provider."""

import json
import unittest
from unittest.mock import patch

import httpx

from app.llm.client import APIError, CallBudget, GoogleProvider, call_with_retry
from app.tracer import Tracer


class GeminiFailoverTests(unittest.TestCase):
    def test_rate_limit_uses_second_key_and_traces_both_attempts(self):
        provider = GoogleProvider("demo", ["dummy-primary", "dummy-backup"])
        tracer = Tracer()
        budget = CallBudget(max_calls=2)
        prompt = "Rehearsal " * 60
        limited = httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED"}})
        success = httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps({"ok": True})}]}}],
            "usageMetadata": {"promptTokenCount": 22, "candidatesTokenCount": 5, "totalTokenCount": 27},
        })
        with patch("app.llm.client.httpx.post", side_effect=[limited, success]) as request:
            result = call_with_retry(provider, prompt, {}, budget,
                                     observe=tracer.recorder("demo", "reading", "update-1"))
        self.assertEqual(result, {"ok": True})
        self.assertEqual([call.kwargs["headers"]["x-goog-api-key"] for call in request.call_args_list],
                         ["dummy-primary", "dummy-backup"])
        self.assertEqual(budget.calls, 2)
        entries = tracer.export()
        self.assertEqual([row["input"] for row in entries], [prompt, prompt])
        self.assertEqual([row["tokens_total"] for row in entries], ["not reported", 27])
        self.assertNotIn("dummy-", json.dumps(entries))

    def test_fallback_cannot_exceed_the_call_budget(self):
        provider = GoogleProvider("demo", ["dummy-primary", "dummy-backup"])
        budget = CallBudget(max_calls=1)
        with patch("app.llm.client.httpx.post", return_value=httpx.Response(
            429, json={"error": {"status": "RESOURCE_EXHAUSTED"}},
        )) as request:
            with self.assertRaises(APIError):
                call_with_retry(provider, "Try once", {}, budget)
        request.assert_called_once()
        self.assertEqual(budget.calls, 1)
