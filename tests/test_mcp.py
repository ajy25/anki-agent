"""Retrieval and real MCP protocol checks; synthetic notes, no paid API calls."""
import base64
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2"}):
    from ankiagent import ingest
    from ankiagent.parse import Note, _open_anki_collection
    from ankiagent.retrieval import RetrievalService
    from ankiagent.mcp_server import create_server


S1 = "#AK_Step1_v12::#UWorld::Step::123"
S2 = "#AK_Step2_v12::#UWorld::Step::123"
COMLEX = "#AK_Step1_v12::#UWorld::COMLEX::123"


class Fixture:
    def prepare(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "collection.anki2"
        self.source.write_text("fixture source")
        self.db = self.root / "index.db"
        notes = [
            Note("a", "alpha fact", "first", "alpha fact", "first",
                 extras_html=["<b>zebrafish</b> mechanism"], tags=[S1], tags_raw=S1,
                 decks=["Study::GI"], nid=101,
                 fields_html={"Text": "{{c2::alpha}} fact", "Extra": "<b>zebrafish</b> mechanism"}),
            Note("b", "alpha fact", "second", "alpha fact", "second", tags=[S2], tags_raw=S2,
                 decks=["Other"], nid=102),
            Note("c", "alpha fact", "third", "alpha fact", "third", tags=[COMLEX], tags_raw=COMLEX,
                 decks=["Study::Renal"], nid=103),
            Note("d", "alpha fact", "fourth", "alpha fact", "fourth",
                 tags=[S1 + "4", "#AK_Step1_v12::#UWorld::#UWSA1::123"],
                 tags_raw=S1 + "4 #AK_Step1_v12::#UWorld::#UWSA1::123",
                 decks=["Study_extra"], nid=104),
            Note("e", "beta", "extra", "beta", "extra", tags=[S1], tags_raw=S1,
                 decks=["Study::GI"], nid=105),
        ]
        for note in notes:
            note.cards = []
        notes[0].cards = [
            {"card_id": 201, "ordinal": 0, "deck": "Study::GI", "queue": -1,
             "type": 0, "reviews": 0, "lapses": 0, "interval_days": 0},
            {"card_id": 202, "ordinal": 1, "deck": "Study::GI", "queue": 2,
             "type": 2, "reviews": 8, "lapses": 1, "interval_days": 21},
        ]
        with patch.object(ingest, "iter_deck_notes", return_value=iter(notes)):
            ingest.build(self.source, self.db, None)
        self.service = RetrievalService(self.db, self.source)


class RetrievalTests(Fixture, unittest.TestCase):
    def setUp(self):
        self.prepare()

    def test_extras_are_searchable_and_field_scoped(self):
        result = self.service.search_notes(["zebrafish", "extras:zebrafish"])
        for group in result["groups"]:
            self.assertEqual([n["guid"] for n in group["notes"]], ["a"])
            self.assertIn("zebrafish", group["notes"][0]["excerpt"])
        self.assertEqual(self.service.search_notes(["front:zebrafish"])["groups"][0]["total"], 0)

    def test_pagination_and_scope_filter_before_limit(self):
        group = self.service.search_notes(["alpha"], deck="Study", limit=1)["groups"][0]
        self.assertEqual(group["total"], 2)
        self.assertEqual(group["next_offset"], 1)
        page2 = self.service.search_notes(["alpha"], deck="Study", limit=1, offset=1)["groups"][0]
        self.assertIsNone(page2["next_offset"])
        self.assertNotEqual(group["notes"][0]["guid"], page2["notes"][0]["guid"])

    def test_no_silent_query_broadening(self):
        self.assertEqual(self.service.search_notes(["alpha nonexistent"])["groups"][0]["total"], 0)
        self.assertEqual(self.service.search_notes(["alpha"], exact_tags=[S2])["groups"][0]["total"], 1)
        self.assertEqual(self.service.search_notes(["alpha"], deck="Stu%")["groups"][0]["total"], 0)

    def test_qids_match_whole_segments_bank_and_exam(self):
        result = self.service.lookup_question_ids(["123", "00123", "999"], "step1", limit=1)
        self.assertEqual(len(result["groups"]), 2)
        first = result["groups"][0]
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["next_offset"], 1)
        self.assertEqual(first["notes"][0]["guid"], "a")
        self.assertEqual(result["unresolved"], ["999"])
        for exam, bank, guid in [("step2", "step", "b"), ("step1", "comlex", "c")]:
            group = self.service.lookup_question_ids(["123"], exam, bank)["groups"][0]
            self.assertEqual([n["guid"] for n in group["notes"]], [guid])
        self.assertEqual(self.service.lookup_question_ids(["123"], "step1", deck="Other")["unresolved"], ["123"])

    def test_full_notes_keep_field_names_clozes_and_missing_ids(self):
        result = self.service.get_notes(["a", "missing"], include_html=True)
        self.assertEqual(result["missing_guids"], ["missing"])
        note = result["notes"][0]
        self.assertEqual(note["fields_html"]["Text"], "{{c2::alpha}} fact")
        self.assertEqual(note["fields"]["Text"], "alpha fact")
        self.assertFalse(note["truncated"])

    def test_tag_tree_counts_unique_notes_and_filters_deck(self):
        result = self.service.browse_tags(prefix="", deck="Study")
        root = result["tags"][0]
        self.assertEqual(root["tag"], "#AK_Step1_v12")
        self.assertEqual(root["notes"], 3)
        self.assertEqual(self.service.browse_tags(contains="Stu%")["total"], 0)

    def test_database_connection_forbids_writes(self):
        with self.service.connect() as con:
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("DELETE FROM notes")

    def test_snapshot_cloze_states_work_without_source_or_network(self):
        self.source.unlink()
        with patch("socket.socket", side_effect=AssertionError("No network allowed")):
            result = self.service.get_card_states(["a", "e", "missing"])
        self.assertEqual(result["state_source"], "collection_snapshot")
        self.assertIsNotNone(result["snapshot_at"])
        cards = result["notes"][0]["cards"]
        self.assertEqual([c["card_id"] for c in cards], [201, 202])
        self.assertEqual([c["ordinal"] for c in cards], [0, 1])
        self.assertTrue(cards[0]["suspended"])
        self.assertTrue(cards[0]["new"])
        self.assertFalse(cards[1]["suspended"])
        self.assertEqual(cards[1]["reviews"], 8)
        self.assertEqual(result["notes"][1]["cards"], [])
        self.assertEqual(result["missing_guids"], ["missing"])

    def test_tsv_card_state_is_unavailable_not_empty(self):
        export = self.root / "export.txt"
        with export.open("w", newline="") as stream:
            csv.writer(stream, delimiter="\t").writerow(["alpha", "answer"] + [""] * 15 + ["tsv-guid", S1])
        index = self.root / "tsv.db"
        ingest.build(export, index, None)
        result = RetrievalService(index, export).get_card_states(["tsv-guid"])
        self.assertIsNone(result["notes"][0]["cards"])
        self.assertFalse(result["notes"][0]["state_available"])
        stats = RetrievalService(index, export).collection_stats()
        self.assertFalse(stats["available"])
        self.assertIsNone(stats["counts"])

    def test_stats_maturity_boundaries_filters_and_no_sibling_double_count(self):
        with sqlite3.connect(self.db) as con:
            con.executemany("INSERT INTO card_states VALUES (?,?,?,?,?,?,?,?,?)", [
                (203,"a",2,"Study::GI",2,2,3,0,20),
                (204,"a",3,"Other",-2,2,4,0,21),
                (205,"b",0,"Other",2,3,5,1,30),
                (206,"c",0,"Study::Renal",1,1,1,0,0),
                (207,"c",1,"Study::Renal",-3,2,5,0,None),
                (208,"d",0,"Study_extra",2,2,4,0,30),
            ])
        self.source.unlink()
        with patch("socket.socket", side_effect=AssertionError("No network allowed")):
            stats = self.service.collection_stats()
        counts = stats["counts"]
        self.assertEqual(counts, {"total":8, "new":1, "learning":1, "young":1,
                                 "mature":3, "relearning":1, "review_interval_unknown":1, "other":0})
        self.assertFalse(stats["maturity_complete"])
        self.assertEqual(stats["availability"], {"suspended":1,"buried":2,"available_for_study":5})
        self.assertEqual(stats["notes_with_cards"], 4)
        self.assertEqual(stats["mature_percent_of_total"], 37.5)
        self.assertEqual(sum(v for k,v in counts.items() if k != "total"), counts["total"])
        self.assertEqual(self.service.collection_stats(deck="Study")["counts"]["total"], 5)
        self.assertEqual(self.service.collection_stats(deck="Other")["counts"]["mature"], 1)
        tags = self.service.collection_stats(tag_prefixes=[S1, "#AK_Step1_v12::#UWorld::Step::123"])
        self.assertEqual(tags["counts"]["total"], 4)  # Excludes QID 1234 and counts each cloze once.
        filtered = self.service.collection_stats(include_suspended=False, include_buried=False)
        self.assertEqual(filtered["counts"]["total"], 5)
        self.assertEqual(filtered["counts"]["mature"], 2)

    def test_stats_empty_scope_is_zero_not_unknown(self):
        stats = self.service.collection_stats(deck="Missing")
        self.assertTrue(stats["available"])
        self.assertEqual(stats["counts"]["total"], 0)
        self.assertEqual(stats["counts"]["mature"], 0)
        self.assertIsNone(stats["mature_percent_of_total"])

    def test_stats_missing_review_interval_is_not_classified_as_young(self):
        with sqlite3.connect(self.db) as con:
            con.execute("UPDATE card_states SET interval_days=NULL WHERE card_id=202")
        stats = self.service.collection_stats()
        self.assertEqual(stats["counts"]["review_interval_unknown"], 1)
        self.assertEqual(stats["counts"]["young"], 0)
        self.assertEqual(stats["counts"]["mature"], 0)
        self.assertFalse(stats["maturity_complete"])

    def test_retrieval_does_not_import_ankiconnect(self):
        code = '''
import importlib.abc, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "ankiagent.anki_connect":
            raise AssertionError("MCP must not import AnkiConnect")
sys.meta_path.insert(0, Block())
from pathlib import Path
from ankiagent.retrieval import RetrievalService
service = RetrievalService(Path(sys.argv[1]), Path(sys.argv[2]))
assert service.search_notes(["alpha"])["groups"][0]["total"] == 4
assert len(service.get_card_states(["a"])["notes"][0]["cards"]) == 2
assert "ankiagent.anki_connect" not in sys.modules
'''
        completed = subprocess.run([sys.executable, "-c", code, str(self.db), str(self.source)],
                                   env=dict(os.environ, DECK_PATH=str(self.source)),
                                   capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_invalid_ids_and_limits(self):
        with self.assertRaises(ValueError):
            self.service.lookup_question_ids(["123 OR 1"], "step1")
        with self.assertRaises(ValueError):
            self.service.lookup_question_ids(["123"], "unknown")
        with self.assertRaises(ValueError):
            self.service.search_notes(["alpha"], limit=100000)

    def test_failed_rebuild_preserves_previous_index(self):
        before = self.db.read_bytes()
        with patch.object(ingest, "iter_deck_notes", side_effect=ValueError("bad source")):
            with self.assertRaises(ValueError):
                ingest.build(self.source, self.db, None)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(list(self.root.glob("anki-index-*")))

    def test_status_reports_source_changes_and_offline_cache(self):
        self.assertFalse(self.service.status()["source_changed"])
        self.source.write_text("changed source")
        self.assertTrue(self.service.status()["source_changed"])
        self.source.unlink()
        self.assertFalse(self.service.status()["source_available"])
        self.assertIsNone(self.service.status()["source_changed"])
        self.assertEqual(self.service.search_notes(["alpha"])["groups"][0]["total"], 4)


class SnapshotTests(unittest.TestCase):
    def test_card_states_and_notes_share_a_snapshot_and_deck_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "collection.anki2"
            index = Path(tmp) / "index.db"
            with sqlite3.connect(source) as con:
                con.executescript('''
                    CREATE TABLE decks (id INTEGER, name TEXT);
                    CREATE TABLE fields (ntid INTEGER, ord INTEGER, name TEXT);
                    CREATE TABLE notes (id INTEGER, guid TEXT, flds TEXT, tags TEXT, mid INTEGER);
                    CREATE TABLE cards (id INTEGER, nid INTEGER, did INTEGER, ord INTEGER,
                        queue INTEGER, type INTEGER, reps INTEGER, lapses INTEGER, ivl INTEGER);
                    INSERT INTO decks VALUES (1,'Study'), (2,'Outside');
                    INSERT INTO fields VALUES (1,0,'Text');
                    INSERT INTO notes VALUES (101,'a','{{c1::alpha}} and {{c2::beta}}','',1);
                    INSERT INTO cards VALUES (201,101,1,0,-1,0,0,0,0), (202,101,2,1,2,2,8,1,30);
                ''')
            before = source.read_bytes()
            ingest.build(source, index, "Study")
            service = RetrievalService(index, source)
            result = service.get_card_states(["a"])
            self.assertEqual(result["deck_scope"], "Study")
            self.assertEqual([c["card_id"] for c in result["notes"][0]["cards"]], [201])
            self.assertEqual(result["notes"][0]["cards"][0]["interval_days"], 0)
            with sqlite3.connect(source) as con:
                con.execute("UPDATE cards SET queue=2 WHERE id=201")
                con.execute("UPDATE notes SET flds='changed' WHERE id=101")
            self.assertTrue(service.get_card_states(["a"])["notes"][0]["cards"][0]["suspended"])
            self.assertIn("alpha", service.get_notes(["a"])["notes"][0]["front"])
            self.assertTrue(service.status()["source_changed"])
            ingest.build(source, index, "Study")
            self.assertFalse(service.get_card_states(["a"])["notes"][0]["cards"][0]["suspended"])
            self.assertEqual(service.get_notes(["a"])["notes"][0]["front"], "changed")
            ingest.build(source, index, None)
            self.assertEqual(service.collection_stats()["counts"]["mature"], 1)
            self.assertEqual(service.collection_stats(deck="Study")["counts"]["mature"], 0)
            self.assertNotEqual(source.read_bytes(), before)  # Only our explicit edits changed it.

    def test_sqlite_backup_includes_uncheckpointed_wal_without_source_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "collection.anki2"
            with sqlite3.connect(source) as writer:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("PRAGMA wal_autocheckpoint=0")
                writer.execute("CREATE TABLE example (value TEXT)")
                writer.execute("INSERT INTO example VALUES ('in WAL')")
                writer.commit()
                before = hashlib.sha256(source.read_bytes()).hexdigest()
                con, folder = _open_anki_collection(source)
                try:
                    self.assertEqual(con.execute("SELECT value FROM example").fetchone()[0], "in WAL")
                    self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
                finally:
                    con.close()
                    import shutil
                    shutil.rmtree(folder)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install requirements-mcp.txt for protocol tests")
class ProtocolTests(Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.prepare()

    async def test_real_mcp_discovery_search_validation_and_no_collection_writes(self):
        from mcp.shared.memory import create_connected_server_and_client_session
        server = create_server(self.service)
        async with create_connected_server_and_client_session(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            self.assertEqual(set(tools), {"collection_status", "collection_stats", "search_notes", "browse_tags",
                "lookup_question_ids", "get_notes", "get_card_states", "get_note_image"})
            self.assertTrue(all(t.annotations.readOnlyHint for t in tools.values()))
            cards = await client.call_tool("get_card_states", {"guids": ["a"]})
            self.assertFalse(cards.isError)
            self.assertEqual(cards.structuredContent["state_source"], "collection_snapshot")
            self.assertEqual(len(cards.structuredContent["notes"][0]["cards"]), 2)
            stats = await client.call_tool("collection_stats", {})
            self.assertFalse(stats.isError)
            self.assertEqual(stats.structuredContent["counts"]["mature"], 1)
            removed = await client.call_tool("open_in_anki", {"guids": ["a"]})
            self.assertTrue(removed.isError)
            result = await client.call_tool("search_notes", {"queries": ["zebrafish"]})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent["groups"][0]["notes"][0]["guid"], "a")
            invalid = await client.call_tool("lookup_question_ids", {"question_ids": ["123x"], "exam": "step1"})
            self.assertTrue(invalid.isError)
            unknown = await client.call_tool("deleteNotes", {"notes": [101]})
            self.assertTrue(unknown.isError)

    async def test_real_stdio_startup_keeps_stdout_protocol_clean(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        source = self.root / "export.txt"
        with source.open("w", newline="") as stream:
            csv.writer(stream, delimiter="\t").writerow(["alpha", "answer"] + [""] * 15 + ["a", S1])
        env = dict(os.environ, DECK_PATH=str(source), DECK_NAME="")
        params = StdioServerParameters(command=sys.executable, args=["-m", "ankiagent.mcp_server",
            "--collection", str(source), "--deck", "", "--cache-dir", str(self.root / "stdio-cache")], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                result = await client.call_tool("collection_status", {})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent["notes"], 1)

    async def test_http_tools_and_local_origin_checks(self):
        import httpx
        server = create_server(self.service)
        app = server.streamable_http_app()
        async with server.session_manager.run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                       base_url="http://127.0.0.1:8766") as client:
                headers = {"Accept": "application/json, text/event-stream"}
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "search_notes", "arguments": {"queries": ["zebrafish"]}}}
                good = await client.post("/mcp", headers=headers, json=request)
                self.assertEqual(good.status_code, 200)
                self.assertEqual(good.json()["result"]["structuredContent"]["groups"][0]["total"], 1)
                bad = await client.post("/mcp", headers={**headers, "Origin": "https://untrusted.example"}, json=request)
                self.assertIn(bad.status_code, (400, 403, 421))

    async def test_images_are_note_bound_and_cannot_escape_media_directory(self):
        from mcp.shared.memory import create_connected_server_and_client_session
        media = self.root / "collection.media"
        media.mkdir()
        (media / "diagram.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aC1sAAAAASUVORK5CYII="))
        (self.root / "outside.png").write_bytes((media / "diagram.png").read_bytes())
        (media / "escape.png").symlink_to(self.root / "outside.png")
        with sqlite3.connect(self.db) as con:
            con.execute("UPDATE notes SET fields_html=? WHERE guid='a'", (json.dumps({"Text":
                '<img src="diagram.png"><img src="escape.png"><img src="../outside.png">'}),))
        with patch.dict(os.environ, {"MEDIA_DIR": ""}):
            async with create_connected_server_and_client_session(create_server(self.service)) as client:
                good = await client.call_tool("get_note_image", {"guid": "a", "filename": "diagram.png"})
                self.assertFalse(good.isError)
                self.assertEqual(good.content[0].type, "image")
                for guid, filename in [("b", "diagram.png"), ("a", "escape.png"), ("a", "../outside.png")]:
                    bad = await client.call_tool("get_note_image", {"guid": guid, "filename": filename})
                    self.assertTrue(bad.isError)


if __name__ == "__main__":
    unittest.main()
