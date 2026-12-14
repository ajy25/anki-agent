"""Synthetic local search, pagination and ID lookup for the desktop app."""
import importlib
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest, llm, search
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")


class LocalStudyTests(unittest.TestCase):
    def setUp(self):
        # Streaming routes read this fixture on a worker thread.
        con = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        con.executescript(ingest.SCHEMA)
        con.execute("INSERT INTO meta VALUES ('card_states_available','1')")
        for i in range(201):
            deck = "Other" if i < 200 else "Focus"
            tag = "Practice::A::123" if i == 200 else "Practice::B::123"
            guid = f"n{i:03d}"
            text = "topic topic" if i < 200 else "topic and additional information"
            con.execute("INSERT INTO notes VALUES (?,?,'','','','[]',?,?,?,'{}')",
                        (guid, text, tag, deck, i+1))
            con.execute("INSERT INTO notes_fts VALUES (?,?,'','','')", (guid,text))
            con.execute("INSERT INTO note_decks VALUES (?,?)", (guid,deck))
            con.execute("INSERT INTO note_tags VALUES (?,?)", (guid,tag))
            con.execute("INSERT OR IGNORE INTO tags VALUES (?,1)", (tag,))
        con.execute("INSERT INTO card_states VALUES (1,'n200',0,'Focus',2,2,8,1,21)")
        con.execute("INSERT INTO card_states VALUES (2,'n200',1,'Other',-1,0,0,0,0)")
        self.enterContext(patch.object(search,"get_conn",return_value=con))
        self.client = app_module.app.test_client()

    def test_badges_are_optional_if_index_is_unavailable(self):
        notes = [{"guid": "n200", "front": "already retrieved"}]
        error = sqlite3.OperationalError("unable to open database file")
        error.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN
        with patch.object(search, "get_conn", side_effect=error):
            search.add_badges(notes)
        self.assertEqual(notes, [{"guid": "n200", "front": "already retrieved"}])
        with patch.object(search, "get_conn", side_effect=sqlite3.OperationalError("bad SQL")):
            with self.assertRaises(sqlite3.OperationalError):
                search.add_badges(notes)

    def test_deck_filters_before_limit(self):
        hits = search.fast_search("topic", deck="Focus")
        self.assertEqual([r["guid"] for r in hits], ["n200"])
        self.assertEqual(llm.AgentSession("topic",deck="Focus")._tool_search_deck({"query":"topic"})["count"],1)
        self.assertEqual(search.fast_search("guid:n19",deck="Focus"),[])
        self.assertEqual(len(search.fast_search("topic", any_keywords=["information","missing"])),1)
        self.assertEqual(len(search.fast_search("front:topic information")),1)

    def test_totals_pagination_and_broadening(self):
        result = self.client.get("/api/search?q=topic&offset=180").get_json()
        self.assertEqual((len(result["results"]),result["total"]),(21,201))
        self.assertTrue(self.client.get("/api/search?q=topic+absent").get_json()["broadened"])

    def test_id_search_with_scoped_sibling_states(self):
        self.assertEqual(len(self.client.get("/api/id-branches").get_json()),2)
        body = {"ids":["123","1234"],"tag_prefix":"Practice::A","deck":"Focus","state":"mature"}
        result = self.client.post("/api/question-ids",json=body).get_json()
        self.assertEqual(result["block"]["unresolved"],["1234"])
        self.assertEqual(result["block"]["anki_query"],"nid:201")
        self.assertEqual(result["results"][0]["states"],{"mature":1})
        body["state"] = "suspended"
        self.assertEqual(self.client.post("/api/question-ids",json=body).get_json()["total"],0)
        body["ids"] = ["text"]
        self.assertEqual(self.client.post("/api/question-ids",json=body).status_code,400)

    def test_sidebar_tags_constrain_every_search_even_when_deep_broadens(self):
        con = search.get_conn()
        high = "Yield::1-HighYield"
        other = "Topic::Bladder,Kidney"
        # The best-ranked rows include both a low-only and a similar-looking tag.
        con.executemany("INSERT INTO note_tags VALUES (?,?)", [
            ("n000", "Yield::4-LowYield"), ("n001", high + "_extra"),
            ("n000", other), ("n001", other), ("n002", high),
            ("n200", high), ("n200", other),
        ])
        tags = [high, other]
        result = self.client.get("/api/search", query_string={"q": "topic", "tag": tags}).get_json()
        self.assertEqual([r["nid"] for r in result["results"]], [201])
        ids = {"ids": ["123"], "tag_prefix": "Practice::B", "tags": tags}
        result = self.client.post("/api/question-ids", json=ids).get_json()
        self.assertEqual(result["total"], 0)
        self.assertFalse(result["block"]["anki_query"])

        for route in ("/api/search_assist", "/api/deep_search"):
            for stream in (False, True):
                with self.subTest(route=route, stream=stream):
                    plan = {"keywords": "topic"}
                    if route == "/api/deep_search":
                        plan["tag_filters"] = ["4-LowYield"]
                    with patch.object(llm, "_run_planner", return_value=plan) as planner, patch.object(
                        llm, "_screen_candidates", side_effect=lambda q, refs, pool, **kw: (pool, {})
                    ) as screen:
                        response = self.client.post(route, json={
                            "q": "topic", "tags": tags, "limit": 1, "stream": stream,
                        })
                        if stream:
                            data = json.loads(response.get_data(as_text=True).split("event: done\ndata: ")[1])
                        else:
                            data = response.get_json()
                    self.assertEqual(planner.call_args.kwargs["exact_tags"], tuple(tags))
                    self.assertEqual(data["ids"], [201])
                    self.assertEqual([r["nid"] for r in data["results"]], [201])
                    if route == "/api/deep_search":
                        self.assertTrue(data["debug"]["relaxed"])
                        self.assertEqual(data["candidate_count"], 1)
                        self.assertEqual([n["nid"] for n in screen.call_args.args[2]], [201])
