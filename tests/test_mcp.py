"""Retrieval and real MCP protocol checks; synthetic notes, no paid API calls."""
import argparse
from contextlib import closing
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


S1 = "#Semester1::Practice::A::123"
S2 = "#Semester2::Practice::A::123"
ALT = "#Semester1::Practice::B::123"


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
            Note("c", "alpha fact", "third", "alpha fact", "third", tags=[ALT], tags_raw=ALT,
                 decks=["Study::Renal"], nid=103),
            Note("d", "alpha fact", "fourth", "alpha fact", "fourth",
                 tags=[S1 + "4", "#Semester1::Practice::Mock::123"],
                 tags_raw=S1 + "4 #Semester1::Practice::Mock::123",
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

    def test_qids_match_whole_segments_and_branches(self):
        result = self.service.lookup_question_ids(["123", "00123", "999"], "#Semester1::Practice::A", limit=1)
        self.assertEqual(len(result["groups"]), 2)
        first = result["groups"][0]
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["next_offset"], 1)
        self.assertEqual(first["notes"][0]["guid"], "a")
        self.assertEqual(result["unresolved"], ["999"])
        for prefix, guid in [("#Semester2::Practice::A", "b"), ("#Semester1::Practice::B", "c")]:
            group = self.service.lookup_question_ids(["123"], prefix)["groups"][0]
            self.assertEqual([n["guid"] for n in group["notes"]], [guid])
        self.assertEqual(self.service.lookup_question_ids(["123"], "#Semester1::Practice::A", deck="Other")["unresolved"], ["123"])

    def test_qid_summary_combines_all_pages_and_deduplicates_notes(self):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("INSERT INTO note_tags VALUES (?,?)", ("a", S1+"4"))
        result = self.service.lookup_question_ids(["123", "1234", "999"], "#Semester1::Practice::A", limit=1, summary_only=True)
        self.assertEqual(result["unique_notes"], 3)
        self.assertEqual(result["anki_query"], "nid:101,104,105")
        self.assertEqual(result["unresolved"], ["999"])
        self.assertEqual([g["total"] for g in result["groups"]], [2, 2, 0])
        self.assertTrue(all("notes" not in g for g in result["groups"]))
        filtered = self.service.lookup_question_ids(["1234"], "#Semester1::Practice::A", deck="Study", summary_only=True)
        self.assertEqual(filtered["anki_query"], "nid:101")
        self.assertIsNone(self.service.lookup_question_ids(["999"], "#Semester1::Practice::A", summary_only=True)["anki_query"])

    def test_guid_search_preserves_anki_punctuation_and_escapes_wildcards(self):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE notes SET guid='a#%_!' WHERE guid='a'")
            con.execute("UPDATE notes SET guid='a#bc!' WHERE guid='b'")
        result = self.service.search_notes(["guid:a#%_!"])
        self.assertEqual([n["note_id"] for n in result["groups"][0]["notes"]], [101])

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
        self.assertEqual(root["tag"], "#Semester1")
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
        with closing(sqlite3.connect(self.db)) as con, con:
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
        tags = self.service.collection_stats(tag_prefixes=[S1, "#Semester1::Practice::A::123"])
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
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE card_states SET interval_days=NULL WHERE card_id=202")
        stats = self.service.collection_stats()
        self.assertEqual(stats["counts"]["review_interval_unknown"], 1)
        self.assertEqual(stats["counts"]["young"], 0)
        self.assertEqual(stats["counts"]["mature"], 0)
        self.assertFalse(stats["maturity_complete"])

    def test_retrieval_does_not_import_desktop_collection(self):
        code = '''
import importlib.abc, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "ankiagent.desktop_collection":
            raise AssertionError("MCP must not import the desktop move backend")
sys.meta_path.insert(0, Block())
from pathlib import Path
from ankiagent.retrieval import RetrievalService
service = RetrievalService(Path(sys.argv[1]), Path(sys.argv[2]))
assert service.search_notes(["alpha"])["groups"][0]["total"] == 4
assert len(service.get_card_states(["a"])["notes"][0]["cards"]) == 2
assert "ankiagent.desktop_collection" not in sys.modules
'''
        completed = subprocess.run([sys.executable, "-c", code, str(self.db), str(self.source)],
                                   env=dict(os.environ, DECK_PATH=str(self.source)),
                                   capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_tag_statistics_are_card_scoped_and_deduplicated(self):
        from ankiagent.study import StudyTools
        study = StudyTools(self.service)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("INSERT INTO note_tags VALUES (?,?)", ("a", S1+"4"))
            con.execute("UPDATE card_states SET lapses=9 WHERE card_id=202")
        block = study.question_block_stats(["123","1234","77"], "#Semester1::Practice::A")
        self.assertEqual(block["total"], {"notes":3,"cards":2,"suspended":1,"mature":1,"new":1})
        self.assertEqual(block["unresolved"],["77"])
        rows = study.study_gaps("#Semester1::Practice", min_cards=1, include_suspended=True)["groups"]
        self.assertEqual(rows[0]["mature_percent"],50)
        self.assertEqual(study.find_leech_cards(deck="Study")["anki_query"],"cid:202")
        self.assertEqual(study.find_leech_cards(deck="Other")["cards"],[])

    def test_tsv_scope_is_refused(self):
        export = self.root / "study.txt"
        export.write_text("sample")
        with self.assertRaisesRegex(ValueError, "TSV"):
            RetrievalService(self.db, export, deck_scope="Study").status()

    def test_invalid_ids_and_limits(self):
        with self.assertRaises(ValueError):
            self.service.lookup_question_ids(["123 OR 1"], "#Semester1::Practice::A")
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


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "Study Profile" / "collection.anki2"
        self.source.parent.mkdir()
        self.source.touch()
        self.args = argparse.Namespace(collection=None, profile=None, deck=None, cache_dir=None)

    def test_auto_profile_and_ambiguous_selection(self):
        from ankiagent.mcp_setup import client_config
        profiles = [{"name": "Study Profile", "path": str(self.source)}]
        with patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": str(self.root)}, clear=True), \
                patch("ankiagent.settings.discover_profiles", return_value=profiles), \
                patch("dotenv.dotenv_values", return_value={}):
            config = client_config(self.args)
            self.assertEqual(config["command"], sys.executable)
            self.assertTrue(Path(config["args"][0]).is_absolute())
            self.assertIn(str(self.source), config["args"])
            profiles.append({"name": "Other", "path": "/other/collection.anki2"})
            with self.assertRaisesRegex(ValueError, "Study Profile.*Other.*--profile"):
                client_config(self.args)
            self.args.profile = "Study Profile"
            self.assertEqual(client_config(self.args), config)
            self.args.deck = "Study"
            offset = config["args"].index("--cache-dir") + 1
            self.assertNotEqual(client_config(self.args)["args"][offset], config["args"][offset])

    def test_explicit_source_does_not_inherit_another_profiles_deck(self):
        from ankiagent.mcp_server import resolve_source
        self.args.collection = str(self.source)
        saved = {"deck_path": "/another/profile", "deck_name": "Other"}
        with patch.dict(os.environ, {}, clear=True), patch("dotenv.dotenv_values", return_value={}), \
                patch("ankiagent.settings.SettingsStore.read", return_value=saved):
            self.assertEqual(resolve_source(self.args)[1], "")
            saved["deck_path"] = str(self.source)
            self.assertEqual(resolve_source(self.args)[1], "Other")
            self.args.deck = ""
            self.assertEqual(resolve_source(self.args)[1], "")

    def test_native_access_defaults_and_transport_guards(self):
        from ankiagent.mcp_setup import client_config
        from ankiagent.mcp_server import edits_requested
        self.args.collection = str(self.source)
        self.args.deck = "Study Deck"
        with closing(sqlite3.connect(self.source)) as con:
            con.execute("CREATE TABLE decks (id, name)")
        with patch("ankiagent.mcp_server.native_runtime", return_value="/Anki Python") as check:
            flags = client_config(self.args)["args"]
            self.assertEqual(flags[-3:], ["--enable-edits", "--anki-python", "/Anki Python"])
            check.assert_called_once()
            check.reset_mock()
            self.args.read_only = True
            self.assertIn("--read-only", client_config(self.args)["args"])
            check.assert_not_called()
        self.args.read_only = False
        self.args.anki_python = str(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "--read-only"):
            client_config(self.args)
        self.args.transport = "streamable-http"
        self.assertFalse(edits_requested(self.args, self.source))
        self.args.enable_edits = True
        with self.assertRaisesRegex(ValueError, "STDIO"):
            edits_requested(self.args, self.source)
        self.args.transport = "stdio"
        with self.assertRaisesRegex(ValueError, "native"):
            edits_requested(self.args, self.root / "notes.tsv")

    def test_claude_preserves_arguments_and_refuses_conflicts_and_failed_checks(self):
        from ankiagent.mcp_setup import register_claude
        config = {"command": "/path with spaces/python", "args": ["server.py", "--deck", ""]}
        with patch("shutil.which", return_value="/bin/claude"), patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 1, "", 'No MCP server named "ankiagent".')
            register_claude(config)
            command = run.call_args.args[0]
            self.assertEqual(command[:4], ["/bin/claude", "mcp", "add-json", "ankiagent"])
            self.assertEqual(json.loads(command[4]), {"type": "stdio", **config})
            self.assertEqual(command[5:], ["--scope", "user"])
            for code in (0, 1):
                run.reset_mock()
                run.return_value = subprocess.CompletedProcess([], code, "", "Check configuration")
                with self.assertRaises(ValueError):
                    register_claude(config)
                self.assertEqual(run.call_count, 1)

    def test_antigravity_merge_is_repeatable_and_preserves_unrelated_settings(self):
        from ankiagent.mcp_setup import register_antigravity
        config = {"command": "/path with spaces/python", "args": ["server.py", "--deck", ""]}
        with patch.object(Path, "home", return_value=self.root):
            register_antigravity(config)
            path = self.root / ".gemini/config/mcp_config.json"
            self.assertEqual(json.loads(path.read_text()), {"mcpServers": {"ankiagent": config}})
        path = self.source.parent / "mcp_config.json"
        document = {"extra": [1, 2], "mcpServers": {"example": {"command": "other"}}}
        path.write_text(json.dumps(document))
        register_antigravity(config, path)
        document["mcpServers"]["ankiagent"] = config
        self.assertEqual(json.loads(path.read_text()), document)
        before = path.read_bytes()
        register_antigravity(config, path)
        with self.assertRaisesRegex(ValueError, "preserved"):
            register_antigravity({"command": "another"}, path)
        self.assertEqual(path.read_bytes(), before)
        for invalid in ('{', '[]', '{"mcpServers": []}', '{"duplicate": 1, "duplicate": 2}'):
            path.write_text(invalid)
            with self.assertRaises(ValueError):
                register_antigravity(config, path)
            self.assertEqual(path.read_text(), invalid)

    def test_lone_installer_stops_before_bootstrapping(self):
        installer = self.root / "install_mcp.py"
        installer.write_bytes((Path(__file__).resolve().parents[1] / installer.name).read_bytes())
        result = subprocess.run([sys.executable, "-I", str(installer)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Incomplete checkout", result.stderr)
        self.assertFalse((self.root / ".venv-mcp").exists())

    def test_codex_registration_preserves_existing_settings(self):
        from ankiagent.mcp_setup import register_codex
        config = {"command": "/path with spaces/python", "args": ["server.py", "--deck", ""]}
        existing = {"name": "ankiagent", "enabled": True, "transport": config}
        with patch("shutil.which", return_value="/bin/codex"), \
                patch("subprocess.check_output", return_value=json.dumps([existing])) as listing, \
                patch("subprocess.run") as run:
            register_codex(config)
            with self.assertRaisesRegex(ValueError, "unchanged"):
                register_codex({**config, "command": "other"})
            run.assert_not_called()
            listing.return_value = "[]"
            register_codex(config)
            run.assert_called_once_with(["/bin/codex", "mcp", "add", "ankiagent", "--",
                                         config["command"], *config["args"]], check=True)


class SnapshotTests(unittest.TestCase):
    def test_card_states_and_notes_share_a_snapshot_and_deck_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "collection.anki2"
            index = Path(tmp) / "index.db"
            with closing(sqlite3.connect(source)) as con, con:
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
            with closing(sqlite3.connect(source)) as con, con:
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
            with closing(sqlite3.connect(source)) as writer, writer:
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
                "lookup_question_ids", "get_notes", "get_card_states", "get_note_image",
                "browse_decks", "review_history", "preview_deck_moves", "inspect_deck_moves",
                "study_gaps", "question_block_stats", "find_leech_cards",
                "select_cards", "inspect_collection", "study_report", "match_objectives", "audit_cards",
                "preview_changes", "inspect_changes", "get_note_images", "build_deck_package"})
            self.assertEqual({k for k,t in tools.items() if not t.annotations.readOnlyHint}, {"build_deck_package"})
            paths = await client.call_tool("browse_tags", {"id_branches": True, "deck": "Study", "limit": 1})
            self.assertFalse(paths.isError)
            self.assertEqual(paths.structuredContent, {
                "tags": [{"tag_prefix": "#Semester1::Practice::A", "ids": 1}],
                "total": 2, "next_offset": 1})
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
            invalid = await client.call_tool("lookup_question_ids", {"question_ids": ["123x"], "tag_prefix": "#Semester1::Practice::A"})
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

    async def test_setup_verifies_real_command_and_refreshes_the_same_session(self):
        from ankiagent.mcp_setup import client_config, verify
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        source = self.root / "Study Notes.txt"
        def save(text):
            with source.open("w", newline="") as stream:
                csv.writer(stream, delimiter="\t").writerow([text, "answer"] + [""] * 15 + ["a", S1])
        save("alpha")
        args = argparse.Namespace(collection=str(source), profile=None, deck="", cache_dir=str(self.root / "a cache"))
        config = client_config(args)
        db = self.root / "a cache" / "anki.db"
        async with stdio_client(StdioServerParameters(**config, cwd=str(self.root))) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                self.assertEqual(len((await client.list_tools()).tools), 24)
                self.assertFalse(db.exists())  # Negotiation does not wait for indexing.
                status = await client.call_tool("collection_status", {})
                self.assertEqual(status.structuredContent["notes"], 1)
                save("changed fact")
                stale = await client.call_tool("collection_status", {})
                self.assertTrue(stale.structuredContent["source_changed"])
                fresh = await client.call_tool("collection_status", {"refresh": True})
                self.assertFalse(fresh.structuredContent["source_changed"])
                found = await client.call_tool("search_notes", {"queries": ["changed"]})
                self.assertEqual(found.structuredContent["groups"][0]["total"], 1)
                summary = await client.call_tool("lookup_question_ids", {
                    "question_ids": ["123"], "tag_prefix": "#Semester1::Practice::A", "summary_only": True})
                self.assertEqual(summary.structuredContent["unique_notes"], 1)
                self.assertIsNone(summary.structuredContent["anki_query"])
        tools, status = await verify(config)
        self.assertEqual((tools, status["notes"]), (24, 1))
        service = RetrievalService(db, source.resolve(), deck_scope="")
        self.assertEqual(service.status()["notes"], 1)
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("UPDATE meta SET value='wrong profile' WHERE key='deck_path'")
        with self.assertRaisesRegex(ValueError, "another collection"):
            service.get_notes(["a"])

    async def test_http_tools_and_local_origin_checks(self):
        import httpx
        with self.assertRaisesRegex(ValueError, "STDIO"):
            create_server(self.service, local=False, edit_python="/unused")
        server = create_server(self.service, local=False)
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
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE notes SET fields_html=? WHERE guid='a'", (json.dumps({"Text":
                '<img src="diagram.png"><img src="escape.png"><img src="../outside.png">'}),))
        with patch.dict(os.environ, {"MEDIA_DIR": ""}):
            async with create_connected_server_and_client_session(create_server(self.service)) as client:
                good = await client.call_tool("get_note_image", {"guid": "a", "filename": "diagram.png"})
                self.assertFalse(good.isError)
                self.assertEqual(good.content[0].type, "image")
                items = [{"guid":"a", "filename":"diagram.png"}] * 2
                batch = await client.call_tool("get_note_images", {"requests":items})
                self.assertFalse(batch.isError)
                self.assertEqual(len(batch.content), 2)
                oversized = await client.call_tool("get_note_images", {"requests":items*6})
                self.assertTrue(oversized.isError)
                for guid, filename in [("b", "diagram.png"), ("a", "escape.png"), ("a", "../outside.png")]:
                    bad = await client.call_tool("get_note_image", {"guid": guid, "filename": filename})
                    self.assertTrue(bad.isError)


if __name__ == "__main__":
    unittest.main()
