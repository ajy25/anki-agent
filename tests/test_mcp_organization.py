"""Offline routing fixtures and an optional end-to-end test using Anki's own backend."""
import asyncio
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

HAS_MCP = bool(importlib.util.find_spec("mcp"))
if HAS_MCP:
    with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2"}):
        from ankiagent.mcp_collection import CollectionViews
        from ankiagent.mcp_organize import Organizer, TagRule
        from ankiagent.mcp_server import native_runtime
        from ankiagent.retrieval import RetrievalService


@unittest.skipUnless(HAS_MCP, "Install requirements-mcp.txt")
class RoutingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "collection.anki2"
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executescript("""
                CREATE TABLE decks (id INTEGER PRIMARY KEY, name TEXT);
                INSERT INTO decks VALUES (1,'Study'),(2,'Study'||char(31)||'Keep'),(3,'Outside'),
                    (4,'Study'||char(31)||'Renal'),(5,'Study'||char(31)||'Mixed');
                CREATE TABLE notes (id INTEGER PRIMARY KEY, guid TEXT, tags TEXT);
                INSERT INTO notes VALUES (1,'one',' #FA::Renal::Kidney High '),(2,'two',' #FA::Renal #FA::Endo '),
                    (3,'three',' #FA::RenalX '),(4,'four',' #FA::Renal Exclude::Foo ');
                CREATE TABLE cards (id INTEGER PRIMARY KEY,nid INTEGER,did INTEGER,odid INTEGER,queue INTEGER);
                INSERT INTO cards VALUES (11,1,1,0,2),(12,1,2,0,2),(13,1,3,0,2),(14,1,1,0,-1),
                    (15,1,5,1,2),(16,1,4,0,2),(21,2,1,0,2),(31,3,1,0,2),(41,4,1,0,2);
                CREATE TABLE revlog (id INTEGER,cid INTEGER,ease INTEGER,type INTEGER,time INTEGER);
            """)
            now = int(time.time()*1000)
            con.executemany("INSERT INTO revlog VALUES (?,?,?,?,?)", [
                (now-i, *row) for i, row in enumerate([(11,1,1,5000),(11,3,1,2000),(12,4,0,5000),
                                                      (11,0,4,0),(13,3,1,2000),(31,2,1,2000)])])
        self.service = RetrievalService(self.root / "cache" / "anki.db", self.path, deck_scope="Study")
        self.org = Organizer(self.service)
        self.renal = TagRule(tag_prefix="#fa::renal", destination="Study::Renal")
        self.endo = TagRule(tag_prefix="#FA::Endo", destination="Study::Endo")

    def preview(self, **kwargs):
        return self.org.preview_deck_moves("Study", [self.renal, self.endo], exclude_decks=["Study::Keep"],
                                           exclude_tag_prefixes=["Exclude"], create_missing_decks=True, **kwargs)

    def test_exact_boundaries_siblings_conflict_and_exclusions(self):
        before = self.path.read_bytes()
        preview = self.preview()
        self.assertEqual(preview["conflicting_cards"], 1)
        self.assertEqual(preview["skipped"], {"excluded": 2, "suspended": 1, "filtered": 1, "already_in_place": 1})
        self.assertEqual(preview["new_decks"], [])
        self.assertEqual(preview["cards_to_move"], 1)
        self.assertEqual(self.org.inspect_deck_moves(preview["preview_id"])["cid_query"], "cid:11")
        self.assertEqual(self.preview(include_suspended=True)["cards_to_move"], 2)
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse(preview["edits_enabled"])
        with self.assertRaises(ValueError):
            self.org.apply_deck_moves(preview["preview_id"], 1, True)

    def test_rules_and_pagination(self):
        high = TagRule(tag_prefix="#FA::Renal", require_prefixes=["High"], destination="Study::New::One")
        result = self.org.preview_deck_moves("Study", [high, high], create_missing_decks=True)
        self.assertEqual(result["new_decks"], ["Study::New", "Study::New::One"])
        self.assertEqual(result["cards_to_move"], 3)
        self.assertEqual(result["notes_to_move"], 1)
        self.assertEqual(self.org.inspect_deck_moves(result["preview_id"], limit=1)["next_offset"], 1)
        with self.assertRaisesRegex(ValueError, "Missing deck"):
            self.org.preview_deck_moves("Study", [high])
        for dest in ("Outside", "Study::::A", "Study:: x", "Study::renal"):
            with self.assertRaises(ValueError):
                self.org.preview_deck_moves("Study", [TagRule(tag_prefix="High", destination=dest)],
                                            create_missing_decks=True)
        with self.assertRaises(ValueError):
            self.org.preview_deck_moves("Outside", [self.renal])

    def test_preview_is_single_use_expiring_and_guarded(self):
        self.org.python = "never-run"
        with patch("subprocess.run") as run:
            token = self.preview()["preview_id"]
            with self.assertRaisesRegex(ValueError, "approved"):
                self.org.apply_deck_moves(token, 1, False)
            with self.assertRaisesRegex(ValueError, "count"):
                self.org.apply_deck_moves(token, 2, True)
            with self.assertRaisesRegex(ValueError, "expired"):
                self.org.apply_deck_moves(token, 1, True)
            token = self.preview()["preview_id"]
            with patch("time.monotonic", return_value=time.monotonic()+601):
                with self.assertRaisesRegex(ValueError, "expired"):
                    self.org.apply_deck_moves(token, 1, True)
            token = self.preview()["preview_id"]
            with closing(sqlite3.connect(self.path)) as con, con:
                con.execute("UPDATE notes SET tags=''")
            with self.assertRaisesRegex(ValueError, "changed"):
                self.org.apply_deck_moves(token, 1, True)
            run.assert_not_called()

    def test_live_scope_and_review_denominator(self):
        views = CollectionViews(self.service)
        decks = views.browse_decks()
        self.assertEqual(decks["parent_cards"], 8)
        self.assertNotIn("Outside", {r["deck"] for r in decks["decks"]})
        stats = views.review_history(2, tag_prefixes=["#FA::Renal", "High"])
        self.assertEqual(stats["answers"], 3)
        self.assertEqual(stats["reviews"], 2)
        self.assertEqual(stats["review_pass_percent"], 50)
        self.assertEqual(stats["recorded_minutes"], 0.2)
        self.assertIsNone(views.review_history(1, deck="Study::Mixed")["review_pass_percent"])


NATIVE_FIXTURE = """
from anki.collection import Collection
import sys
col = Collection(sys.argv[1])
try:
    did = col.decks.add_normal_deck_with_name("Study").id
    for topic in ("Renal", "Neuro", "Extra"):
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = topic
        note["Back"] = "sample"
        note.tags = ["FA::" + topic + "::A"]
        col.add_note(note, did)
    ids = col.find_cards("tag:FA::Extra")
    col.sched.suspend_cards(ids)
finally:
    col.close()
"""


@unittest.skipUnless(HAS_MCP, "Install requirements-mcp.txt")
class NativeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            self.python = native_runtime(os.getenv("ANKI_TEST_PYTHON"))
        except ValueError:
            if os.getenv("ANKI_TEST_PYTHON"):
                raise
            self.skipTest("Install native Anki or set ANKI_TEST_PYTHON for integration tests.")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "collection.anki2"
        await asyncio.to_thread(subprocess.run, [self.python, "-I", "-c", NATIVE_FIXTURE, str(self.source)], check=True)

    def states(self):
        with closing(sqlite3.connect(self.source.as_uri() + "?mode=ro", uri=True)) as con:
            return con.execute("SELECT c.id,n.guid,n.tags,d.name,c.queue,c.type,c.due,c.ivl,c.reps,c.lapses "
                               "FROM cards c JOIN decks d ON c.did=d.id JOIN notes n ON c.nid=n.id ORDER BY c.id").fetchall()

    async def test_desktop_move_undo_and_legacy_suspension(self):
        from ankiagent import ingest, organize, desktop_collection
        env = {"ANKIAGENT_DATA_DIR": str(self.root / "desktop"), "ANKIAGENT_ANKI_PYTHON": self.python}
        before = self.states()
        cards = desktop_collection.snapshot(self.source, card_ids=[r[0] for r in before]).cards
        nids = [c["nid"] for c in cards.values()]
        with (patch.dict(os.environ, env), patch.object(ingest, "DECK_PATH", self.source),
              patch.object(ingest, "DECK_NAME", "Study"), patch.object(organize, "_sync_cache")):
            target = "Study::Systems::Mixed"
            plan = organize.preview_move(nids, target)
            self.assertEqual(plan["cards_to_move"], 3)
            self.assertEqual(self.states(), before)
            moved = await asyncio.to_thread(organize.move_notes, nids, target, preview_id=plan["preview_id"])
            self.assertTrue(all(row[3].replace(chr(31), "::") == target for row in self.states()))
            self.assertEqual(len(list(self.root.rglob("*.colpkg"))), 1)
            restored = await asyncio.to_thread(organize.undo_move, moved["id"])
            self.assertEqual(restored["restored"], 3)
            self.assertEqual(self.states(), before)
            self.assertEqual(len(list(self.root.rglob("*.colpkg"))), 2)
            cid = next(k for k, v in cards.items() if v["suspended"])
            for action, expected in [("suspend", False), ("unsuspend", True)]:
                organize._write_history([dict(id="legacy", collection=str(self.source), action=action,
                                              status="done", cards=[cid])])
                await asyncio.to_thread(organize.undo_move, "legacy")
                self.assertEqual(desktop_collection.snapshot(self.source, card_ids=[cid]).cards[cid]["suspended"],
                                 expected)

    async def test_desktop_undo_rejects_reused_target_path(self):
        from ankiagent import ingest, organize, desktop_collection
        env = {"ANKIAGENT_DATA_DIR": str(self.root / "desktop"), "ANKIAGENT_ANKI_PYTHON": self.python}
        cid = self.states()[0][0]
        nids = [desktop_collection.snapshot(self.source, card_ids=[cid]).cards[cid]["nid"]]
        with (patch.dict(os.environ, env), patch.object(ingest, "DECK_PATH", self.source),
              patch.object(ingest, "DECK_NAME", "Study"), patch.object(organize, "_sync_cache")):
            target = "Study::New"
            plan = organize.preview_move(nids, target)
            moved = await asyncio.to_thread(organize.move_notes, nids, target, preview_id=plan["preview_id"])
            await self.replace_target()
            before = self.states()
            with self.assertRaisesRegex(ValueError, "different deck"):
                organize.undo_move(moved["id"])
            self.assertEqual(before, self.states())
            self.assertEqual(organize.list_moves()[0]["status"], "done")

    async def test_desktop_refuses_locked_collection(self):
        from ankiagent import desktop_collection
        before = self.states()
        cid = before[0][0]
        view = desktop_collection.snapshot(self.source, card_ids=[cid])
        hold_open = ("import sys; from anki.collection import Collection; "
                     "col = Collection(sys.argv[1]); print('ready', flush=True); input(); col.close()")
        with (patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": str(self.root),
                                     "ANKIAGENT_ANKI_PYTHON": self.python}),
              subprocess.Popen([self.python, "-I", "-c", hold_open, str(self.source)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc):
            try:
                self.assertEqual(proc.stdout.readline().strip(), "ready")
                with self.assertRaisesRegex(desktop_collection.CollectionError, "Quit Anki"):
                    await asyncio.to_thread(desktop_collection.snapshot, self.source, card_ids=[cid])
                with self.assertRaisesRegex(desktop_collection.CollectionError, "Quit Anki"):
                    await asyncio.to_thread(desktop_collection.apply, view, {cid: "New"})
            finally:
                proc.communicate(input="\n", timeout=10)
        self.assertEqual(self.states(), before)
        self.assertEqual(list(self.root.rglob("*.colpkg")), [])

    async def test_raw_server_defaults_and_explicit_read_only_setup(self):
        import sys
        env = {**os.environ, "ANKIAGENT_DATA_DIR": str(self.root / "data"), "ANKIAGENT_ANKI_PYTHON": self.python}
        def run(*args):
            result = subprocess.run([sys.executable, *args, "--collection", str(self.source), "--deck", "Study"],
                                    env=env, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout), result.stderr
        before = self.states()
        for flags, expected in [((), True), (("--read-only",), False), (("--transport", "streamable-http"), False)]:
            status, _ = await asyncio.to_thread(run, "run_mcp.py", "--status", *flags)
            self.assertIs(status["collection_writes"], expected)
        config, log = await asyncio.to_thread(run, "-m", "ankiagent.mcp_setup", "--read-only")
        self.assertIn("--read-only", config["mcpServers"]["ankiagent"]["args"])
        self.assertIn("Verified 24 tools", log)
        self.assertEqual(self.states(), before)

    async def test_native_rollback_after_second_destination_fails(self):
        # Inject a failure only in a private copy of the helper used on a throwaway collection.
        import ankiagent.mcp_organize as organize
        worker = self.root / "worker.py"
        worker.write_text(organize.WORKER.read_text().replace(
            "            resets.update(move_cards(col, ids, did, lambda: col.merge_undo_entries(anchor)))",
            "            if name.endswith('Neuro'): raise ValueError('injected failure')\n"
            "            resets.update(move_cards(col, ids, did, lambda: col.merge_undo_entries(anchor)))"))
        service = RetrievalService(self.root / "cache" / "anki.db", self.source, deck_scope="Study")
        organizer = Organizer(service, self.python)
        plan = organizer.preview_deck_moves("Study", [
            TagRule(tag_prefix="FA::Renal", destination="Study::Renal"),
            TagRule(tag_prefix="FA::Neuro", destination="Study::Neuro")], create_missing_decks=True)
        before = self.states()
        with patch.object(organize, "WORKER", worker), self.assertRaisesRegex(ValueError, "rolled_back"):
            await asyncio.to_thread(organizer.apply_deck_moves, plan["preview_id"], 2, True)
        self.assertEqual(before, self.states())
        self.assertEqual(CollectionViews(service).browse_decks()["total"], 0)
        self.assertEqual(organizer.deck_change_history()["changes"][0]["status"], "rolled_back")

    async def test_native_move_preserves_flags_and_checks_deck_identity_on_undo(self):
        import ankiagent.mcp_organize as organize

        organizer = Organizer(RetrievalService(self.root / "cache" / "anki.db", self.source,
                                               deck_scope="Study"), self.python)
        rule = TagRule(tag_prefix="FA::Renal", destination="Study::New")
        def move():
            plan = organizer.preview_deck_moves("Study", [rule], create_missing_decks=True)
            return organizer.apply_deck_moves(plan["preview_id"], 1, True)

        worker = self.root / "worker.py"
        worker.write_text(organize.WORKER.read_text().replace(
            "        col.set_deck(native, did)",
            "        col.set_deck(native, did)\n        col.set_user_flag_for_cards(3, native)"))
        with patch.object(organize, "WORKER", worker), self.assertRaisesRegex(ValueError, "rolled_back.*flags"):
            await asyncio.to_thread(move)
        with closing(sqlite3.connect(self.source.as_uri() + "?mode=ro", uri=True)) as con:
            self.assertEqual(con.execute("select sum(flags) from cards").fetchone(), (0,))

        moved = await asyncio.to_thread(move)
        # The same card is still at the destination path, now in a different deck.
        await self.replace_target()
        with self.assertRaisesRegex(ValueError, "Deck identity changed"):
            organizer.preview_undo_deck_moves(moved["change_id"])

    async def replace_target(self):
        await asyncio.to_thread(subprocess.run, [self.python, "-I", "-c", """
from anki.collection import Collection
import sys
c = Collection(sys.argv[1])
try:
    c.decks.rename(c.decks.id_for_name("Study::New"), "Study::Moved")
    replacement = c.decks.add_normal_deck_with_name("Study::New")
    c.set_deck(c.find_cards("deck:Study::Moved"), replacement.id)
finally:
    c.close()
""", str(self.source)], check=True, timeout=30)

    async def test_fsrs_reset_does_not_mask_a_due_date_change(self):
        import ankiagent.mcp_organize as organize
        subprocess.run([self.python, "-I", "-c", """
import sys
from anki.collection import Collection
col = Collection(sys.argv[1])
try:
    col.set_config("fsrs", True)
    card = col.get_card(col.find_cards("tag:FA::Renal")[0])
    card.start_timer()
    col.sched.answerCard(card, 4)
    deck = col.decks.get(col.decks.add_normal_deck_with_name("Study::Other").id)
    deck["desiredRetention"] = 86
    col.decks.update_dict(deck)
finally:
    col.close()
""", str(self.source)], check=True, timeout=30)
        worker = self.root / "worker.py"
        worker.write_text(organize.WORKER.read_text().replace(
            "        col.set_deck(native, did)",
            """        col.set_deck(native, did)
        card = col.get_card(native[0])
        assert card.memory_state is None and card.id in resets
        card.due += 1
        col.update_card(card)"""))
        organizer = Organizer(RetrievalService(self.root / "cache" / "anki.db", self.source,
                                               deck_scope="Study"), self.python)
        plan = organizer.preview_deck_moves("Study", [
            TagRule(tag_prefix="FA::Renal", destination="Study::Other")])
        before = self.states()
        with patch.object(organize, "WORKER", worker), self.assertRaisesRegex(
                ValueError, "rolled_back.*Unexpected scheduling change"):
            await asyncio.to_thread(organizer.apply_deck_moves, plan["preview_id"], 1, True)
        self.assertEqual(self.states(), before)

    async def test_setup_without_existing_environment_or_saved_profile(self):
        import sys
        env = {**os.environ, "ANKIAGENT_DATA_DIR": str(self.root / "data")}
        env.pop("DECK_PATH", None)
        result = await asyncio.to_thread(subprocess.run, [
            sys.executable, "-m", "ankiagent.mcp_setup", "--anki-python", self.python,
            "--collection", str(self.source), "--deck", "Study"], env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--enable-edits", json.loads(result.stdout)["mcpServers"]["ankiagent"]["args"])
        self.assertIn("Verified 30 tools", result.stderr)

    async def test_real_stdio_preview_apply_restart_undo(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from ankiagent.mcp_setup import client_config
        from argparse import Namespace
        config = client_config(Namespace(collection=str(self.source), profile=None, deck="Study",
                                         cache_dir=str(self.root / "cache"), anki_python=self.python))
        params = StdioServerParameters(**config)
        before = self.states()
        async def call(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            self.assertFalse(result.isError, result.content)
            return result.structuredContent
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                tools = {t.name: t for t in (await client.list_tools()).tools}
                self.assertEqual({k for k,t in tools.items() if not t.annotations.readOnlyHint}, {"apply_deck_moves", "apply_changes", "build_deck_package"})
                self.assertTrue((await call("collection_status"))["collection_writes"])
                plan = await call("preview_deck_moves", source_deck="Study", create_missing_decks=True,
                                  rules=[{"tag_prefix":"FA::"+t,"destination":"Study::Systems::"+t}
                                         for t in ("Renal","Neuro","Extra")])
                self.assertEqual(plan["cards_to_move"], 2)
                self.assertEqual(self.states(), before)
                change = await call("apply_deck_moves", preview_id=plan["preview_id"], approved_card_count=2, confirmed=True)
                self.assertTrue(change["index_current"])
                self.assertEqual(len(list(Path(change["backup_dir"]).glob("*.colpkg"))), 1)
                self.assertEqual((await call("collection_stats", deck="Study::Systems"))["counts"]["total"], 2)
                self.assertEqual(sum(row[3].startswith("Study\x1fSystems") for row in self.states()), 2)
                self.assertEqual([r[:3]+r[4:] for r in before],[r[:3]+r[4:] for r in self.states()])
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                history = await call("deck_change_history")
                self.assertEqual(history["changes"][0]["change_id"], change["change_id"])
                undo = await call("preview_undo_deck_moves", change_id=change["change_id"])
                await call("apply_deck_moves", preview_id=undo["preview_id"], approved_card_count=2, confirmed=True)
                self.assertEqual(self.states(), before)
