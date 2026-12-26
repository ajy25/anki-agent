"""Synthetic collection, real SQLite queries and HTTP transport. No API credits."""
from contextlib import closing
import importlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import httpx

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest, llm, search, semantic
with patch.object(ingest, "ensure_built", return_value=None):
    app = importlib.import_module("ankiagent.app").app


class SemanticTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.file = self.root / "anki.db"
        self.source = self.root / "Study" / "collection.anki2"
        for p in (patch.object(ingest, "DB_PATH", self.file),
                  patch.object(search, "DB_PATH", self.file),
                  patch.object(ingest, "DECK_PATH", self.source),
                  patch.object(ingest, "DECK_NAME", "Study"),
                  patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test",
                                          "ANKIAGENT_DATA_DIR": directory.name})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(search.reset_conn)
        self.addCleanup(semantic.detach)
        self.requests = []
        self.bad = False
        with closing(sqlite3.connect(self.file)) as db, db:
            db.executescript(ingest.SCHEMA)
            db.executemany("INSERT INTO meta VALUES (?,?)", [
                ("deck_path", str(self.source)), ("deck_name", "Study")])
            for n, (g, front, deck) in enumerate([
                    ("a", "blue   sky", "Study::A"), ("b", "azure", "Study::A"),
                    ("c", "ocean", "Study::B"), ("d", "orange", "Study::A"), ("e", "", "Study")]):
                back = "Example" if front else ""
                db.execute("INSERT INTO notes VALUES (?,?,?,'','','[]','',?,?,'{}')", (g, front, back, deck, n+1))
                db.execute("INSERT INTO notes_fts VALUES (?,?,?,'','')", (g, front, back))
                db.execute("INSERT INTO note_decks VALUES (?,?)", (g, deck))
                db.execute("INSERT INTO note_tags VALUES (?,?)", (g, "Private::" + g))
                db.execute("INSERT INTO card_states VALUES (?,?,0,?,0,?,0,0,0)", (n+1, g, deck, int(n == 1)))
        real = httpx.Client
        client = patch.object(semantic.httpx, "Client",
                              side_effect=lambda **kw: real(transport=httpx.MockTransport(self.respond), **kw))
        client.start()
        self.addCleanup(client.stop)
        self.client = app.test_client()
        semantic.attach()

    def respond(self, request):
        self.assertEqual(str(request.url), "https://openrouter.ai/api/v1/embeddings")
        self.assertEqual(request.headers["authorization"], "Bearer sk-or-test")
        body = json.loads(request.content)
        self.assertEqual(body["model"], semantic.MODEL)
        self.assertEqual(body["encoding_format"], "float")
        self.requests.append(body["input"])
        if self.bad:
            return httpx.Response(402, json={"error": "sk-or-test should never escape"})
        # Intentionally reversed response order. Orthogonal orange vector.
        rows = [{"index": i, "embedding": ([0, 1] if text.startswith("orange") else [2, 0]) +
                 [0]*(semantic.DIM-2)} for i, text in enumerate(body["input"])]
        return httpx.Response(200, json={"data": rows[::-1], "usage": {"prompt_tokens": 100}})

    def wait(self):
        index = semantic.current()
        end = time.monotonic() + 5
        while index.running and time.monotonic() < end:
            time.sleep(.005)
        self.assertFalse(index.running)
        return index.status()

    def update(self, action="update", auto=True):
        status = self.client.get("/api/semantic").get_json()
        result = self.client.post("/api/semantic", json=dict(
            token=status["token"], action=action, automatic=auto))
        self.assertEqual(result.status_code, 200, result.get_json())
        return self.wait()

    def test_skipping_semantic_search_avoids_reading_all_notes(self):
        with patch.object(semantic, "plain") as normalize:
            semantic.attach()
            self.assertIsNone(semantic.current())
            self.client.get("/api/stats")
            normalize.assert_not_called()

    def test_refresh_finishes_paid_batch_before_reattaching(self):
        from ankiagent import organize
        old = semantic.current(preview=True)
        self.source.parent.mkdir()
        self.source.touch()
        started, release = threading.Event(), threading.Event()
        respond = self.respond

        def hold(request):
            started.set()
            release.wait(5)
            return respond(request)

        with patch.object(self, "respond", hold), patch.object(ingest, "ensure_built", return_value=None):
            old.change("update", False, old.token)
            self.assertTrue(started.wait(2))
            refresh = threading.Thread(target=organize.refresh_index)
            refresh.start()
            try:
                self.assertTrue(old.cancel.wait(2))
            finally:
                release.set()
                refresh.join(5)
            self.assertFalse(refresh.is_alive())
            self.assertIsNot(old, semantic.current())
            state = self.wait()
            self.assertEqual(len(self.requests), 1)
            self.assertEqual(state["remaining"], 0)
            self.assertAlmostEqual(state["cost"], 100 * semantic.PRICE)

    def test_consent_cost_rebuild_and_deletion(self):
        s = self.client.get("/api/semantic").get_json()
        self.assertEqual((s["total"], s["skipped"], s["size"]), (4, 1, 0))
        self.assertFalse(s["enabled"])
        self.assertGreater(s["estimate"], 0)
        payload = dict(token=s["token"], action="update", automatic=True)
        self.assertEqual(self.client.post("/api/semantic", json=payload,
                         headers={"Origin":"https://other.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/semantic", data="update").status_code, 415)
        self.assertEqual(self.client.post("/api/semantic", json={**payload, "token":"old"}).status_code, 400)
        self.assertEqual(self.requests, [])
        built = self.update()
        self.assertEqual(built["remaining"], 0, built)
        self.assertAlmostEqual(built["cost"], 100 * semantic.PRICE)
        self.assertEqual(set(self.requests[0]), {f"{s}\nExample" for s in ("blue sky","azure","ocean","orange")})
        self.assertEqual(self.update()["remaining"], 0)
        self.assertEqual(len(self.requests), 1)
        self.assertAlmostEqual(self.update("rebuild")["cost"], 200 * semantic.PRICE)
        self.assertFalse(self.update("disable")["available"])
        semantic.attach()
        self.assertIsNone(semantic.current())
        self.assertTrue(self.update()["available"])
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.update("delete")["size"], 0)
        semantic.attach()
        self.assertIsNone(semantic.current())
        self.assertEqual(len(self.requests), 2)

    def test_only_changed_plain_text_is_sent_and_deletions_are_local(self):
        self.update()
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE notes SET deck='Study::Z',tags_raw='tag',front='blue sky' WHERE guid='a'")
            db.execute("UPDATE notes SET back='Changed' WHERE guid='b'")
            db.execute("DELETE FROM notes WHERE guid='c'")
            db.execute("UPDATE card_states SET reviews=10")
        semantic.attach()
        self.assertEqual(self.wait()["remaining"], 0)
        self.assertEqual(self.requests[1:], [["azure\nChanged"]])
        self.assertNotIn("c", semantic.current().rows)
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE meta SET value='Study::A' WHERE key='deck_name'")
        with patch.object(ingest, "DECK_NAME", "Study::A"):
            semantic.attach()
            self.assertIsNone(semantic.current())
            self.assertEqual(len(self.requests), 2)

    def test_manual_updates_never_use_a_stale_note(self):
        self.update(auto=False)
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE notes SET back='Edited' WHERE guid='b'")
        semantic.attach()
        self.assertEqual(self.wait()["remaining"], 1)
        self.assertNotIn("b", semantic.current().rows)
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.update("automatic")["automatic"])
        self.assertEqual(self.requests[1:], [["azure\nEdited"]])

    def test_partial_failure_survives_restart_without_resending_completed_notes(self):
        original = self.respond
        def reject_one(request):
            if "azure\nExample" in json.loads(request.content)["input"]:
                time.sleep(.08)
                return httpx.Response(402, json={"error":"secret"})
            return original(request)
        with patch.object(semantic, "BATCH", 1), patch.object(self, "respond", reject_one):
            s = self.update(auto=False)
        self.assertIn("credits", s["error"])
        self.assertNotIn("secret", s["error"])
        self.assertTrue(0 < s["remaining"] < 4)
        semantic.attach()
        self.assertEqual(self.wait()["remaining"], 0)
        self.assertEqual(len([x for b in self.requests for x in b]), 4)

    def test_semantic_matches_respect_filters_pagination_and_local_only_operators(self):
        self.update()
        def page(q, **kw):
            return search.search_page(q, semantic_query=q, count=True, **kw)
        data = page("blue", deck="Study::A", limit=1)
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["results"][0]["guid"], "a")
        self.assertEqual(page("blue", deck="Study::A", limit=1, offset=1)["results"][0]["guid"], "b")
        self.assertEqual(page("blue", exact_tags=["Private::b"])["results"][0]["guid"], "b")
        self.assertEqual(page("blue", state="new", deck="Study::A")["total"], 1)
        self.assertEqual(page("blue", tags=["Private::b"])["total"], 1)
        self.assertEqual(page("blue", any_tags=["Private::c"])["total"], 1)
        self.assertEqual(search.search_page("blue", count=True)["total"], 1)
        for q in ('"blue"', "tag:Private", "tags:Secret", "TAGS:Secret", "guid:a", "front:blue", "back:Example", "extras:other"):
            self.assertNotIn("semantic", page(q))
        self.assertEqual(self.requests[1:], [["blue"]])
        self.bad = True
        self.assertEqual(page("sky")["total"], 1)

    def test_agent_and_ambient_reuse_local_vectors_and_cite_current_note_first(self):
        self.update()
        hits = llm.AgentSession("question", deck="Study::A")._tool_search_deck({"query":"cerulean"})
        self.assertEqual({c["guid"] for c in hits["cards"]}, {"a","b"})
        self.assertEqual(self.requests[1:], [["cerulean"]])
        call = NS(id="find", function=NS(name="search_deck", arguments='{"query":"cerulean"}'))
        create = Mock(side_effect=[
            NS(choices=[NS(message=NS(content="", tool_calls=[call]))]),
            NS(choices=[NS(message=NS(content="Answer [1, 2]. More 【2,1】 [99].", tool_calls=[]))]),
        ])
        with patch.object(llm, "get_client", return_value=NS(chat=NS(completions=NS(create=create)))):
            answer, sources, debug = llm.tutor_chat([{"role":"user", "content":"review"}], deck="Study::A",
                                          review_note=search.get_note("a"))
        self.assertEqual([(s["guid"],s["ref"]) for s in sources], [("a","1"),("b","2")])
        self.assertTrue(answer.startswith("Answer [1][2]. More [2][1] [99]."))
        self.assertEqual(debug["cited"], [1, 2])
        self.assertTrue(all(s["cited"] for s in sources))
        self.assertIn("Review card [1]", create.call_args.kwargs["messages"][1]["content"])
        self.assertIn("[2] azure", create.call_args.kwargs["messages"][1]["content"])
        self.assertEqual(create.call_args_list[0].kwargs["tool_choice"]["function"]["name"], "search_deck")
        self.assertEqual(debug["agent_trace"][1]["args"]["query"], "cerulean")
        self.assertEqual(self.requests[1:], [["cerulean"]])

    def test_pagination_and_filters_reuse_scores_only_for_the_current_index(self):
        self.update()
        with patch.object(semantic, "_scores", wraps=semantic._scores) as multiply:
            index = semantic.current()
            self.assertEqual(len(index.nearest(query="azure")), 3)
            self.assertEqual(index.nearest(query="azure", allowed={"a"}), ["a"])
            self.assertEqual(multiply.call_count, 1)
            semantic.attach()
            semantic.current().nearest(query="azure")
            self.assertEqual(multiply.call_count, 2)

    def test_mcp_uses_desktop_vectors_without_changing_them_or_embedding_edits(self):
        from ankiagent.retrieval import RetrievalService
        from ankiagent.mcp_semantic import VectorSearch
        self.update()
        self.assertEqual(len(self.requests), 1)
        service = RetrievalService(self.root / "mcp" / "anki.db", self.source, deck_scope="Study")
        vectors = VectorSearch(service)
        vectors.desktop = semantic.current().path.parent
        path = semantic.current().path
        original = path.read_bytes()
        with closing(sqlite3.connect(self.file)) as con, con:
            self.assertEqual(vectors.status(con)["origin"], "desktop")
            self.assertEqual(vectors.status(con)["indexed"], 4)
            con.execute("UPDATE notes SET front='changed' WHERE guid='a'")
            con.execute("INSERT INTO meta VALUES ('snapshot_at','updated')")
            self.assertEqual(vectors.status(con)["indexed"], 3)
            self.assertNotIn("a", vectors._index.rows)
            self.assertEqual(vectors._index.nearest(query="azure", limit=1), ["c"])
            self.assertEqual(self.requests[1:], [["azure"]])
            self.assertEqual(path.read_bytes(), original)
            with self.assertRaises(ValueError):
                vectors._index.change("delete", False, vectors._index.token)
            vectors.scope = semantic.scope_id(self.source, "Another")
            self.assertFalse(vectors.status(con)["available"])

    def test_stopping_job_blocks_late_writes(self):
        started, release = threading.Event(), threading.Event()
        original = self.respond
        def hold(request):
            started.set()
            release.wait(3)
            return original(request)
        with patch.object(self, "respond", hold):
            index = semantic.current(preview=True)
            index.change("update", True, index.token)
            self.assertTrue(started.wait(2))
            index.change("disable", True, index.token)
            release.set()
            self.assertFalse(self.wait()["enabled"])
        semantic.attach()
        self.assertIsNone(semantic.current())
        self.assertEqual(semantic.current(preview=True).status()["remaining"], 4)
