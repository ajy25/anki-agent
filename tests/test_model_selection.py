"""Model routing regressions; no live deck access or inference calls."""

import importlib
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")

from ankiagent import llm, llm_client


GPT = "openai/gpt-6-luna"
DEEPSEEK = "deepseek/deepseek-v4.1-flash-1214"


def response(content="Answer", tool_calls=None):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=content, tool_calls=tool_calls or [])
    )])


class ModelSelectionTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "LLM_PROVIDER": "openrouter", "LLM_MODEL": GPT, "LLM_REASONING_EFFORT": "low",
        })
        env.start()
        self.addCleanup(env.stop)
        self.client = app_module.app.test_client()
        self.create = Mock(return_value=response())
        self.fake_client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        ))
        client_patch = patch.object(llm, "get_client", return_value=self.fake_client)
        client_patch.start()
        self.addCleanup(client_patch.stop)

    def test_picker_and_default(self):
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn(f'value="{GPT}" selected', page)
        self.assertIn(f'value="{DEEPSEEK}"', page)
        self.assertIn('value="openrouter/free" data-efforts="auto" data-default-effort="auto">OpenRouter Free Router', page)
        self.assertEqual(llm_client.get_model(), GPT)
        self.assertEqual(llm_client.get_model(DEEPSEEK), DEEPSEEK)
        self.assertEqual(llm_client.reasoning_kwargs(DEEPSEEK), {"extra_body": {"reasoning": {"effort": "low"}}})

    def test_api_routes_selected_model_and_legacy_default(self):
        cases = [
            ("/api/tutor", "tutor_chat", {"messages": [{"role": "user", "content": "heart"}]}, ("Answer", [], {})),
            ("/api/search_assist", "assisted_search", {"q": "heart"}, ([], {}, {})),
            ("/api/deep_search", "deep_search", {"q": "heart"}, {"status": "results", "results": []}),
        ]
        for route, function, body, result in cases:
            for model in (GPT, DEEPSEEK, llm_client.FREE_ROUTER, None):
                with self.subTest(route=route, model=model), patch.object(llm, function, return_value=result) as call:
                    payload = {**body, **({"model": model} if model else {})}
                    self.assertEqual(self.client.post(route, json=payload).status_code, 200)
                    self.assertEqual(call.call_args.kwargs["model"], model or GPT)
                    if model == llm_client.FREE_ROUTER:
                        self.assertEqual(call.call_args.kwargs["effort"], "auto")

    def test_free_router_forces_search_without_paid_model_fallback(self):
        free = llm_client.FREE_ROUTER
        self.assertEqual(llm_client.get_effort(free), "auto")
        with self.assertRaisesRegex(ValueError, "effort"):
            llm_client.get_effort(free, "high")
        self.create.side_effect = [RuntimeError("tool_choice is not supported"), response("Answer [1].")]
        with patch.object(llm.search, "fast_search", return_value=[{"guid":"one", "front":"Fact"}]) as search:
            answer, sources, debug = llm.tutor_chat([{"role":"user","content":"Explain fact"}],
                                                    model=free, effort="auto", deck="Study")
        self.assertEqual(answer, "Answer [1].")
        self.assertTrue(sources[0]["cited"])
        self.assertTrue(debug["tool_choice_fallback"])
        self.assertEqual(search.call_args.kwargs["deck"], "Study")
        self.assertEqual(self.create.call_count, 2)
        for call in self.create.call_args_list:
            self.assertEqual(call.kwargs["model"], "openrouter/free")
            self.assertNotIn("extra_body", call.kwargs)
            self.assertNotIn("temperature", call.kwargs)
        self.assertEqual(debug["usage"]["cost_usd"], 0)
        self.assertGreater(debug["usage"]["input_tokens"], 0)
        self.assertFalse(debug["usage"]["unpriced"])

    def test_free_chat_preserves_separately_reported_embedding_fees(self):
        usage = llm.TutorUsage(llm_client.FREE_ROUTER, None)
        usage.report(0, 0, {"prompt_tokens": 850, "completion_tokens": 46}, final=True)
        self.assertEqual(usage.total["cost_usd"], 0)
        self.assertFalse(usage.total["estimated"] or usage.total["unpriced"])
        usage.report(0, 0, {"prompt_tokens": 30, "completion_tokens": 0, "cost": .0000006}, final=True)
        usage.report(0, 0, {"prompt_tokens": 150, "completion_tokens": 32, "cost": 0}, final=True)
        self.assertEqual(usage.total["cost_usd"], .0000006)
        self.assertEqual((usage.total["input_tokens"], usage.total["output_tokens"]), (1030, 78))

    def test_invalid_models_rejected_before_inference(self):
        for route in ("/api/tutor", "/api/search_assist", "/api/deep_search"):
            for model in ("unknown", "", [], {}, 123):
                with self.subTest(route=route, model=model):
                    res = self.client.post(route, json={"model": model, "q": "heart"})
                    self.assertEqual(res.status_code, 400)
                    self.assertIn("Unsupported model", res.get_json()["error"])
        self.create.assert_not_called()

    def test_effort_is_validated_for_each_model_and_route(self):
        self.assertEqual(llm_client.get_effort(llm_client.HY), "none")
        for route in ("/api/tutor", "/api/search_assist", "/api/deep_search"):
            for bad in ("max", "bogus", 9, {}):
                result = self.client.post(route, json={"model":llm_client.HY, "effort":bad, "q":"heart"})
                self.assertEqual(result.status_code, 400)
                self.assertIn("effort", result.get_json()["error"])
        self.create.assert_not_called()
        with patch.dict(os.environ, {"LLM_MODEL":"google/gemini-3.8-flash"}):
            self.assertEqual(llm_client.get_model(), GPT)
            self.assertNotIn("google/gemini", self.client.get("/").text)

    def test_forced_search_survives_a_provider_that_ignores_tool_choice(self):
        self.create.side_effect = [response("Ungrounded."), response("Grounded [1].")]
        with patch.object(llm.search, "fast_search", return_value=[{"guid":"found","front":"fact"}]) as lookup:
            answer, sources, debug = llm.tutor_chat([{"role":"user","content":"Explain reflexes"}],
                                                   model=llm_client.HY, effort="high", deck="Neuro")
        self.assertEqual(answer, "Grounded [1].")
        self.assertEqual(sources[0]["guid"], "found")
        self.assertEqual(lookup.call_args.kwargs["deck"], "Neuro")
        self.assertTrue(debug["tool_choice_fallback"])
        for call in self.create.call_args_list:
            self.assertEqual(call.kwargs["extra_body"]["reasoning"]["effort"], "high")
        self.assertNotIn("Ungrounded", str(self.create.call_args.kwargs["messages"]))

    def test_tutor_requests_keep_their_model(self):
        # Interleaved sessions must not mutate a shared/global model setting.
        first = llm.AgentSession("heart", model=DEEPSEEK)
        second = llm.AgentSession("heart", model=GPT)
        for session in (second, first, second):
            _, _, debug = session.run()
            self.assertEqual(self.create.call_args.kwargs["model"], session.model)
            self.assertEqual(debug["model"], session.model)
        self.assertEqual(llm_client.get_model(), GPT)

    def test_tutor_tool_loop_and_forced_finalization(self):
        tool = SimpleNamespace(id="call-1", function=SimpleNamespace(
            name="search_deck", arguments='{"query":"heart"}'
        ))
        for model in (GPT, DEEPSEEK):
            self.create.reset_mock()
            self.create.side_effect = [response(tool_calls=[tool]), response("Final")]
            with patch.object(llm.search, "fast_search", return_value=[]):
                answer, _, debug = llm.tutor_chat(
                    [{"role": "user", "content": "heart"}], model=model, max_iterations=1
                )
            self.assertEqual(answer, "Final")
            self.assertTrue(debug["forced_finalize"])
            self.assertEqual([call.kwargs["model"] for call in self.create.call_args_list], [model, model])
            self.assertEqual(self.create.call_args.kwargs["extra_body"]["reasoning"]["effort"], "low")

    def test_assisted_search_uses_selected_model(self):
        self.create.return_value = response('{"query":"heart"}')
        with patch.object(llm, "_run_assist_plan", return_value=[]):
            _, _, debug = llm.assisted_search("heart", model=DEEPSEEK)
        self.assertEqual(debug["model"], DEEPSEEK)
        self.assertEqual(self.create.call_args.kwargs["model"], DEEPSEEK)

    def test_deep_search_threads_use_selected_model(self):
        pool = [{"guid": str(i), "front": "heart"} for i in range(25)]
        self.create.return_value = response('{"keep":[{"i":0,"why":"matches"}]}')
        with patch.object(llm, "_run_assist_plan", return_value=pool):
            out = llm.deep_search("heart", model=DEEPSEEK, effort="high")
        self.assertEqual(out["debug"]["model"], DEEPSEEK)
        self.assertEqual(out["debug"]["batches"], 3)
        # One scout call and three parallel screening calls.
        self.assertEqual(self.create.call_count, 4)
        self.assertEqual({c.kwargs["extra_body"]["reasoning"]["effort"] for c in self.create.call_args_list}, {"high"})
        self.assertEqual({call.kwargs["model"] for call in self.create.call_args_list}, {DEEPSEEK})


if __name__ == "__main__":
    unittest.main()
