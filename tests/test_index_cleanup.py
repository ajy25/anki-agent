"""Temporary indexes belong to a single build, including their SQLite sidecars."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from ankiagent.index_cleanup import clean_stale_indexes, staged_index


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.live = self.file("anki.db")
        self.unused = subprocess.CompletedProcess([], 1, b"", b"")

    def file(self, name, *, old=True):
        path = self.cache / name
        path.write_bytes(b"index")
        if old:
            past = time.time() - 7200
            os.utime(path, (past, past))
        return path

    def test_cleanup_only_includes_unused_old_temp_groups(self):
        stale = [self.file("anki-index-a1_b2_c3.db" + s) for s in ("", "-wal", "-shm")]
        stale.append(self.file("anki-index-12345678.db-journal"))
        keep = [self.file(name) for name in ("anki.db-wal", "anki.db-shm", "anki-index-private.db",
                                             "anki-index-12345678.db.legacy", "collection.anki2",
                                             "anki-index-abcdef12.db", "anki-index-00000000.db")]
        keep.append(self.file("anki-index-abcdef12.db-wal", old=False))
        (self.cache / "anki-index-00000000.db-shm").symlink_to(self.live)
        (self.cache / "semantic").mkdir()
        nested = self.file("semantic/anki-index-12345678.db")
        os.link(self.live, self.cache / "anki-index-99999999.db")
        with patch.object(subprocess, "run", return_value=self.unused) as check:
            self.assertCountEqual(clean_stale_indexes(self.cache, dry_run=True), stale)
            self.assertTrue(all(p.exists() for p in stale))
            self.assertCountEqual(clean_stale_indexes(self.cache), stale)
            self.assertEqual(check.call_count, 4)
            self.assertEqual(clean_stale_indexes(self.cache), [])
            self.assertEqual(check.call_count, 4)
        self.assertTrue(all(not p.exists() for p in stale))
        self.assertTrue(all(p.exists() for p in [*keep, nested, self.live]))
        self.assertTrue((self.cache / "anki-index-00000000.db-shm").is_symlink())
        self.assertTrue((self.cache / "anki-index-99999999.db").exists())

    def test_busy_uncertain_or_changed_group_stays_intact(self):
        db = self.file("anki-index-abcdef12.db")
        wal = self.file(db.name + "-wal")
        for result in (subprocess.CompletedProcess([], 0, b"121\n", b""),
                       subprocess.CompletedProcess([], 1, b"", b"warning"),
                       FileNotFoundError(), subprocess.TimeoutExpired("lsof", 5)):
            with patch.object(subprocess, "run", side_effect=[result]):
                self.assertEqual(clean_stale_indexes(self.cache), [])

        def changed(*args, **kwargs):
            wal.write_bytes(b"changed")
            return self.unused

        with patch.object(subprocess, "run", side_effect=changed):
            self.assertEqual(clean_stale_indexes(self.cache), [])
        self.assertTrue(db.exists() and wal.exists())

    def test_no_traversal_through_cache_symlink(self):
        old = self.file("anki-index-abcdef12.db")
        link = self.root / "alias"
        link.symlink_to(self.cache, target_is_directory=True)
        with patch.object(subprocess, "run") as check:
            self.assertEqual(clean_stale_indexes(link), [])
            check.assert_not_called()
        self.assertTrue(old.exists())

    @unittest.skipUnless(Path("/usr/sbin/lsof").is_file(), "Mac desktop lsof required")
    def test_real_sqlite_connection_protects_paused_build(self):
        path = self.cache / "anki-index-abcdef12.db"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE example (id INTEGER)")
            os.utime(path, (1, 1))
            self.assertEqual(clean_stale_indexes(self.cache), [])
            self.assertTrue(path.exists())
        self.assertEqual(clean_stale_indexes(self.cache), [path])

    def test_interrupt_and_failed_rename_preserve_previous_index(self):
        with self.assertRaises(KeyboardInterrupt):
            with staged_index(self.live) as db:
                for suffix in ("-shm", "-wal", "-journal"):
                    Path(str(db) + suffix).touch()
                raise KeyboardInterrupt
        with patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            with staged_index(self.live) as db:
                db.write_bytes(b"attempt")
        self.assertEqual(list(self.cache.iterdir()), [self.live])
        self.assertEqual(self.live.read_bytes(), b"index")
