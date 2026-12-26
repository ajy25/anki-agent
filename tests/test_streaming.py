"""Streaming deltas, tool calls, retry boundaries, and client cancellation."""
import importlib
import json
import os
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")
from ankiagent import llm


def chunk(text=None, reasoning=None, tools=None, finish=None):
    return NS(choices=[NS(delta=NS(content=text, reasoning=reasoning, tool_calls=tools), finish_reason=finish)])


class Stream:
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False
    def __iter__(self):
        return iter(self.chunks)
    def close(self):
        self.closed = True


def after_search(create):
    """Model the mandatory first round before testing answer streaming in isolation."""
    def request(**kwargs):
        if isinstance(kwargs.get("tool_choice"), dict):
            tool = NS(index=0, id="lookup", function=NS(name="search_deck", arguments='{"query":"heart"}'))
            hit = chunk(tools=[tool], finish="tool_calls")
            hit.usage = dict(prompt_tokens=0, completion_tokens=0, cost=0)
            return Stream([hit])
        return create(**kwargs)
    return client_for(request)


def client_for(create):
    return NS(chat=NS(completions=NS(create=create)))


class StreamingTests(unittest.TestCase):
    def setUp(self):
        for patcher in (
            patch.dict(os.environ, {"LLM_PROVIDER": "openrouter", "LLM_MODEL": "openai/gpt-6-luna"}),
            patch.object(llm.time, "sleep"),
            patch.object(llm.search, "fast_search", return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_ambient_holds_comparison_until_both_sources_can_be_checked(self):
        related = [{"guid": "b", "front": "Beta", "back": "Lower"}]
        opening = "**Alpha** increases the signal [1].\n\n**Pharmacology**\n- **Target** — Alpha [1].\n\n"
        first = "- **Alpha** — higher [1].\n"
        second = "- **Beta** — lower [2]."
        for hits, bullet1, bullet2, keep in (
            (related, first, second, True),
            ([], first, second, False),  # An unverified preloaded neighbor alone is insufficient.
            (related, first, second.replace("[2]", "[99]"), False),
            (related, first, second.replace("[2]", "[1]"), False),
            (related, first.replace("[1]", ""), second, False),
            (related, first, second.replace("[2]", ""), False),
        ):
            with self.subTest(hits=len(hits), first=bullet1, second=bullet2):
                events = []
                call = NS(index=0, id="alt", function=NS(name="search_deck", arguments='{"query":"beta lower"}'))
                create = Mock(side_effect=[
                    Stream([chunk(tools=[call], finish="tool_calls")]),
                    Stream([chunk(text=opening + "**Te"), chunk(text="ll them ap"),
                            chunk(text="art**\n" + bullet1), chunk(text=bullet2, finish="stop")]),
                ])
                with patch.object(llm, "get_client", return_value=client_for(create)), \
                        patch.object(llm.search, "related_notes", return_value=related), \
                        patch.object(llm.search, "fast_search", return_value=hits) as lookup:
                    answer, sources, debug = llm.tutor_chat(
                        [{"role":"user","content":"Alpha"}], deck="Scope",
                        review_note={"guid":"a", "front":"Alpha"}, on_event=events.append)
                self.assertEqual(lookup.call_args.args[0], "beta lower")
                self.assertEqual(lookup.call_args.kwargs["deck"], "Scope")
                self.assertEqual(create.call_args_list[0].kwargs["tool_choice"]["function"]["name"], "search_deck")
                partial = "".join(e["text"] for e in events if e["event"] == "answer_delta")
                self.assertEqual(partial, opening)
                self.assertTrue(answer.startswith(opening.strip()))
                self.assertEqual("Tell them apart" in answer, keep)
                self.assertEqual("Beta" in answer, keep)
                self.assertEqual(bool(debug.get("comparison_omitted")), not keep)
                self.assertEqual(debug["cited"], [1, 2] if keep else [1])
                self.assertEqual([s["ref"] for s in sources if s["cited"]], ["1", "2"] if keep else ["1"])
                self.assertEqual(create.call_count, 2)

    def test_ambient_keeps_multiple_verified_alternatives_and_filters_only_invalid_ones(self):
        hits = [{"guid": "b", "front": "Beta", "back": "Low"}, {"guid": "c", "front": "Gamma", "back": "High"}]
        neighbors = hits + [{"guid": "d", "front": "Noise", "back": "Unrelated"}]
        opening = "Alpha [1].\n\n"
        section = "### Tell them apart\n- Alpha [1].\n- Beta [2].\n"
        extra = "\n\n**Extra context**\nAn analogy."
        for bad in ("", "- Unsupported [99].\n", "- Same card [1].\n",
                    "- Preloaded only [4].\n", "- Missing citation.\n"):
            with self.subTest(bad=bad):
                events = []
                create = Mock(return_value=Stream([
                    chunk(text=opening + section + bad),
                    chunk(text="- Gamma [3]." + extra, finish="stop"),
                ]))
                with patch.object(llm, "get_client", return_value=after_search(create)), \
                        patch.object(llm.search, "related_notes", return_value=neighbors), \
                        patch.object(llm.search, "fast_search", return_value=hits):
                    answer, sources, debug = llm.tutor_chat(
                        [{"role": "user", "content": "Alpha"}],
                        review_note={"guid": "a", "front": "Alpha"}, on_event=events.append)
                partial = "".join(e["text"] for e in events if e["event"] == "answer_delta")
                self.assertEqual(partial, opening)
                self.assertEqual(answer, opening + section + "- Gamma [3]." + extra + "\n\n**Deck yield** · Untagged")
                self.assertEqual(debug["cited"], [1, 2, 3])
                self.assertEqual([s["ref"] for s in sources if s["cited"]], ["1", "2", "3"])
                self.assertNotIn("comparison_omitted", debug)
                self.assertEqual(bool(debug.get("comparison_filtered")), bool(bad))

    def test_multiple_comparisons_require_a_valid_anchor_and_one_other_source(self):
        opening = "Answer [1]."
        heading = "\n\n**Tell them apart**\n"
        for bullets in ("1. A [9]\n2. B [2]\n3. C [3]", "- A [1]\n- B [1]\n- C [8]"):
            self.assertEqual(llm._check_ambient_comparison(opening + heading + bullets, {2, 3}), opening)
        valid = opening + heading + "1. A [1]\n2. B [2]\n3. C [3]"
        self.assertEqual(llm._check_ambient_comparison(valid + "\n4. D [99]", {2, 3}), valid)

    def test_ambient_ignores_unsearched_draft_and_keeps_clinical_section(self):
        for ignored in (Stream([chunk(text="Premature answer", finish="stop")]),
                        RuntimeError("tool_choice is not supported")):
            events = []
            response = ("Answer [1].\n\n### Tell them apart\n- One [1].\n- Fiction [7].\n\n"
                        "**Pathology**\n- **Site** — Example [1].")
            create = Mock(side_effect=[ignored, Stream([chunk(text=response, finish="stop")])])
            with patch.object(llm, "get_client", return_value=client_for(create)), \
                    patch.object(llm.search, "related_notes", return_value=[
                        {"guid": "unrelated", "front":"Noise", "back":"Other"}]), \
                    patch.object(llm.search, "fast_search", return_value=[]) as lookup:
                answer, _, debug = llm.tutor_chat(
                    [{"role":"user","content":"Afferent signal"}], deck="Study",
                    review_note={"guid":"current","front":"Afferent signal"}, on_event=events.append)
            self.assertTrue(debug["tool_choice_fallback"])
            self.assertEqual(lookup.call_args.args[0], "Afferent signal")
            self.assertEqual(lookup.call_args.kwargs["deck"], "Study")
            self.assertNotIn("Premature", str(events))
            self.assertNotIn("Fiction", str(events))
            self.assertNotIn("Fiction", answer)
            self.assertIn("**Pathology**", answer)
            self.assertEqual(create.call_count, 2)

    def test_openrouter_usage_includes_retries_and_cached_input_once(self):
        first = chunk(text="Your message is empty.", finish="stop")
        first.usage = NS(prompt_tokens=1000, completion_tokens=20,
                                   prompt_tokens_details=NS(cached_tokens=400))
        second = chunk(text="Answer.", finish="stop")
        second.usage = {"prompt_tokens": 2000, "completion_tokens": 80}
        repeated = NS(choices=[], usage=second.usage)
        create = Mock(side_effect=[Stream([first]), Stream([second, repeated])])
        events = []
        with patch.object(llm, "get_client", return_value=after_search(create)):
            answer, _, debug = llm.tutor_chat([{"role":"user", "content":"Explain"}], on_event=events.append)
        self.assertEqual(answer, "Answer.")
        self.assertEqual(debug["response_retries"], 1)
        usage = debug["usage"]
        self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (3000, 100))
        self.assertAlmostEqual(usage["cost_usd"], (2600 * .10 + 400 * .01 + 100 * .50) / 1e6)
        self.assertFalse(usage["estimated"])
        self.assertEqual([e["usage"] for e in events if e["event"] == "usage"][-1], usage)

    def test_nonstreamed_tools_and_forced_finalization_count_together(self):
        tool = NS(id="call", function=NS(name="search_deck", arguments='{"query":"heart"}'))
        def response(text, tools, cost):
            return NS(choices=[NS(message=NS(tool_calls=tools, content=text))],
                      usage=NS(prompt_tokens=50, completion_tokens=10, cost=cost))
        create = Mock(side_effect=[response("", [tool], 0.0), response("Finished.", [], .001)])
        with patch.object(llm, "get_client", return_value=client_for(create)), \
             patch.object(llm.search, "fast_search", return_value=[]):
            _, _, debug = llm.tutor_chat([{"role":"user", "content":"Question"}], max_iterations=1)
        self.assertTrue(debug["forced_finalize"])
        self.assertEqual(debug["usage"], dict(input_tokens=100, output_tokens=20, cost_usd=.001,
                                               estimated=False, unpriced=False))

    def test_missing_counts_estimate_text_and_include_tool_schemas(self):
        events = []
        stream = Stream([chunk(text="Four", reasoning="More", finish="stop")])
        with patch.object(llm, "get_client", return_value=after_search(Mock(return_value=stream))):
            _, _, debug = llm.tutor_chat([{"role":"user", "content":"Test"}], on_event=events.append)
        usage = debug["usage"]
        self.assertTrue(usage["estimated"])
        self.assertGreater(usage["input_tokens"], len(llm.TUTOR_AGENT_SYSTEM) // 4)
        self.assertEqual(usage["output_tokens"], 2)
        self.assertGreater(usage["cost_usd"], 0)
        self.assertNotIn("Four", str(usage))

    def test_tokens_emit_before_completion_for_both_models(self):
        for model in ("openai/gpt-6-luna", "deepseek/deepseek-v4.1-flash-1214"):
            events = []
            def tokens():
                yield chunk(reasoning="Look ")
                self.assertEqual(events[-1]["text"], "Look ")
                yield chunk(reasoning="at the card.")
                yield chunk(text="Hello ")
                self.assertEqual(events[-1]["event"], "answer_delta")
                yield chunk(text="world.", finish="stop")
            stream = Stream(tokens())
            create = Mock(return_value=stream)
            with patch.object(llm, "get_client", return_value=after_search(create)):
                answer, _, debug = llm.tutor_chat(
                    [{"role": "user", "content": "Explain this card"}], model=model, on_event=events.append,
                )
            self.assertEqual(answer, "Hello world.")
            self.assertEqual(debug["thinking"][-1]["text"], "Look at the card.")
            self.assertTrue(stream.closed)
            self.assertTrue(create.call_args.kwargs["stream"])
            self.assertEqual([e["text"] for e in events if e["event"] == "answer_delta"], ["Hello ", "world."])

    def test_fragmented_tool_arguments_execute_only_after_complete_call(self):
        first = Stream([
            chunk(text="Let me look."),
            chunk(tools=[NS(index=0, id="call-1", function=NS(name="search_deck", arguments='{"query":'))]),
            chunk(tools=[NS(index=0, id=None, function=NS(name=None, arguments='"sucralfate"}'))], finish="tool_calls"),
        ])
        second = Stream([chunk(text="Explanation [1].", finish="stop")])
        create = Mock(side_effect=[first, second])
        events = []
        with patch.object(llm, "get_client", return_value=client_for(create)), patch.object(
            llm.search, "fast_search", return_value=[{"guid": "one", "front": "Sucralfate"}],
        ) as search:
            answer, sources, debug = llm.tutor_chat(
                [{"role": "user", "content": "Explain sucralfate"}], on_event=events.append,
            )
        self.assertEqual(answer, "Explanation [1].")
        self.assertEqual(search.call_count, 1)
        self.assertEqual(search.call_args.args[0], "sucralfate")
        self.assertEqual([s["guid"] for s in sources], ["one"])
        self.assertTrue(any(e["event"] == "answer_reset" for e in events))
        self.assertTrue(any(e["event"] == "tool" for e in events))
        history = create.call_args.kwargs["messages"]
        self.assertEqual(next(m for m in history if m["role"] == "tool")["tool_call_id"], "call-1")

    def test_interrupted_stream_retries_instead_of_accepting_partial_answer(self):
        first = Stream([chunk(text="Incomplete")])
        second = Stream([chunk(text="Complete answer.", finish="stop")])
        create = Mock(side_effect=[first, second])
        events = []
        with patch.object(llm, "get_client", return_value=after_search(create)), self.assertLogs("ankiagent.llm", level="WARNING"):
            answer, _, debug = llm.tutor_chat(
                [{"role": "user", "content": "Explain this"}], on_event=events.append,
            )
        self.assertEqual(answer, "Complete answer.")
        self.assertEqual(debug["response_retries"], 1)
        self.assertEqual([e["attempt"] for e in events if e["event"] == "attempt"], [1, 2])
        self.assertTrue(any(e["event"] == "retry" for e in events))
        self.assertTrue(first.closed)

    def test_named_tool_rejection_clears_partial_stream_before_recovery(self):
        for model in ("openai/gpt-6-luna", "deepseek/deepseek-v4.1-flash-1214"):
            with self.subTest(model=model):
                def rejected():
                    yield chunk(reasoning="This is a greeting.")
                    yield chunk(text="Discard this partial reply")
                    raise RuntimeError("Tool choice is required, but model did not call a tool")
                first = Stream(rejected())
                second = Stream([chunk(text="How can I help?", finish="stop")])
                create = Mock(side_effect=[first, second])
                events = []
                with patch.object(llm, "get_client", return_value=client_for(create)):
                    answer, sources, debug = llm.tutor_chat(
                        [{"role": "user", "content": "hi"}], model=model, on_event=events.append,
                    )
                visible_answer = ""
                for event in events:
                    if event["event"] == "answer_reset":
                        visible_answer = ""
                    elif event["event"] == "answer_delta":
                        visible_answer += event["text"]
                self.assertEqual(answer, "How can I help?")
                self.assertEqual(visible_answer, answer)
                self.assertFalse(any(e.get("text") == "Discard this partial reply" for e in events))
                self.assertEqual(debug["agent_trace"][0]["tool"], "search_deck")
                self.assertEqual(sources, [])
                self.assertTrue(first.closed and second.closed)
                self.assertEqual(create.call_count, 2)
                self.assertEqual(create.call_args.kwargs["tool_choice"], "auto")
                self.assertTrue(debug["tool_choice_fallback"])
                self.assertEqual(debug["response_retries"], 0)
                self.assertNotIn("error", debug)

    def test_cancelled_stream_closes_provider_without_retry(self):
        cancelled = threading.Event()
        stream = Stream([chunk(text="First"), chunk(text="Second", finish="stop")])
        create = Mock(return_value=stream)
        def emit(event):
            if event["event"] == "answer_delta":
                cancelled.set()
        with patch.object(llm, "get_client", return_value=after_search(create)):
            with self.assertRaises(llm.TutorCancelled):
                llm.tutor_chat([{ "role": "user", "content": "Explain this"}], on_event=emit, cancelled=cancelled)
        self.assertTrue(stream.closed)
        self.assertEqual(create.call_count, 1)

    def test_four_failed_streams_stop_and_preserve_failed_reasoning(self):
        streams = [Stream([chunk(reasoning="Partial reasoning.")]) for _ in range(4)]
        create = Mock(side_effect=streams)
        with patch.object(llm, "get_client", return_value=client_for(create)), self.assertLogs("ankiagent.llm", level="WARNING"):
            answer, sources, debug = llm.tutor_chat(
                [{"role": "user", "content": "Explain this"}], on_event=lambda event: None,
            )
        self.assertEqual(answer, "")
        self.assertEqual(sources, [])
        self.assertEqual(create.call_count, 4)
        self.assertEqual(debug["response_retries"], 3)
        self.assertTrue(all(stream.closed for stream in streams))
        self.assertEqual(len([s for s in debug["thinking"] if s["type"] == "reasoning"]), 4)

    def test_parallel_tool_fragments_keep_distinct_arguments(self):
        stream = Stream([
            NS(choices=[]),
            chunk(tools=[
                NS(index=1, id="b", function=NS(name="read_note", arguments='{"guid":')),
                NS(index=0, id="a", function=NS(name="search_deck", arguments='{"query":')),
            ]),
            chunk(tools=[
                NS(index=0, id=None, function=NS(name=None, arguments='"ulcer"}')),
                NS(index=1, id=None, function=NS(name=None, arguments='"note-one"}')),
            ], finish="tool_calls"),
        ])
        response = llm._chat_completion(client_for(Mock(return_value=stream)), emit=lambda event: None)
        tools = response.choices[0].message.tool_calls
        self.assertEqual([tool.id for tool in tools], ["a", "b"])
        self.assertEqual([json.loads(tool.function.arguments) for tool in tools], [
            {"query": "ulcer"}, {"guid": "note-one"},
        ])

    def test_http_stream_presents_source_cards_from_worker_thread(self):
        with patch.object(llm, "tutor_chat", return_value=("Answer [1].", [{
            "guid": "one", "front_html": "<b>Card</b>", "ref": "1", "cited": True,
        }], {})):
            response = app_module.app.test_client().post("/api/tutor", json={
                "messages": [{"role": "user", "content": "Explain this"}], "stream": True,
            })
            body = response.get_data(as_text=True)
        self.assertIn("event: done", body)
        self.assertIn('"front_html": "<b>Card</b>"', body)

    def test_http_delivers_first_token_before_model_finishes_and_final_sources(self):
        release = threading.Event()
        finished = threading.Event()
        def tokens():
            yield chunk(text="First ")
            if not release.wait(3):
                raise RuntimeError("Test did not release the stream")
            yield chunk(text="answer.", finish="stop")
            finished.set()
        create = Mock(return_value=Stream(tokens()))
        with patch.object(llm, "get_client", return_value=after_search(create)):
            response = app_module.app.test_client().post("/api/tutor", json={
                "messages": [{"role": "user", "content": "Explain this"}], "stream": True,
            }, buffered=False)
            self.assertEqual(response.mimetype, "text/event-stream")
            frames = iter(response.response)
            seen = [next(frames).decode()]
            while not any("event: answer_delta" in f for f in seen):
                seen.append(next(frames).decode())
            self.assertFalse(finished.is_set())
            release.set()
            seen.extend(frame.decode() for frame in frames)
            response.close()
        self.assertIn('"answer": "First answer."', "".join(seen))
        self.assertIn("event: done", "".join(seen))

    def test_http_disconnect_signals_worker_cancellation(self):
        stopped = threading.Event()
        def tutor(messages, *, cancelled, **kwargs):
            cancelled.wait(2)
            if cancelled.is_set():
                stopped.set()
                raise llm.TutorCancelled()
            raise RuntimeError("Client did not cancel")
        with patch.object(llm, "tutor_chat", side_effect=tutor):
            response = app_module.app.test_client().post("/api/tutor", json={
                "messages": [{"role": "user", "content": "Explain this"}], "stream": True,
            }, buffered=False)
            response.close()
            self.assertTrue(stopped.wait(1))

    def test_stream_request_validation_and_terminal_errors(self):
        client = app_module.app.test_client()
        self.assertEqual(client.post("/api/tutor", json={"stream": True, "messages": []}).status_code, 400)
        with patch.object(llm, "tutor_chat", return_value=("", [], {"error": "empty_response"})):
            response = client.post("/api/tutor", json={
                "messages": [{"role": "user", "content": "Explain this"}], "stream": True,
            })
            body = response.get_data(as_text=True)
        self.assertIn("event: error", body)
        self.assertNotIn("event: done", body)


if __name__ == "__main__":
    unittest.main()
