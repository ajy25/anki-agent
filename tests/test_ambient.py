"""Ambient review integration with synthetic cards and a mocked model."""
import importlib
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest, ambient, llm, search
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")


class AmbientTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ingest.SCHEMA)
        self.db.execute("INSERT INTO notes VALUES ('note','A and B','Extra','','','[]','','Study',7,?)",
                        (json.dumps({"Text": "{{c1::A}} and {{c2::<b>B</b>::hint}}", "Extra": "Extra"}),))
        for cid, ordinal in [(11, 0), (12, 1)]:
            self.db.execute("INSERT INTO card_states VALUES (?, 'note', ?, 'Study::Unit', 2,2,1,0,1)",
                            (cid, ordinal))
        self.enterContext(patch.object(search, "get_conn", return_value=self.db))
        self.enterContext(patch.object(ingest, "DECK_NAME", "Study"))
        self.enterContext(patch.object(ingest, "DECK_PATH", Path("/unused/collection.anki2")))
        self.event = dict(phase="question", review="visit", collection=str(ingest.DECK_PATH),
                          deck="Study::Unit", cid=12, nid=7, ordinal=1)

    def test_setup_distinguishes_missing_installed_disabled_and_empty_index(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ingest, "DECK_PATH", root / "Study" / "collection.anki2"))
        self.enterContext(patch.object(ambient, "_review_socket", return_value="/unused/review.sock"))
        addon = root / "addons21" / "ankiagent_ambient"
        self.assertEqual(ambient.setup_status(), "missing")
        self.assertFalse(addon.exists())
        addon.mkdir(parents=True)
        (addon / "__init__.py").touch()
        self.assertEqual(ambient.setup_status(), "installed")
        (addon / "meta.json").write_text('{"disabled": true}')
        self.assertEqual(ambient.setup_status(), "disabled")
        shared = addon.parent / "123456789"
        shared.mkdir()
        (shared / "__init__.py").touch()
        (shared / "manifest.json").write_text('{"package": "unrelated"}')
        self.assertEqual(ambient.setup_status(), "disabled")
        with ZipFile(BytesIO(ambient.addon_package(ankiweb=True))) as bundle:
            bundle.extractall(shared)
        self.assertEqual(ambient.setup_status(), "installed")
        (shared / "meta.json").write_text('{"disabled": true}')
        self.assertEqual(ambient.setup_status(), "disabled")
        self.db.execute("DELETE FROM card_states")
        self.assertEqual(ambient.setup_status(), "no_cards")
        with patch.object(ingest, "DECK_PATH", root / "notes.tsv"):
            self.assertEqual(ambient.setup_status(), "unsupported")

    def test_connection_check_only_returns_status_without_touching_tutor(self):
        route = "/api/ambient/status"
        result = self.client.get(route, headers={"Origin": "https://other.example"})
        self.assertEqual(result.status_code, 403)
        for event, expected in [(self.event, "legacy"), ({"phase": "idle"}, "legacy"),
                                (dict(self.event, protocol=2), "legacy"),
                                (dict(self.event, protocol=3), "ambient_only"), (dict(self.event, protocol=4), "connected"), ({"phase":"idle", "protocol":4}, "connected"),
                                ({"phase": "unknown"}, "missing")]:
            with self.subTest(event=event), patch.object(ambient, "_indexed_card") as lookup:
                receiver, sender = socket.socketpair()
                with receiver, sender, patch.object(ambient.socket, "socket") as factory:
                    sender.sendall(json.dumps(event).encode() + b"\n")
                    factory.return_value.__enter__.return_value.makefile.side_effect = receiver.makefile
                    response = self.client.get(route)
                    self.assertEqual(response.get_json(), {"status": expected})
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    lookup.assert_not_called()

    def test_scope_card_identity_and_siblings(self):
        second = ambient.review_event(self.event, "Study")
        self.assertEqual(second, dict(phase="question", review="visit", cardId="12",
                                      text="A and B\n\nCloze answer: B\n\nExtra"))
        first = ambient.review_event(dict(self.event, cid=11, ordinal=0), "")
        self.assertIn("Cloze answer: A", first["text"])
        for change, phase in [({"cid": 99}, "missing"), ({"nid": 8}, "missing"),
                              ({"ordinal": 0}, "missing"), ({"deck": "Study2"}, "outside"),
                              ({"collection": "/other/collection.anki2"}, "profile")]:
            self.assertEqual(ambient.review_event({**self.event, **change}, ""), {"phase": phase})
        self.assertEqual(ambient.review_event(self.event, "Study::Another"), {"phase": "outside"})
        self.db.execute("UPDATE notes SET front='',back='',fields_html='{}'")
        self.assertEqual(ambient.review_event(self.event, ""), {"phase": "empty"})

    def test_stream_translates_reviewer_events_in_order_and_closes(self):
        first, second = socket.socketpair()
        self.addCleanup(first.close)
        with second:
            for event in (self.event, dict(self.event, phase="answer"), {"phase": "idle"}):
                second.sendall((json.dumps(event) + "\n").encode())
        connection = Mock(wraps=first)
        connection.connect = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        with patch.object(ambient.socket, "socket", return_value=connection):
            response = self.client.get("/api/ambient/events?deck=Study")
            self.assertEqual(response.mimetype, "text/event-stream")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        self.assertEqual([e["phase"] for e in events], ["question", "answer", "idle", "disconnected"])
        self.assertEqual(events[0]["review"], events[1]["review"])
        self.assertNotIn("/unused", response.text)
        connection.__exit__.assert_called_once()

    def test_only_indexed_in_scope_question_predictions_are_forwarded(self):
        following = dict(cid=11, nid=7, ordinal=0, deck="Study::Unit", reps=3)
        event = dict(self.event, phase="question", dayCutoff=2000000000, reps=9, next=following)
        result = ambient.review_event(event, "Study")
        self.assertEqual(result["dayCutoff"], 2000000000)
        self.assertEqual(result["next"], {"cardId":"11", "text":"A and B\n\nCloze answer: A\n\nExtra", "reps":3})
        for change in ({"deck":"Study2"}, {"ordinal":1}, {"nid":8}, {"cid":99},
                       {"cid":12, "ordinal":1}, {"cid":None}):
            checked = ambient.review_event(dict(event, next={**following, **change}), "Study")
            self.assertEqual(checked["phase"], "question")
            self.assertNotIn("next", checked)
        self.assertNotIn("next", ambient.review_event(dict(event, phase="answer"), "Study"))
        with patch.object(ambient, "_indexed_card", wraps=ambient._indexed_card) as lookup:
            self.assertNotIn("next", ambient.review_event(event, "Study", lookahead=False))
            self.assertEqual(lookup.call_count, 1)
        grade = ambient.review_event(dict(event, phase="graded", grade=1, reps=10), "Study")
        self.assertEqual(grade, dict(phase="graded", review="visit", cardId="12", grade=1,
                                     reps=10, dayCutoff=2000000000))
        with self.assertRaises(ValueError):
            ambient.review_event(dict(event, phase="graded", grade=0), "Study")

    def test_stream_rejects_cross_origin_and_stops_before_a_profile_change(self):
        route = "/api/ambient/events"
        result = self.client.get(route, headers={"Origin": "https://other.example"})
        self.assertEqual(result.status_code, 403)
        with patch.object(ambient.socket, "socket"), patch.object(ambient, "_events", return_value=[self.event]):
            response = self.client.get(route, environ_overrides={"ankiagent.ready": lambda: False})
            self.assertIn('"phase":"setup"', response.text)
            self.assertNotIn("Cloze answer", response.text)

    def test_first_reply_keeps_exact_source_and_requires_a_separate_search(self):
        event = ambient.review_event(self.event, "")
        body = {"messages": [{"role": "user", "content": event["text"]}], "ambient_card_id": event["cardId"]}
        call = NS(id="find", function=NS(name="search_deck", arguments='{"query":"alternative clue"}'))
        completion = Mock(side_effect=[
            NS(choices=[NS(message=NS(content="", tool_calls=[call]))]),
            NS(choices=[NS(message=NS(content="Explanation [1]", tool_calls=[]))]),
        ])
        model = NS(chat=NS(completions=NS(create=completion)))
        with patch.object(llm, "get_client", return_value=model):
            reply = self.client.post("/api/tutor", json=body)
            for invalid in ["unknown", 42, "11"]:
                self.assertEqual(self.client.post("/api/tutor", json=dict(body, ambient_card_id=invalid)).status_code, 409)
        self.assertEqual(reply.status_code, 200)
        first, second = [call.kwargs for call in completion.call_args_list]
        self.assertEqual(first["tool_choice"]["function"]["name"], "search_deck")
        self.assertEqual(second["tool_choice"], "auto")
        self.assertEqual(first["messages"][1]["content"], "Review card [1]\n" + event["text"])
        self.assertEqual(json.loads(second["messages"][-1]["content"])["query"], "alternative clue")
        trace = reply.get_json()["debug"]["agent_trace"]
        self.assertEqual([step["tool"] for step in trace], ["review_card", "search_deck"])
        source = reply.get_json()["sources"][0]
        self.assertEqual((source["guid"], source["ref"], source["cited"]), ("note", "1", True))

    def test_pharmacology_prefetch_covers_each_named_drug_and_respects_scope(self):
        root = "#AK_Library::05_Pharmacology::02_Drugs_by_Systems::Anesthetics::"
        def tag(drug, facet):
            return f"{root}{drug}::*{facet}"

        def add(guid, drug, facet, deck="Study::Unit"):
            topic = tag(drug, facet)
            self.db.execute("INSERT INTO notes VALUES (?,?, '', '', '', '[]', ?, ?, 0, '{}')",
                            (guid, drug + " " + facet, topic, deck))
            self.db.execute("INSERT INTO note_tags VALUES (?,?)", (guid, topic))
            self.db.execute("INSERT INTO note_decks VALUES (?,?)", (guid, deck))

        add("use1", "Etomidate", "Clinical_Use")
        add("use2", "Propofol", "Clinical_Use")
        add("action", "Etomidate", "Mechanism")
        add("risk", "Propofol", "Adverse_Effects")
        add("caution", "Propofol", "Contraindications")
        add("other", "Ketamine", "Clinical_Use")
        add("outside", "Etomidate", "Clinical_Use", "Elsewhere")
        self.db.execute("INSERT INTO note_tags VALUES ('note', ?)", (tag("Etomidate", "Mechanism"),))
        self.db.execute("INSERT INTO note_decks VALUES ('note', 'Study::Unit')")
        self.db.execute("INSERT INTO note_tags VALUES ('action', ?)", (tag("Propofol", "Mechanism"),))
        note = {"guid": "note", "front": "Which anesthetic has this adverse effect?",
                "back": "Etomidate", "tags": [tag(d, "Mechanism") for d in ("Etomidate", "Propofol", "Ketamine")]}
        with patch.object(search, "_neighbors", side_effect=AssertionError("unexpected embedding")):
            single = search.drug_profile_notes(note, "Study")
            self.assertEqual([n["guid"] for n in single], ["use1", "action"])
            note["front"] += " Compare with propofol."
            small = search.drug_profile_notes(note, "Study", limit=2)
            self.assertEqual([n["guid"] for n in small], ["use1", "use2"])
            both = search.drug_profile_notes(note, "Study")
            self.assertCountEqual([n["guid"] for n in both], ["use1", "use2", "action", "risk", "caution"])
        self.assertEqual(search.drug_profile_notes({**note, "tags": []}), [])

    def test_addon_starts_mid_review_and_marks_repeat_presentations(self):
        response = self.client.get("/api/ambient/addon")
        with ZipFile(BytesIO(response.data)) as bundle:
            self.assertEqual(set(bundle.namelist()), {"__init__.py", "manifest.json", "LICENSE", "live.py", "live_addon.py",
                                                      "native_workspace.py", "native_material.py", "native_moves.py"})
            self.assertEqual(json.loads(bundle.read("manifest.json"))["package"], "ankiagent_ambient")
            self.assertEqual(json.loads(bundle.read("manifest.json"))["human_version"], "1.8.0")
            source = bundle.read("__init__.py")
        hooks = NS(reviewer_did_show_question=[], reviewer_did_show_answer=[], reviewer_did_answer_card=[],
                   reviewer_will_end=[], profile_will_close=[])
        mw = NS(pm=NS(collectionPath=lambda: str(ingest.DECK_PATH)), col=NS(decks=NS(name=lambda _: "Study::Unit")))
        forecast = NS(id=11, note_id=7, deck_id=1, template_idx=0, reps=3)
        queue = Mock(return_value=NS(cards=[NS(card=NS(id=12)), NS(card=forecast)]))
        mw.col.sched = NS(get_queued_cards=queue, day_cutoff=2000000000)
        server = Mock()
        client = Mock()
        client.bytesToWrite.return_value = 0
        server.hasPendingConnections.side_effect = [True, False]
        server.nextPendingConnection.return_value = client
        qt = NS(QLocalServer=Mock(return_value=server))
        with patch.dict(sys.modules, {"aqt": NS(mw=mw, gui_hooks=hooks), "aqt.qt": qt}), \
                patch.object(Path, "mkdir"), patch.object(Path, "is_socket", return_value=False):
            exec(compile(source, "ambient_addon.py", "exec"), {})
        card = NS(id=12, nid=7, ord=1, did=1, reps=4)
        hooks.reviewer_did_show_question[0](card)
        queue.assert_not_called()
        server.newConnection.connect.call_args.args[0]()
        queue.assert_called_once_with(fetch_limit=2)
        queue.reset_mock()
        hooks.reviewer_did_show_question[0](card)
        queue.assert_called_once_with(fetch_limit=2)
        hooks.reviewer_did_show_answer[0](card)
        card.reps += 1
        hooks.reviewer_did_answer_card[0](None, card, 1)
        queue.assert_called_once_with(fetch_limit=2)
        hooks.reviewer_did_show_question[0](NS(**vars(card)))
        queue.return_value.cards[0].card.id = 99
        hooks.reviewer_did_show_question[0](card)
        queue.side_effect = RuntimeError("unsupported scheduler")
        hooks.reviewer_did_show_question[0](card)
        hooks.reviewer_will_end[0]()
        events = [json.loads(call.args[0]) for call in client.write.call_args_list]
        self.assertEqual(events[0], events[1])
        self.assertEqual(events[0]["next"], dict(cid=11, nid=7, ordinal=0, deck="Study::Unit", reps=3))
        current = {k:v for k, v in events[0].items() if k != "next"}
        self.assertEqual(dict(current, phase="answer"), events[2])
        self.assertEqual(dict(current, phase="graded", grade=1, reps=5), events[3])
        self.assertNotEqual(events[0]["review"], events[4]["review"])
        self.assertNotIn("next", events[5])
        self.assertNotIn("next", events[6])
        self.assertEqual(events[7], {"phase": "idle", "protocol": 4})
        self.assertNotIn("text", json.dumps(events))
