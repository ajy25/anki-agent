"""Startup refreshes use synthetic Anki data, including uncheckpointed reviews."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import ingest, parse


class IndexStartupTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "collection.anki2"
        self.db = root / "cache.db"
        self.enterContext(patch.multiple(ingest, DB_PATH=self.db, DECK_PATH=self.path, DECK_NAME="Study"))
        self.writer = self.enterContext(closing(sqlite3.connect(self.path)))
        self.writer.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE decks(id INTEGER PRIMARY KEY, name TEXT);
            INSERT INTO decks VALUES (1,'Study'),(2,'Study'||char(31)||'Child'),(3,'Other');
            CREATE TABLE fields(ntid INTEGER, ord INTEGER, name TEXT);
            INSERT INTO fields VALUES (1,0,'Text'),(1,1,'Extra');
            CREATE TABLE notes(id INTEGER PRIMARY KEY, guid TEXT, mid INTEGER, flds TEXT, tags TEXT);
            INSERT INTO notes VALUES (10,'a',1,'question'||char(31)||'answer',' tag '),
                (11,'b',1,'outside'||char(31)||'scope','');
            CREATE TABLE cards(id INTEGER PRIMARY KEY, nid INTEGER, did INTEGER, ord INTEGER,
                               queue INTEGER, type INTEGER, reps INTEGER, lapses INTEGER, ivl INTEGER);
            INSERT INTO cards VALUES (20,10,1,0,0,0,0,0,0),(21,10,2,1,2,2,8,1,5),
                                     (22,10,3,2,1,1,1,0,1),(23,11,3,0,0,0,0,0,0);
        """)
        ingest.ensure_built()

    def read(self, sql):
        with closing(sqlite3.connect(self.db)) as cache:
            return cache.execute(sql).fetchall()

    def test_missing_source_cannot_reuse_a_cache_from_another_profile_or_deck(self):
        other = self.path.parent / "other" / "collection.anki2"
        self.assertTrue(ingest.needs_rebuild(self.db, other, "Study"))
        with patch.object(ingest, "source_signature", return_value={}):
            self.assertTrue(ingest.needs_rebuild(self.db, self.path, "Other"))
            self.assertFalse(ingest.needs_rebuild(self.db, self.path, "Study"))

    def test_startup_repairs_broken_signature_without_rebuilding_unchanged_notes(self):
        for sql in ("UPDATE meta SET value='{' WHERE key='source_signature'",
                    "DELETE FROM meta WHERE key='source_signature'"):
            with self.subTest(sql=sql):
                with closing(sqlite3.connect(self.db)) as cache, cache:
                    cache.execute(sql)
                self.assertIsNone(ingest.ensure_built())
                self.assertFalse(ingest.needs_rebuild(self.db, self.path, "Study"))

    def test_review_updates_scoped_states_and_leaves_text_index_and_collection_alone(self):
        before = self.read("SELECT * FROM notes_fts")
        with self.writer:
            self.writer.execute("UPDATE cards SET queue=-1,type=2,reps=10,lapses=2,ivl=30 WHERE id=20")
            self.writer.execute("UPDATE notes SET tags='out of scope' WHERE id=11")
        signature = ingest.source_signature(self.path)
        with patch.object(parse, "_open_anki_collection", side_effect=AssertionError("copied deck")), \
                patch.object(ingest, "build", side_effect=AssertionError("rebuilt full index")):
            self.assertIn("Study::Child", parse.list_anki_decks(self.path, include_subdecks=True))
            self.assertIsNone(ingest.ensure_built())
        self.assertEqual(self.read("SELECT card_id,queue,type,reviews,lapses,interval_days "
                                   "FROM card_states ORDER BY card_id"),
                         [(20, -1, 2, 10, 2, 30), (21, 2, 2, 8, 1, 5)])
        self.assertEqual(before, self.read("SELECT * FROM notes_fts"))
        self.assertEqual(signature, ingest.source_signature(self.path))
        self.assertEqual(signature, json.loads(dict(self.read("SELECT * FROM meta"))["source_signature"]))
        with patch.object(ingest, "read_collection", side_effect=AssertionError("rescanned unchanged deck")):
            self.assertIsNone(ingest.ensure_built())

    def test_desktop_refresh_and_rebuild_work_when_live_is_busy(self):
        with patch("ankiagent.live.readable", side_effect=AssertionError("unexpected snapshot")):
            with self.writer:
                self.writer.execute("UPDATE cards SET reps=4 WHERE id=20")
            self.assertIsNone(ingest.ensure_built())
            self.assertEqual(self.read("SELECT reviews FROM card_states WHERE card_id=20"), [(4,)])
            self.assertEqual(ingest.ensure_built(force=True)["notes"], 1)

    def test_concurrent_write_remains_visible_as_a_later_change(self):
        with self.writer:
            self.writer.execute("UPDATE cards SET reps=1 WHERE id=20")
        read_rows = ingest.anki_rows

        def review_after_read_begins(*args):
            rows = read_rows(*args)
            with self.writer:
                self.writer.execute("UPDATE cards SET reps=2 WHERE id=20")
            return rows

        with patch.object(ingest, "anki_rows", side_effect=review_after_read_begins):
            self.assertIsNone(ingest.ensure_built())
        self.assertEqual(self.read("SELECT reviews FROM card_states WHERE card_id=20"), [(1,)])
        self.assertTrue(ingest.needs_rebuild(self.db, self.path, "Study"))
        self.assertIsNone(ingest.ensure_built())
        self.assertEqual(self.read("SELECT reviews FROM card_states WHERE card_id=20"), [(2,)])

    def test_edits_to_notes_fields_tags_and_card_membership_trigger_a_full_rebuild(self):
        for edit in (
            "UPDATE notes SET flds='edited'||char(31)||'answer' WHERE id=10",
            "UPDATE notes SET tags='changed' WHERE id=10",
            "UPDATE fields SET name='Back' WHERE ord=1",
            "UPDATE cards SET did=2 WHERE id=20",
            "UPDATE cards SET ord=4 WHERE id=20",
            "UPDATE decks SET name='Study'||char(31)||'Renamed' WHERE id=2",
            "DELETE FROM cards WHERE id=21",
            "UPDATE cards SET did=1 WHERE id=23",
        ):
            with self.subTest(edit=edit):
                with self.writer:
                    self.writer.execute(edit)
                self.assertIsNotNone(ingest.ensure_built())
        self.assertEqual(self.read("SELECT guid FROM notes_fts WHERE notes_fts MATCH 'edited'"), [("a",)])
        self.assertEqual(self.read("SELECT tag FROM tags"), [("changed",)])
        self.assertEqual(self.read("SELECT card_id FROM card_states ORDER BY card_id"), [(20,), (23,)])

    def test_scope_change_and_explicit_refresh_always_rebuild(self):
        with patch.object(ingest, "DECK_NAME", None):
            self.assertEqual(ingest.ensure_built()["notes"], 2)
            self.assertEqual(ingest.ensure_built(force=True)["notes"], 2)
        self.assertEqual(ingest.ensure_built()["notes"], 1)

    def test_failed_staging_open_keeps_working_index_and_leaves_no_files(self):
        with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError), \
                self.assertRaises(sqlite3.OperationalError):
            ingest.build(self.path, self.db, "Study")
        self.assertEqual(list(self.db.parent.glob("anki-index-*")), [])
        self.assertEqual(self.read("SELECT count(*) FROM notes_fts"), [(1,)])

    def test_failed_rebuild_does_not_publish_partial_review_changes(self):
        original = self.read("SELECT * FROM meta")
        with self.writer:
            self.writer.execute("UPDATE cards SET reps=5 WHERE id=20")
            self.writer.execute("UPDATE notes SET tags='new' WHERE id=10")
        with patch.object(ingest, "build", side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            ingest.ensure_built()
        self.assertEqual(self.read("SELECT reviews FROM card_states WHERE card_id=20"), [(0,)])
        self.assertEqual(self.read("SELECT * FROM meta"), original)
