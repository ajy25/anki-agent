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
        self.db.execute("DELETE FROM card_states")
        self.assertEqual(ambient.setup_status(), "no_cards")
        with patch.object(ingest, "DECK_PATH", root / "notes.tsv"):
            self.assertEqual(ambient.setup_status(), "unsupported")

    def test_connection_check_only_returns_status_without_touching_tutor(self):
        route = "/api/ambient/status"
        result = self.client.get(route, headers={"Origin": "https://other.example"})
        self.assertEqual(result.status_code, 403)
        for event, expected in [(self.event, "connected"), ({"phase": "idle"}, "connected"),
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

    def test_addon_starts_mid_review_and_marks_repeat_presentations(self):
        response = self.client.get("/api/ambient/addon")
        with ZipFile(BytesIO(response.data)) as bundle:
            self.assertEqual(set(bundle.namelist()), {"__init__.py", "manifest.json"})
            self.assertEqual(json.loads(bundle.read("manifest.json"))["package"], "ankiagent_ambient")
            source = bundle.read("__init__.py")
        hooks = NS(reviewer_did_show_question=[], reviewer_did_show_answer=[],
                   reviewer_will_end=[], profile_will_close=[])
        mw = NS(pm=NS(collectionPath=lambda: str(ingest.DECK_PATH)), col=NS(decks=NS(name=lambda _: "Study::Unit")))
        server = Mock()
        client = Mock()
        client.bytesToWrite.return_value = 0
        server.hasPendingConnections.side_effect = [True, False]
        server.nextPendingConnection.return_value = client
        qt = NS(QLocalServer=Mock(return_value=server))
        with patch.dict(sys.modules, {"aqt": NS(mw=mw, gui_hooks=hooks), "aqt.qt": qt}), \
                patch.object(Path, "mkdir"), patch.object(Path, "is_socket", return_value=False):
            exec(compile(source, "ambient_addon.py", "exec"), {})
        card = NS(id=12, nid=7, ord=1, did=1)
        hooks.reviewer_did_show_question[0](card)
        server.newConnection.connect.call_args.args[0]()
        hooks.reviewer_did_show_question[0](card)
        hooks.reviewer_did_show_answer[0](card)
        hooks.reviewer_did_show_question[0](NS(**vars(card)))
        hooks.reviewer_will_end[0]()
        events = [json.loads(call.args[0]) for call in client.write.call_args_list]
        self.assertEqual(events[0], events[1])
        self.assertEqual(dict(events[0], phase="answer"), events[2])
        self.assertNotEqual(events[0]["review"], events[3]["review"])
        self.assertEqual(events[4], {"phase": "idle"})
        self.assertNotIn("text", events[0])
