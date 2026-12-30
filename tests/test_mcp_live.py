"""Test optional discovery, offline fallback and the packaged live connection."""
import argparse
import asyncio
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
from io import BytesIO, StringIO
import json
import os
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from ankiagent import live
from ankiagent.addon_package import addon_package
from ankiagent.anki_runtime import native_runtime

HAS_MCP = importlib.util.find_spec("mcp") is not None
if HAS_MCP:
    with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
        from ankiagent.mcp_live import Reviewer
        from ankiagent.mcp_server import create_server
        from ankiagent.mcp_workspace import Changes, Criteria, DeckEdit, Material, Workspace
        from ankiagent.mcp_organize import Organizer, TagRule
        from ankiagent.retrieval import RetrievalService


@unittest.skipUnless(HAS_MCP, "Install MCP dependencies")
class LiveSetup(unittest.TestCase):
    def test_live_opt_in_stages_addon_and_keeps_stdout_valid_json(self):
        from ankiagent import mcp_setup
        with tempfile.TemporaryDirectory(prefix="MCP setup ") as tmp:
            root = Path(tmp)
            source = root / "collection.anki2"
            source.touch()
            for enabled in (False, True):
                out, log = StringIO(), StringIO()
                argv = ["install_mcp.py", "--read-only", "--index", "skip"]
                if enabled:
                    argv.append("--live")
                status = dict(notes=2, deck_scope="Study", collection_writes=False,
                              live_enabled=enabled, card_states_available=True)
                with patch.object(mcp_setup, "ROOT", root), patch.object(sys, "argv", argv), \
                        patch.object(mcp_setup, "resolve_source", return_value=(source, "Study", root)), \
                        patch.object(mcp_setup, "verify", return_value=(28 if enabled else 24, status)), \
                        redirect_stdout(out), redirect_stderr(log):
                    mcp_setup.main()
                flags = json.loads(out.getvalue())["mcpServers"]["ankiagent"]["args"]
                self.assertIn("--read-only", flags)
                self.assertEqual(flags.count("--live"), int(enabled))
                packages = list(root.rglob("*.ankiaddon"))
                self.assertEqual(len(packages), int(enabled))
                self.assertEqual("get_reviewer_state" in log.getvalue(), enabled)
                if enabled:
                    with ZipFile(packages[0]) as bundle:
                        self.assertIsNone(bundle.testzip())
                        self.assertIn("live_addon.py", bundle.namelist())
                    for step in (str(packages[0]), "Install from file", "Get Add-ons", "1115347001", "restart Anki",
                                 "Tools → Anki Agent Live", "reopen ChatGPT", "collection_status"):
                        self.assertIn(step, log.getvalue())


@unittest.skipUnless(HAS_MCP, "Install MCP dependencies")
class Discovery(unittest.IsolatedAsyncioTestCase):
    def test_interrupted_reply_never_falls_back(self):
        with patch.object(live, "credential", return_value="a"*64), patch.object(live.socket, "socket") as factory:
            sock = factory.return_value.__enter__.return_value
            sock.makefile.return_value = BytesIO(b"")
            with self.assertRaisesRegex(ValueError, "UNCERTAIN"):
                live.call("/test.anki2", "", "apply", optional=True)
            sock.sendall.assert_called_once()
            sock.connect.assert_called_once()


    async def test_local_optional_and_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            s = RetrievalService(Path(d)/"index.db", Path(d)/"collection.anki2", deck_scope="")
            s.live = True
            with self.assertRaises(ValueError):
                create_server(s, local=False)
            read = create_server(s, reader="reader")
            names = {t.name for t in await read.list_tools()}
            self.assertTrue(set(live.READS) <= names)
            self.assertFalse(names.intersection(live.CONTROLS))
            self.assertFalse(Reviewer(s).get_reviewer_state()["connected"])
            with self.assertRaises(ValueError):
                Reviewer(s).answer_card("visit", 3, True)
            tools = {t.name:t for t in await create_server(s, edit_python="worker").list_tools()}
            self.assertTrue(all(not tools[k].annotations.readOnlyHint for k in live.CONTROLS))
            with self.assertRaises(ValueError):
                Reviewer(s).flag_card("visit", 4, False)


@unittest.skipUnless(HAS_MCP, "Install MCP dependencies")
class Integration(unittest.TestCase):
    def setUp(self):
        try:
            self.python = native_runtime(os.getenv("ANKI_TEST_PYTHON"))
        except ValueError:
            self.skipTest("Anki runtime required")
        if subprocess.run([self.python, "-I", "-c", "from PyQt6.QtNetwork import QLocalServer"],
                          capture_output=True).returncode:
            self.skipTest("Qt integration requires Anki Desktop Qt runtime")
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root/"collection.anki2"
        if self._testMethodName == "test_live_fsrs_moves":
            (self.root / "fsrs").touch()
        web = self._testMethodName == "test_live_reviewer"
        with ZipFile(BytesIO(addon_package(ankiweb=web))) as bundle:
            bundle.extractall(self.root / ("1115347001" if web else "ankiagent_ambient"))
        self.enterContext(patch.object(live, "directory", return_value=self.root/"ipc"))
        self.enterContext(patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": str(self.root/"prefs")}))
        pairs = []
        with socket.socket(socket.AF_UNIX) as probe:
            try:
                probe.bind(str(self.root/"probe"))
            except PermissionError:
                # Sandboxed test runs cannot bind a listener. Exercise the same wire
                # protocol through inherited socket pairs and real QLocalSockets.
                pairs = [socket.socketpair() for _ in range(52)]
        fds = [b.fileno() for a,b in pairs]
        self.proc = subprocess.Popen([self.python, "-I", str(Path(__file__).with_name("live_host.py")), str(self.root), *map(str, fds)],
                pass_fds=fds, env=dict(os.environ, HOME=str(self.root)), stdout=subprocess.PIPE, text=True)
        if pairs:
            class Connected(socket.socket):
                def __init__(self, *args):
                    super().__init__(fileno=next(clients).detach())
                def connect(self, address):
                    pass
            clients = iter(a for a,b in pairs)
            for a,b in pairs:
                b.close()
                self.addCleanup(a.close)
            from types import SimpleNamespace
            self.enterContext(patch.object(live, "socket", SimpleNamespace(
                socket=Connected, AF_UNIX=socket.AF_UNIX, SOCK_STREAM=socket.SOCK_STREAM)))
            self.enterContext(patch.object(Path, "is_socket", return_value=True))
        self.addCleanup(self.stop)
        self.cards = json.loads(self.proc.stdout.readline())
        self.s = RetrievalService(self.root/"cache"/"anki.db", self.path, deck_scope="Study")
        self.s.live = self.s.edits_enabled = True
        self.r = Reviewer(self.s)
        self.w = Workspace(self.s, self.python)

    def stop(self):
        (self.root/"stop").touch()
        self.assertEqual(self.proc.wait(timeout=10), 0)
        self.proc.stdout.close()

    def test_live_config_with_anki_closed(self):
        from ankiagent.mcp_setup import client_config, verify
        self.stop()
        for readonly, expected in [(True, 28), (False, 40)]:
            args = argparse.Namespace(live=True, read_only=readonly, cache_dir=str(self.root/"test-cache"),
                                      anki_python=self.python)
            config = client_config(args, source=(self.path, "Study", Path(args.cache_dir)))
            count, status = asyncio.run(verify(config))
            self.assertEqual((count, status["notes"]), (expected, 2))
            self.assertTrue(status["live_enabled"])
            self.assertEqual(status["collection_writes"], not readonly)

    def test_editor_blocks_batch_and_consumes_preview(self):
        token = self.w.select_cards(Criteria(card_ids=self.cards[:1]))["selection_id"]
        p = self.w.preview_changes(token, Changes(flag=2))
        self.r.open_in_browser(self.cards[:2])
        self.assertEqual(self.r.get_browser_selection()["card_ids"], self.cards[:2])
        with self.assertRaisesRegex(ValueError, "Close Browser"):
            self.w.apply_changes(p["preview_id"], p["counts"], True)
        self.assertEqual(self.w.change_history()["changes"][0]["status"], "rejected")
        with self.assertRaises(ValueError):
            self.w.apply_changes(p["preview_id"], p["counts"], True)

    def test_no_replay_or_undo_after_another_edit(self):
        r = self.r
        with patch.object(live, "credential", return_value="x"*64), self.assertRaisesRegex(ValueError, "Denied"):
            r.get_reviewer_state()
        r.start_review("Study")
        r.show_answer(r.get_current_card()["visit"])
        r.answer_card(r.get_current_card()["visit"], 3, True)
        item, = r.get_session_history()["reviews"]
        visit = r.get_current_card()["visit"]
        token = self.w.select_cards(Criteria(card_ids=self.cards[:1]))["selection_id"]
        p = self.w.preview_changes(token, Changes(flag=3))
        r.flag_card(visit, 1, True)
        with self.assertRaisesRegex(ValueError, "changed|STALE|expired"):
            self.w.apply_changes(p["preview_id"], p["counts"], True)
        with self.assertRaisesRegex(ValueError, "Undo refused"):
            r.undo_review(item["review_id"], True)
        self.assertFalse(r.get_session_history()["reviews"][0]["undone"])

    def test_live_reviewer(self):
        r = self.r
        self.assertEqual(r.get_reviewer_state()["phase"], "idle")
        self.assertEqual(r.get_browser_selection()["card_ids"], [])
        self.assertEqual(r.open_in_browser(self.cards[1:2])["opened"], 1)
        self.assertEqual(r.get_browser_selection()["card_ids"], self.cards[1:2])
        self.assertEqual(r.open_in_browser(self.cards[:2])["opened"], 2)
        with self.assertRaises(ValueError):
            r.open_in_browser(self.cards)
        with self.assertRaises(ValueError):
            r.start_review("Default")
        r.start_review("Study")
        q = r.get_current_card()
        self.assertNotIn("answer", q)
        self.assertNotIn("Secret", str(q))
        with self.assertRaises(ValueError):
            r.answer_card(q["visit"], 2, True)
        r.flag_card(q["visit"], 2, True)
        r.show_answer(q["visit"])
        answer = r.get_current_card()
        self.assertIn("Secret", answer["answer"])
        with self.assertRaises(ValueError):
            r.answer_card(q["visit"], 2, True)
        r.answer_card(answer["visit"], 3, True)
        with self.assertRaises(ValueError):
            r.answer_card(answer["visit"], 3, True)
        item, = r.get_session_history()["reviews"]
        self.assertEqual(item["grade"], 3)
        next_visit = r.get_current_card()["visit"]
        r.undo_review(item["review_id"], True)
        with self.assertRaisesRegex(ValueError, "Stale review"):
            r.show_answer(next_visit)
        self.assertEqual(r.get_current_card()["card_id"], q["card_id"])
        self.assertTrue(r.get_session_history()["reviews"][0]["undone"])
        with self.assertRaises(ValueError):
            r.undo_review(item["review_id"], True)

    def test_live_rename_25_decks_with_one_approval(self):
        from ankiagent.mcp_collection import read_source

        def commit(plan):
            result = self.w.apply_changes(plan["preview_id"], plan["counts"], True)
            self.assertEqual(result["backend"], "live")
            return result

        def snapshot():
            with read_source(self.s) as (con, decks, _):
                cards = [tuple(r) for r in con.execute("select * from cards order by id")]
                return dict(decks), cards

        prefixes = "00a 00b 00c 00d 01 02 03 04 05 06 06a 06b 06c 06d 07 08 08a 09 10 11 12 13 14 15 16".split()
        paths = {f"Study::{prefix}. Lesson {i}": f"Study::{i:02}. Lesson {i}"
                 for i, prefix in enumerate(prefixes, 1)}
        commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck=name) for name in paths]))
        sel = self.w.select_cards(Criteria(card_ids=self.cards[:2]))
        commit(self.w.preview_changes(sel["selection_id"], Changes(destination=next(iter(paths)), suspend=True)))
        original, cards = snapshot()
        plan = self.w.preview_changes(decks=[
            DeckEdit(action="rename", deck=old, value=new) for old, new in paths.items()])
        self.assertEqual(plan["counts"], dict(decks=25, cards=2, notes=0, media=0))
        self.assertEqual(snapshot(), (original, cards))
        rows = self.w.inspect_changes(plan["preview_id"], limit=25)["items"]
        self.assertEqual({d["before"]: d["after"] for d in rows}, paths)
        result = commit(plan)
        self.assertEqual(snapshot(), ({did: paths.get(name, name) for did, name in original.items()}, cards))
        self.assertEqual(len(list(Path(result["backup_dir"]).glob("*.colpkg"))), 1)
        with self.assertRaisesRegex(ValueError, "expired"):
            commit(plan)
        commit(self.w.preview_undo(result["change_id"]))
        self.assertEqual(snapshot(), (original, cards))

    def test_live_fsrs_moves(self):
        from ankiagent.mcp_collection import read_source

        def snapshot():
            with read_source(self.s) as (con, _, _):
                data = [json.loads(row[0]) for row in con.execute(
                    "select data from cards where id in (?,?) order by id", self.cards[:2])]
                dates = [tuple(r) for r in con.execute("select id, due, ivl, queue, reps from cards order by id")]
                log = [tuple(r) for r in con.execute("select * from revlog order by id")]
                return data, dates, log

        original, dates, log = snapshot()
        self.assertEqual(len(log), 2)
        self.assertTrue(all("s" in state and "d" in state for state in original))
        # Go through both MCP write paths with the packaged add-on loaded.
        sel = self.w.select_cards(Criteria(card_ids=self.cards[:2]))
        plan = self.w.preview_changes(sel["selection_id"], Changes(
            destination="Study::Same", create_missing_decks=True))
        self.assertEqual(plan["fsrs_recomputations"], 0)
        self.assertEqual(self.w.apply_changes(plan["preview_id"], plan["counts"], True)["backend"], "live")
        self.assertEqual(snapshot(), (original, dates, log))
        sel = self.w.select_cards(Criteria(card_ids=self.cards[:1]))
        plan = self.w.preview_changes(sel["selection_id"], Changes(destination="Study::Alternate"))
        self.assertEqual(plan["preset_differences"], {"Default → Alternate": 1})
        self.assertEqual(plan["fsrs_recomputations"], 1)
        self.assertEqual(self.w.apply_changes(plan["preview_id"], plan["counts"], True)["backend"], "live")
        org = Organizer(self.s, self.python)
        plan = org.preview_deck_moves("Study::Same", [
            TagRule(tag_prefix="Lesson1", destination="Study::Alternate")])
        self.assertEqual(org.apply_deck_moves(plan["preview_id"], 1, True)["backend"], "live")
        cleared = [{k: v for k, v in row.items() if k not in {"s", "d", "dr", "decay"}} for row in original]
        self.assertEqual(snapshot(), (cleared, dates, log))
        self.assertEqual(self.w.select_cards(Criteria(decks=["Study::Alternate"]))["total"], 2)
        # Check that the next native answer rebuilds the state with the new target.
        self.stop()
        subprocess.run([self.python, "-I", "-c", """
import sys
from anki.collection import Collection
c = Collection(sys.argv[1])
try:
    card = c.get_card(int(sys.argv[2]))
    assert card.memory_state is None
    card.start_timer()
    c.sched.answerCard(card, 3)
    graded = c.get_card(card.id)
    assert graded.memory_state is not None and abs(graded.desired_retention - 0.86) < 1e-5
finally:
    c.close()
""", str(self.path), str(self.cards[0])], check=True, timeout=30)

    def test_live_batches_and_closed_fallback(self):
        def commit(p):
            return self.w.apply_changes(p["preview_id"], p["counts"], True)
        self.assertEqual(self.s.status()["notes"], 2)
        token = self.w.select_cards(Criteria(card_ids=self.cards[:1]))["selection_id"]
        opts = Changes(destination="Study::New", create_missing_decks=True, suspend=True,
                       add_tags=["Tracked"], set_fields={"Back":"Changed"})
        p = self.w.preview_changes(token, opts)
        res = commit(p)
        self.assertEqual(res["backend"], "live")
        self.assertTrue(res["index_current"])
        self.assertTrue(list(Path(res["backup_dir"]).glob("*.colpkg")))
        self.assertEqual(self.w.select_cards(Criteria(tags=["Tracked"], suspended=True))["total"], 1)
        commit(self.w.preview_undo(res["change_id"]))
        commit(self.w.preview_changes(decks=[DeckEdit(action="rename",deck="Study::New", value="Study::Renamed")]))
        commit(self.w.preview_changes(notes=[Material(external_id="one", deck="Study",
                                                     fields={"Front":"Third", "Back":"Answer"})]))
        self.assertEqual(self.s.status()["notes"], 3)
        org = Organizer(self.s, self.python)
        p = org.preview_deck_moves("Study", [TagRule(tag_prefix="Lesson1", destination="Study::Renamed")])
        self.assertEqual(org.apply_deck_moves(p["preview_id"], 1, True)["backend"], "live")
        from ankiagent import desktop_collection
        view = desktop_collection.snapshot(self.path, card_ids=self.cards[:1])
        desktop_collection.apply(view, {self.cards[0]: "Study::Renamed"})
        self.assertEqual(self.w.select_cards(Criteria(decks=["Study::Renamed"]))["total"], 2)
        self.stop()
        self.assertFalse(self.r.get_reviewer_state()["connected"])
        token = self.w.select_cards(Criteria(card_ids=self.cards[:1]))["selection_id"]
        self.assertEqual(commit(self.w.preview_changes(token, Changes(flag=3)))["backend"], "native")
