"""Retry behavior and per-thread search connections with local test data."""

import importlib
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest, llm, search
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")


class FakeRateLimit(Exception):
    status_code = 429


class FakeServerError(Exception):
    status_code = 503


class FakeClient:
    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(llm, "_sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def test_daily_limit_fails_at_once_with_a_clear_message(self):
        client = FakeClient([FakeRateLimit(
            "Rate limit reached for model `openai/gpt-6-luna` on tokens per day (TPD): "
            "Limit 200000, Used 199660, Requested 1326. Please try again in 7m5.952s.")])
        with self.assertRaises(llm.RateLimitExhausted) as ctx:
            llm._create(client, model="openai/gpt-6-luna")
        self.assertEqual(client.calls, 1)
        self.sleep.assert_not_called()
        self.assertIn("daily token limit", str(ctx.exception))
        self.assertIn("7 minutes", str(ctx.exception))

    def test_daily_limit_with_a_short_wait_is_retried(self):
        client = FakeClient([FakeRateLimit("tokens per day (TPD). Please try again in 18.2s.")])
        self.assertEqual(llm._create(client, model="m"), "ok")
        self.assertEqual(client.calls, 2)
        client = FakeClient([FakeRateLimit("tokens per day (TPD).")])     # no wait stated
        with self.assertRaises(llm.RateLimitExhausted):
            llm._create(client, model="m")

    def test_long_wait_fails_at_once(self):
        client = FakeClient([FakeRateLimit("tokens per minute (TPM). Please try again in 1m30s.")])
        with self.assertRaises(llm.RateLimitExhausted):
            llm._create(client, model="m")
        self.assertEqual(client.calls, 1)

    def test_short_wait_is_shown_then_retried(self):
        client = FakeClient([FakeRateLimit("tokens per minute (TPM). Please try again in 2.5s.")])
        waits = []
        self.assertEqual(llm._create(client, model="m", on_wait=waits.append), "ok")
        self.assertEqual(waits, [3.0])
        self.assertEqual(client.calls, 2)

    def test_server_error_is_retried_once(self):
        client = FakeClient([FakeServerError("503")])
        self.assertEqual(llm._create(client, model="m"), "ok")
        client = FakeClient([FakeServerError("503"), FakeServerError("503")])
        with self.assertRaises(FakeServerError):
            llm._create(client, model="m")

    def test_retry_after_parsing(self):
        self.assertEqual(llm._retry_after(Exception("try again in 7m5.5s")), 425.5)
        self.assertEqual(llm._retry_after(Exception("try again in 1h2m")), 3720.0)
        self.assertAlmostEqual(llm._retry_after(Exception("try again in 530ms")), 0.53)
        self.assertIsNone(llm._retry_after(Exception("slow down")))

    def test_chat_stops_without_retrying_and_reports_the_message(self):
        runs = []

        def run(self, **kw):
            runs.append(1)
            raise llm.RateLimitExhausted("OpenRouter's daily token limit for m is used up.")

        events = []
        with patch.object(llm.AgentSession, "run", run):
            answer, sources, debug = llm.tutor_chat(
                [{"role": "user", "content": "Explain GI"}], on_event=events.append)
        self.assertEqual((answer, sources, len(runs)), ("", [], 1))
        self.assertEqual(debug["user_error"], "OpenRouter's daily token limit for m is used up.")
        self.assertEqual(events[-1]["step"]["type"], "error")

    def test_endpoint_returns_the_rate_limit_message(self):
        debug = {"error": "rate_limited", "user_error": "OpenRouter's daily token limit is used up."}
        with patch.object(llm, "tutor_chat", return_value=("", [], debug)):
            res = app_module.app.test_client().post(
                "/api/tutor", json={"messages": [{"role": "user", "content": "move"}]})
        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.get_json()["error"], "OpenRouter's daily token limit is used up.")


class ConnectionPerThreadTests(unittest.TestCase):
    """A shared connection across server threads crashed SQLite; each thread
    must get its own."""

    def test_threads_get_separate_connections_and_reset_reopens(self):
        import tempfile
        import threading
        path = os.path.join(tempfile.mkdtemp(), "idx.db")
        sqlite3.connect(path).close()
        seen = []
        t = threading.Thread(target=lambda: seen.append(search.get_conn(path)))
        t.start()
        t.join()
        mine = search.get_conn(path)
        self.assertIsNot(seen[0], mine)
        self.assertIs(search.get_conn(path), mine)        # reused within a thread
        search.reset_conn()
        self.assertIsNot(search.get_conn(path), mine)     # reopened after a reset
        search.reset_conn()


if __name__ == "__main__":
    unittest.main()
