"""Moving cards between decks: preview, move, undo log, and route guards.

The native worker is replaced by an in-memory fake so no real Anki is touched.
"""

import importlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import desktop_collection, ingest, organize, search
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")


class FakeAnki:
    def __init__(self):
        self.cards = {  # card id -> (note id, deck)
            11: (1, "Study Deck::B&B"), 12: (1, "Study Deck::B&B"),
            21: (2, "Study Deck::Pathoma"),
            31: (3, "GI"),
        }
        self.decks = {"Study Deck", "Study Deck::B&B", "Study Deck::Pathoma", "GI"}
        self.calls = []
        self.identity = [1, 1, {}]

    def snapshot(self, path, *, nids=None, card_ids=None):
        cards = {cid: {"card_id": cid, "nid": nid, "from": deck, "guid": f"g{nid}",
                       "filtered": False, "suspended": False}
                 for cid, (nid, deck) in self.cards.items()
                 if nid in (nids or []) or cid in (card_ids or [])}
        return desktop_collection.Snapshot(path, self.identity, set(self.decks), cards)

    def apply(self, view, updates):
        for cid, deck in updates.items():
            if deck not in self.decks:
                self.calls.append("createDeck")
                self.decks.add(deck)
            self.cards[cid] = (self.cards[cid][0], deck)
        self.calls.append("changeDeck")

    def install(self, case):
        for method in ("snapshot", "apply"):
            mock = patch.object(desktop_collection, method, side_effect=getattr(self, method))
            mock.start()
            case.addCleanup(mock.stop)

    def deck_of(self, cid):
        return self.cards[cid][1]


class MoveTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAnki()
        self.fake.install(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        scope = patch.object(ingest, "DECK_NAME", "Study Deck")
        scope.start()
        self.addCleanup(scope.stop)

        self.con = sqlite3.connect(":memory:", check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.addCleanup(self.con.close)
        self.con.executescript(ingest.SCHEMA)
        for guid, nid, deck in (("g1", 1, "Study Deck::B&B"), ("g2", 2, "Study Deck::Pathoma")):
            self.con.execute(
                "INSERT INTO notes (guid, front, back, front_html, back_html, extras, tags_raw, deck, nid) "
                "VALUES (?, 'f', 'b', '', '', '[]', '', ?, ?)", (guid, deck, nid))
            self.con.execute("INSERT INTO note_decks VALUES (?, ?)", (guid, deck))
        conn = patch.object(search, "get_conn", return_value=self.con)
        conn.start()
        self.addCleanup(conn.stop)
        self.client = app_module.app.test_client()

    def post(self, url, body=None, **kw):
        if url == "/api/move" and body and "preview_id" not in body:
            preview = self.client.post("/api/move/preview", json=body)
            if preview.status_code == 200:
                body = {**body, "preview_id": preview.get_json()["preview_id"]}
        return self.client.post(url, json=body or {}, **kw)

    # --- validation -------------------------------------------------------

    def test_deck_names_are_normalized_and_validated(self):
        self.assertEqual(organize.clean_deck_name("  Step 1 :: GI "), "Step 1::GI")
        for bad in ("", "   ", "GI::", "::GI", "A::::B", "G\nI", None, 5):
            with self.assertRaises(ValueError):
                organize.clean_deck_name(bad)

    def test_nids_are_validated(self):
        self.assertEqual(organize.clean_nids([3, "2", 2]), [2, 3])
        for bad in ([], None, ["x"], [0, -1]):
            with self.assertRaises(ValueError):
                organize.clean_nids(bad)

    # --- preview ------------------------------------------------------------

    def test_preview_counts_cards_not_notes_and_changes_nothing(self):
        r = self.post("/api/move/preview", {"nids": [1, 2, 3, 404], "target": "GI"})
        self.assertEqual(r.status_code, 200, r.get_json())
        p = r.get_json()
        self.assertEqual(p["notes"], 3)
        self.assertEqual(p["missing_notes"], 1)
        self.assertEqual(p["cards_to_move"], 3)        # two cloze cards + one
        self.assertEqual(p["already_in_target"], 1)    # card 31 is in GI already
        self.assertTrue(p["target_exists"])
        self.assertTrue(p["outside_index_scope"])
        self.assertEqual({d["deck"]: d["cards"] for d in p["from_decks"]},
                         {"Study Deck::B&B": 2, "Study Deck::Pathoma": 1})
        self.assertNotIn("changeDeck", self.fake.calls)

    def test_sibling_outside_source_is_excluded_even_if_note_matches(self):
        self.fake.cards[12] = (1, "Outside")
        self.fake.cards[13] = (1, "Study Deck::Other")
        body = {"source": "Study Deck::B&B", "target": "Study Deck::GI", "nids": [1]}
        preview = self.post("/api/move/preview", body).get_json()
        self.assertEqual((preview["cards_to_move"], preview["outside_source"]), (1, 2))
        response = self.post("/api/move", {**body, "preview_id": preview["preview_id"]})
        self.assertEqual(response.get_json()["moved"], 1)
        self.assertEqual(self.fake.deck_of(12), "Outside")
        self.assertEqual(self.fake.deck_of(13), "Study Deck::Other")

    def test_subdeck_of_indexed_deck_is_a_valid_target_and_stays_searchable(self):
        p = self.post("/api/move/preview", {"nids": [1, 2], "target": "Study Deck :: GI"}).get_json()
        self.assertEqual(p["target"], "Study Deck::GI")
        self.assertFalse(p["target_exists"])
        self.assertFalse(p["outside_index_scope"])
        moved = self.post("/api/move", {"nids": [1, 2], "target": "Study Deck::GI"}).get_json()
        self.assertEqual(moved["moved"], 3)
        self.assertEqual(self.fake.deck_of(21), "Study Deck::GI")
        undo = self.post(f"/api/moves/{moved['id']}/undo").get_json()
        self.assertEqual(undo["restored"], 3)
        self.assertEqual(self.fake.deck_of(11), "Study Deck::B&B")

    # --- move + undo ----------------------------------------------------------

    def test_move_then_undo_restores_original_decks(self):
        r = self.post("/api/move", {"nids": [1, 2], "target": "Step 1::GI", "label": "B&B GI"})
        self.assertEqual(r.status_code, 200, r.get_json())
        moved = r.get_json()
        self.assertEqual(moved["moved"], 3)
        self.assertIn("createDeck", self.fake.calls)
        self.assertEqual({self.fake.deck_of(c) for c in (11, 12, 21)}, {"Step 1::GI"})
        # The search cache follows the move.
        decks = {r["guid"]: r["deck"] for r in self.con.execute("SELECT * FROM note_decks")}
        self.assertEqual(decks, {"g1": "Step 1::GI", "g2": "Step 1::GI"})

        history = self.client.get("/api/moves").get_json()["moves"]
        self.assertEqual(history[0]["status"], "done")
        self.assertEqual(history[0]["cards"], 3)

        undo = self.post(f"/api/moves/{moved['id']}/undo").get_json()
        self.assertEqual(undo["restored"], 3)
        self.assertEqual(self.fake.deck_of(11), "Study Deck::B&B")
        self.assertEqual(self.fake.deck_of(21), "Study Deck::Pathoma")
        decks = {r["guid"]: r["deck"] for r in self.con.execute("SELECT * FROM note_decks")}
        self.assertEqual(decks["g1"], "Study Deck::B&B")
        self.assertEqual(self.client.get("/api/moves").get_json()["moves"][0]["status"], "undone")

        again = self.post(f"/api/moves/{moved['id']}/undo")
        self.assertEqual(again.status_code, 400)

    def test_undo_leaves_cards_that_were_moved_again(self):
        preview = organize.preview_move([1], "GI")
        moved = organize.move_notes([1], "GI", preview_id=preview["preview_id"])
        self.fake.cards[12] = (1, "Somewhere else")     # user moved it by hand
        undo = organize.undo_move(moved["id"])
        self.assertEqual((undo["restored"], undo["skipped"]), (1, 1))
        self.assertEqual(self.fake.deck_of(11), "Study Deck::B&B")
        self.assertEqual(self.fake.deck_of(12), "Somewhere else")

    def test_history_is_written_before_anki_changes(self):
        def fail_on_change(view, updates):
            self.assertEqual(json.loads(organize.history_path().read_text())[0]["status"], "pending")
            raise TimeoutError("lost worker response")
        with patch.object(desktop_collection, "apply", side_effect=fail_on_change):
            r = self.post("/api/move", {"nids": [1], "target": "GI"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(json.loads(organize.history_path().read_text())[0]["status"], "uncertain")

    def test_already_in_target_is_a_no_op(self):
        r = self.post("/api/move", {"nids": [3], "target": "GI"}).get_json()
        self.assertEqual((r["moved"], r["id"]), (0, None))
        self.assertNotIn("changeDeck", self.fake.calls)

    # --- errors and guards --------------------------------------------------

    def test_connection_status_checks_selected_collection_and_runtime(self):
        with patch.object(desktop_collection, "runtime", return_value="python") as check:
            r = self.client.get("/api/anki/status")
        check.assert_called_once_with()
        desktop_collection.snapshot.assert_called_once_with(ingest.DECK_PATH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"connected": True, "backend": "native"})
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get("/api/anki/decks").get_json()["decks"],
                         sorted(self.fake.decks, key=str.casefold))

    def test_missing_runtime_reports_unavailable(self):
        with patch.object(desktop_collection, "native_runtime", side_effect=ValueError("Missing runtime")):
            r = self.client.get("/api/anki/status")
        self.assertEqual(r.status_code, 503)
        self.assertTrue(r.get_json()["anki_unavailable"])
        self.assertIn("Missing runtime", r.get_json()["error"])
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_rejected_change_does_not_create_undo(self):
        with patch.object(desktop_collection, "apply", side_effect=desktop_collection.CollectionError("Quit Anki")):
            r = self.post("/api/move", {"nids": [1], "target": "GI"})
        self.assertEqual(r.status_code, 503)
        self.assertTrue(r.get_json()["anki_unavailable"])
        self.assertIn("Quit Anki", r.get_json()["error"])
        self.assertEqual(organize.list_moves(), [])

    def test_write_routes_refuse_cross_site_and_form_posts(self):
        cross = self.post("/api/move", {"nids": [1], "target": "GI"},
                          headers={"Origin": "https://evil.example"})
        self.assertEqual(cross.status_code, 403)
        form = self.client.post("/api/move", data={"nids": "1", "target": "GI"})
        self.assertEqual(form.status_code, 415)
        same = self.post("/api/move/preview", {"nids": [1], "target": "GI"},
                         headers={"Origin": "http://localhost"})
        self.assertEqual(same.status_code, 200)
        self.assertNotIn("changeDeck", self.fake.calls)


class DesktopChatTests(unittest.TestCase):
    def setUp(self):
        from ankiagent import llm
        self.llm = llm

    def test_rate_limit_waits_and_resends_the_same_request(self):
        class RateLimitError(Exception):
            status_code = 429
        calls = []
        def create(**kw):
            calls.append(kw)
            if len(calls) < 3:
                raise RateLimitError("Rate limit reached... Please try again in 1.1025s.")
            return "ok"
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(self.llm.time, "sleep") as sleep:
            self.assertEqual(self.llm._create(client, model="m"), "ok")
        self.assertEqual(len(calls), 3)
        self.assertAlmostEqual(sleep.call_args_list[0].args[0], 1.6025)
        def other(**kw):
            raise TimeoutError("not a rate limit")
        client.chat.completions.create = other
        with self.assertRaises(TimeoutError):
            self.llm._create(client, model="m")

    def test_desktop_modes_are_search_and_tutor(self):
        client = app_module.app.test_client()
        page = client.get("/").get_data(as_text=True)
        self.assertIn('data-mode="fast"', page)
        self.assertIn('data-mode="tutor"', page)
        self.assertNotIn('data-mode="agent"', page)
        self.assertNotIn("Organize", page)
        self.assertIn("Move to deck", page)
        self.assertEqual(client.post("/api/agent", json={}).status_code, 404)

    def test_chat_can_only_search_and_read(self):
        self.assertFalse(hasattr(self.llm, "agent_chat"))
        session = self.llm.AgentSession("q", tools=self.llm.TUTOR_TOOLS)
        self.assertEqual({t["function"]["name"] for t in session.tool_spec}, {"search_deck", "read_note"})
        for name in ("propose_move", "propose_card_action", "propose_undo"):
            self.assertEqual(session._dispatch(name, {}), {"error": f"unknown_tool:{name}"})

    def test_notes_endpoint_returns_requested_notes_and_missing_ids(self):
        notes = {7: {"guid": "g7", "nid": 7, "front": "Achalasia", "back": "", "front_html": "<img src='a.png'>",
                     "back_html": "", "extras_html": [], "tags": [], "deck": "GI"}}
        with patch.object(app_module.search, "notes_by_nids", return_value=notes):
            body = app_module.app.test_client().post("/api/notes", json={"nids": [7, 8]}).get_json()
        self.assertEqual([n["nid"] for n in body["notes"]], [7])
        self.assertIn("/media?filename=a.png", body["notes"][0]["front_html"])
        self.assertEqual(body["missing"], [8])
        too_many = app_module.app.test_client().post("/api/notes", json={"nids": list(range(101))})
        self.assertEqual(too_many.status_code, 400)


if __name__ == "__main__":
    unittest.main()
