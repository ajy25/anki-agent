"""Persistent Tutor preferences and their use in actual model requests."""
import importlib
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")
from ankiagent import llm, tutor_settings


class TutorSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        env = patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": temporary.name})
        env.start()
        self.addCleanup(env.stop)
        self.client = app_module.app.test_client()

    def test_defaults_round_trip_and_desktop_settings_are_preserved(self):
        desktop = self.root / "settings.json"
        desktop.write_text('{"deck_name": "Study"}')
        original = desktop.read_bytes()
        response = self.client.get("/api/tutor/settings")
        self.assertEqual(response.get_json()["settings"], tutor_settings.default_prompts())
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        custom = {"system_prompt": "Teach with examples.\nUse short paragraphs.", "first_turn_format": ""}
        response = self.client.post("/api/tutor/settings", json=custom)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(tutor_settings.read_prompts(), custom)
        self.assertEqual(self.client.get("/api/tutor/settings").get_json()["settings"], custom)
        self.assertEqual(desktop.read_bytes(), original)
        self.client.post("/api/tutor/settings", json=tutor_settings.default_prompts())
        self.assertEqual(tutor_settings.read_prompts(), tutor_settings.default_prompts())

    def test_invalid_and_cross_site_writes_cannot_replace_saved_instructions(self):
        original = {"system_prompt": "Saved prompt", "first_turn_format": ""}
        tutor_settings.save_prompts(original)
        for value in (None, [], {}, {"system_prompt": "", "first_turn_format": ""},
                      {"system_prompt": "x" * 20001, "first_turn_format": ""},
                      {"system_prompt": "Valid", "first_turn_format": 1}):
            with self.subTest(value=type(value)):
                response = self.client.post("/api/tutor/settings", json=value, content_type="application/json")
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post("/api/tutor/settings", json=original,
                         headers={"Origin": "https://other.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/tutor/settings", data=original).status_code, 415)
        self.assertEqual(tutor_settings.read_prompts(), original)

    def test_corrupt_preferences_fall_back_to_defaults(self):
        (self.root / "tutor-settings.json").write_text("not valid JSON")
        self.assertEqual(tutor_settings.read_prompts(), tutor_settings.default_prompts())

    def test_custom_instructions_reach_tutor(self):
        custom = {"system_prompt": "Teach with diagrams.", "first_turn_format": "Use one paragraph."}
        tutor_settings.save_prompts(custom)
        with patch.object(llm, "_chat_with_retries", return_value=("", [], {})) as chat:
            llm.tutor_chat([{"role": "user", "content": "Explain this card"}])
            self.assertEqual(chat.call_args.kwargs["system_prompt"], custom["system_prompt"])
            self.assertEqual(chat.call_args.kwargs["first_turn_format"], custom["first_turn_format"])
            self.assertIs(chat.call_args.kwargs["tools"], llm.TUTOR_TOOLS)

    def test_card_sections_only_reach_the_first_ambient_reply(self):
        message = SimpleNamespace(content="An explanation.", tool_calls=[])
        create = Mock(return_value=SimpleNamespace(choices=[SimpleNamespace(message=message)]))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        card = [{"role": "user", "content": "Which reflex?"}]
        followup = card + [{"role": "assistant", "content": message.content},
                           {"role": "user", "content": "Why?"}]
        with patch.object(llm, "get_client", return_value=client), patch.object(llm.search, "fast_search", return_value=[]):
            llm.tutor_chat(card, review_note={"guid": "review"})
            llm.tutor_chat(followup, ambient=True)
            llm.tutor_chat(card)
        first, later, regular = [
            call.kwargs["messages"][0]["content"] for call in create.call_args_list
            if isinstance(call.kwargs.get("tool_choice"), dict)
        ]
        self.assertIn(llm.AMBIENT_SYSTEM, first)
        self.assertIn("source [1]", first)
        self.assertIn(llm.AMBIENT_FIRST_TURN_FORMAT, first)
        self.assertNotIn(llm.TUTOR_FIRST_TURN_FORMAT, first)
        self.assertNotIn("**High yield**", first)
        self.assertIn("about 150 words", first)
        self.assertIn("First call search_deck", first)
        self.assertIn("each drug named on [1]", first)
        self.assertIn("even on a side-effect", first)
        self.assertIn("beyond the tested detail", first)
        self.assertIn("every drug on a multi-drug card", first)
        self.assertIn("intended therapeutic effect", first)
        for field in ("Indications", "Mechanism", "Adverse effects", "Contraindications or cautions"):
            self.assertIn(f"**{field}**", first)
        self.assertNotIn("drug profile", later)
        self.assertNotIn("drug profile", regular)
        self.assertIn("one or more easily confused alternatives", first)
        self.assertIn("Verify each alternative", first)
        self.assertNotIn("two bullets", first)
        self.assertIn("mechanism, receptor, symptom", first)
        self.assertLess(first.index("**Pathology**"), first.index("**Tell them apart**"))
        self.assertNotIn("150 words", later)
        self.assertNotIn("150 words", regular)
        for section in ("Tell them apart", "Pharmacology", "Pathology"):
            self.assertIn(f"**{section}**", first)
        self.assertEqual(later, llm.AMBIENT_SYSTEM)
        self.assertIn(llm.TUTOR_FIRST_TURN_FORMAT, regular)
        self.assertNotIn(llm.AMBIENT_FIRST_TURN_FORMAT, regular)

    def test_preceptor_opens_with_a_question_and_keeps_its_role_on_followups(self):
        tutor_settings.save_prompts({"system_prompt": "Custom ambient", "first_turn_format": "Custom"}, ambient=True)
        message = SimpleNamespace(content="Why does this lower cortisol?", tool_calls=[])
        create = Mock(return_value=SimpleNamespace(choices=[SimpleNamespace(message=message)]))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        card = [{"role": "user", "content": "Which drug? Etomidate"}]
        followup = card + [{"role": "assistant", "content": message.content},
                           {"role": "user", "content": "Give me a hint."}]
        with patch.object(llm, "get_client", return_value=client), patch.object(llm.search, "fast_search", return_value=[]):
            answer, _, debug = llm.tutor_chat(card, review_note={"guid": "review"}, preceptor=True)
            llm.tutor_chat(followup, ambient=True, preceptor=True)
        first, later = [call.kwargs["messages"][0]["content"] for call in create.call_args_list
                        if isinstance(call.kwargs.get("tool_choice"), dict)]
        self.assertEqual(answer, message.content)  # The question comes last, with no yield line.
        self.assertEqual(debug["agent_trace"][0]["tool"], "review_card")
        self.assertIn(llm.PRECEPTOR_SYSTEM, first)
        self.assertIn(llm.PRECEPTOR_FIRST_TURN_FORMAT, first)
        self.assertIn("source [1]", first)
        self.assertNotIn("Cite its tested fact in the opening sentence", first)
        self.assertNotIn("Custom", first)
        self.assertEqual(later, llm.PRECEPTOR_SYSTEM)

    def test_preceptor_style_is_limited_to_ambient_requests(self):
        messages = [{"role": "user", "content": "Card"}]
        with patch.object(llm, "tutor_chat", return_value=("Why?", [], {})) as chat, \
                patch.object(app_module.ambient, "review_note", return_value={"guid": "one"}):
            for extra, expected in (({"ambient_card_id": "1"}, True), ({"ambient": True}, True), ({}, None)):
                self.client.post("/api/tutor", json={"messages": messages, "ambient_style": "preceptor", **extra})
                self.assertEqual(chat.call_args.kwargs.get("preceptor"), expected)
            self.client.post("/api/tutor", json={"messages": messages, "ambient": True})
            self.assertNotIn("preceptor", chat.call_args.kwargs)

    def test_drug_profiles_keep_the_review_source_and_deduplicate_search_hits(self):
        card = {"guid": "card", "front": "Which anesthetic?", "back": "Etomidate"}
        use = {"guid": "use", "front": "Etomidate indication", "back": "Use"}
        action = {"guid": "action", "front": "Etomidate mechanism", "back": "Target"}
        call = SimpleNamespace(id="find", function=SimpleNamespace(name="search_deck",
                               arguments='{"query":"etomidate"}'))
        answer = "**Etomidate** [1].\n- **Indications** — Use [2].\n- **Mechanism** — Target [3]."
        create = Mock(side_effect=[
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call]))]),
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer, tool_calls=[]))]),
        ])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, "get_client", return_value=client), \
                patch.object(llm.search, "drug_profile_notes", return_value=[use, action]) as profiles, \
                patch.object(llm.search, "related_notes", return_value=[action, use]), \
                patch.object(llm.search, "fast_search", return_value=[card, action]) as lookup:
            _, sources, debug = llm.tutor_chat([{"role":"user", "content":"Which anesthetic? Etomidate"}],
                                                review_note=card, deck="Study")
        profiles.assert_called_once_with(card, "Study")
        self.assertEqual(lookup.call_args.args[0], "etomidate")
        self.assertEqual(lookup.call_args.kwargs["deck"], "Study")
        question = create.call_args_list[0].kwargs["messages"][1]["content"]
        self.assertEqual(question.count("(guid: use)"), 1)
        self.assertEqual(question.count("(guid: action)"), 1)
        self.assertEqual(debug["cited"], [1, 2, 3])
        self.assertEqual([(s["ref"], s["guid"]) for s in sources],
                         [("1", "card"), ("2", "use"), ("3", "action")])

    def test_grouped_comparison_sources_match_this_card_and_the_actual_alternative(self):
        related = [{"guid":"other", "front":"Unrelated", "back":"Other fact"},
                   {"guid":"contrast", "front":"Alternative", "back":"Distinct feature"}]
        message = SimpleNamespace(content="**Answer** [1].\n\n**Tell them apart**\n\n"
                                  "- **Current** — tested feature [1].\n"
                                  "- **Alternative** — comparison [1,3].", tool_calls=[])
        call = SimpleNamespace(id="contrast", function=SimpleNamespace(name="search_deck",
                               arguments='{"query":"alternative distinct feature"}'))
        create = Mock(side_effect=[
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call]))]),
            SimpleNamespace(choices=[SimpleNamespace(message=message)]),
        ])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, "get_client", return_value=client), patch.object(
                llm.search, "related_notes", return_value=related), patch.object(
                llm.search, "fast_search", return_value=[related[1]]) as lookup:
            answer, sources, debug = llm.tutor_chat([{"role":"user", "content":"Tested feature"}],
                                                    review_note={"guid":"current"})
        prompt, card = create.call_args.kwargs["messages"][:2]
        self.assertEqual(lookup.call_args.args[0], "alternative distinct feature")
        self.assertIn("opening sentence", prompt["content"])
        self.assertIn("each comparison bullet", prompt["content"])
        self.assertIn("[3] Alternative Distinct feature (guid: contrast)", card["content"])
        self.assertIn("comparison [1][3].", answer)
        self.assertEqual(debug["cited"], [1, 3])
        self.assertEqual([(s["ref"], s["guid"]) for s in sources if s["cited"]],
                         [("1","current"), ("3","contrast")])
        self.assertEqual(create.call_count, 2)

    def test_old_yield_headings_are_removed_without_changing_explanations(self):
        for label in ("**High yield**\n\n", "## High Yield\n", "**High-yield:** ", "High yield — "):
            self.assertEqual(llm._YIELD_HEADING.sub("", label + "Answer."), "Answer.")
        self.assertEqual(llm._YIELD_HEADING.sub("", "High yields vary."), "High yields vary.")

    def test_ambient_yield_comes_from_the_exact_tag_and_appears_last(self):
        create = Mock(return_value=SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="**High yield**\n\nAnswer [1].", tool_calls=[]))]))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        prefix = "#AK_Step1_v12::#Low/HighYield::"
        samples = [([prefix + key], label) for key, label in llm.YIELD_TIERS.items()]
        samples += [(["Lecture::02_High_Yield_EKGs", "Other::1-HighYield"], "Untagged"),
                    ([prefix+"1-HighYield", prefix+"5-LowYield"],
                     "Conflicting tags (1 · High yield, 5 · Low yield)")]
        with patch.object(llm, "get_client", return_value=client), patch.object(
                llm.search, "fast_search", return_value=[]) as lookup:
            for tags, label in samples:
                answer, _, debug = llm.tutor_chat([{"role":"user","content":"Explain"}],
                    review_note={"guid":"a", "tags":tags, "front":"Motor neuron"}, deck="Study")
                self.assertEqual(answer, "Answer [1].\n\n**Deck yield** · " + label)
                self.assertIn(label, create.call_args.kwargs["messages"][0]["content"])
                self.assertEqual([step["tool"] for step in debug["agent_trace"]], ["review_card", "search_deck"])
                self.assertTrue(debug["tool_choice_fallback"])
                self.assertEqual(lookup.call_args.args[0], "Motor neuron")
                self.assertEqual(lookup.call_args.kwargs["deck"], "Study")
            self.assertEqual(lookup.call_count, 2 * len(samples))

    def test_ambient_instructions_are_independent_for_cards_and_followups(self):
        regular = {"system_prompt":"My existing tutor", "first_turn_format":"Detailed"}
        custom = {"system_prompt":"Explain briefly", "first_turn_format":"One sentence"}
        tutor_settings.save_prompts(regular)
        route = "/api/tutor/settings?mode=ambient"
        self.assertEqual(self.client.get(route).get_json()["defaults"]["system_prompt"], llm.AMBIENT_SYSTEM)
        self.assertEqual(self.client.post(route, json=custom).get_json()["settings"], custom)
        self.assertEqual(self.client.get(route).get_json()["settings"], custom)
        self.assertEqual(self.client.post(route, json={}).status_code, 400)
        self.assertEqual(self.client.post("/api/tutor/settings?mode=bad", json=custom).status_code, 400)
        self.assertEqual(tutor_settings.read_prompts(), regular)
        messages = [{"role":"user", "content":"Card"}]
        with patch.object(llm, "_chat_with_retries", return_value=("Answer", [], {})) as chat:
            llm.tutor_chat(messages, review_note={"guid":"one"})
            self.assertEqual(chat.call_args.kwargs["system_prompt"], custom["system_prompt"])
            self.assertEqual(chat.call_args.kwargs["first_turn_format"], "One sentence")
            followup = messages + [{"role":"assistant","content":"Explanation"}, {"role":"user","content":"Why?"}]
            self.client.post("/api/tutor", json={"messages":followup, "ambient":True})
            self.assertEqual(chat.call_args.kwargs["system_prompt"], custom["system_prompt"])
            self.client.post("/api/tutor", json={"messages":followup})
            self.assertEqual(chat.call_args.kwargs["system_prompt"], regular["system_prompt"])
        tutor_settings.save_prompts(tutor_settings.default_prompts(), ambient=False)
        self.assertEqual(tutor_settings.read_prompts(ambient=True), custom)
