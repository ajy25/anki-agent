"""All native operations, including STDIO and failure injection, use disposable collections."""

from contextlib import closing
import asyncio
import base64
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

HAS_MCP = importlib.util.find_spec("mcp") is not None
if HAS_MCP:
    with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2"}):
        from ankiagent.mcp_server import native_runtime
        from ankiagent.mcp_workspace import Changes, Criteria, DeckEdit, Material, Objective, Rule, Workspace
        from ankiagent.retrieval import RetrievalService


FIXTURE = """
from anki.collection import Collection
import sys
col=Collection(sys.argv[1])
try:
    study=col.decks.add_normal_deck_with_name('Study').id
    other=col.decks.add_normal_deck_with_name('Other').id
    sub=col.decks.add_normal_deck_with_name('Study::Source').id
    col.decks.add_config('Rapid Learn')
    for i in range(46):
        note=col.new_note(col.models.by_name('Basic'))
        note['Front']=f'test topic {i}'
        note['Back']='field data'
        note.tags=['Pharm::'+str(1+i%3)]
        if not i:
            note.tags.append('Pharm::2')
        col.add_note(note,study if i%2 else sub)
    col.sched.suspend_cards([note.card_ids()[0]])
    note=col.new_note(col.models.by_name('Cloze'))
    note['Text']='{{c1::Topic one}} is {{c2::different}}'
    note.tags=['Test::123']
    col.add_note(note,study)
    note=col.new_note(col.models.by_name('Basic'))
    note['Front']='outside'
    note['Back']='answer'
    col.add_note(note,other)
finally:
    col.close()
"""


@unittest.skipUnless(HAS_MCP, "Install MCP runtime")
class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.python = native_runtime(os.getenv("ANKI_TEST_PYTHON"))
        except ValueError:
            if os.getenv("ANKI_TEST_PYTHON"):
                raise
            raise unittest.SkipTest("Install native Anki")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "collection.anki2"
        self.native(FIXTURE)
        self.service = RetrievalService(self.root / "cache" / "anki.db", self.path, deck_scope="Study")
        self.w = Workspace(self.service, self.python)

    def native(self, code):
        subprocess.run([self.python, "-I", "-c", code, str(self.path)], check=True, timeout=30)

    def rows(self, sql):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
            return conn.execute(sql).fetchall()

    def commit(self, plan):
        return self.w.apply_changes(plan["preview_id"], plan["counts"], True)

    def test_fsrs_mixed_sources_and_undo(self):
        # Equal FSRS settings under different preset names, a deck-level override,
        # and a different parameter vector with the same retention.
        self.native("""
from anki.collection import Collection
import sys
c = Collection(sys.argv[1])
c.set_config("fsrs", True)
for name in ("Equivalent", "Override", "Different"):
    preset = c.decks.add_config(name)
    if name == "Different":
        preset["fsrsParams6"] = [0.25,1.29,2.30,8.29,6.41,0.83,3.01,0.001,1.87,0.16,
                                 0.79,1.48,0.06,0.26,1.64,0.60,1.87,0.54,0.09,0.06,0.16]
        c.decks.update_config(preset)
    deck = c.decks.get(c.decks.add_normal_deck_with_name("Study::" + name).id)
    deck["conf"] = preset["id"]
    if name != "Different":
        deck["desiredRetention"] = 85 if name == "Override" else 90
    c.decks.update_dict(deck)
    n = c.new_note(c.models.by_name("Basic"))
    n["Front"] = name
    n.tags = ["Memory"]
    c.add_note(n, deck["id"])
    card = c.get_card(n.card_ids()[0])
    card.custom_data = '{"test":1}'
    c.update_card(card)
    card.start_timer()
    c.sched.answerCard(card, 4)
c.sched.suspend_cards([card.id])
c.close()
""")
        query = "select n.flds,c.data from cards c join notes n on n.id=c.nid where c.reps>0"
        def states():
            return {name.split(chr(31))[0]: json.loads(data) for name, data in self.rows(query)}
        schedule = "select id, due, ivl, reps, queue, lapses, flags from cards order by id"
        log = "select * from revlog order by id"
        original, dates, reviews = states(), self.rows(schedule), self.rows(log)
        self.assertEqual(len(reviews), 3)
        self.assertEqual(original["Override"]["dr"], 0.85)
        self.assertEqual(original["Equivalent"]["dr"], 0.9)
        self.assertTrue(all("s" in d and "cd" in d for d in original.values()))
        sel = self.w.select_cards(Criteria(tags=["Memory"]))
        plan = self.w.preview_changes(sel["selection_id"], Changes(
            destination="Study::Destination", create_missing_decks=True, include_suspended=True))
        self.assertEqual(plan["fsrs_recomputations"], 2)
        self.assertEqual(states(), original)
        result = self.commit(plan)
        expected = dict(original)
        for name in ("Override", "Different"):
            expected[name] = {k: v for k, v in original[name].items() if k not in {"s","d","dr","decay"}}
        self.assertEqual(states(), expected)
        self.assertEqual((self.rows(schedule), self.rows(log)), (dates, reviews))
        self.commit(self.w.preview_undo(result["change_id"]))
        self.assertEqual(states(), expected)
        self.assertEqual((self.rows(schedule), self.rows(log)), (dates, reviews))
        self.assertEqual(self.w.select_cards(Criteria(decks=["Study::Destination"]))["total"], 0)

    def test_fsrs_verification_rejects_unrelated_changes(self):
        from ankiagent.mcp_organize import WORKER
        self.native(f"""
import sys
sys.path.insert(0, {str(WORKER.parent)!r})
import native_moves as moves
from unittest.mock import patch
import json
old = dict(s=4.2, d=3.1, dr=0.9, decay=0.154, pos=4, lrt=1234, cd='{{}}')
clean = dict(pos=4, lrt=1234, cd='{{}}')
def snapshot(data, due=7, queue=2, log="same"):
    return {{1: [due, json.dumps(data), queue]}}, log
before = snapshot(old)
for actual, allowed in [(snapshot(clean), set()), (snapshot(clean, due=8), {{1}}),
                        (snapshot(clean, queue=-1), {{1}}), (snapshot(clean, log="different"), {{1}}),
                        (snapshot(dict(clean, cd="changed")), {{1}}), (snapshot(dict(clean, lrt=0)), {{1}}),
                        (snapshot(dict(clean, d=1)), {{1}}), (snapshot(dict(old, s=10)), {{1}})]:
    with patch.object(moves, "schedule", return_value=actual):
        try:
            moves.verify_schedule(None, before, allowed)
        except ValueError:
            continue
        raise AssertionError(actual)
""")

    def test_exact_cards_approval_siblings_and_reversal(self):
        before = self.path.read_bytes()
        sel = self.w.select_cards(Criteria(tags=["Test"], ordinals=[2]), render=True)
        self.assertEqual(sel["total"], 1)
        cid = sel["cards"][0]["card_id"]
        self.assertIn("different", sel["cards"][0]["answer_html"])
        only = self.w.select_cards(Criteria(card_ids=[cid], browser="tag:Test"))
        self.assertEqual(only["total"], 1)
        token = only["selection_id"]
        with self.assertRaisesRegex(ValueError, "NOTE_SCOPE"):
            self.w.preview_changes(token, Changes(add_tags=["New"]))
        opts = Changes(flag=4, destination="Study::Nested::New", create_missing_decks=True, suspend=True)
        plan = self.w.preview_changes(token, opts)
        self.assertEqual(plan["counts"], dict(cards=1, decks=2, notes=0, media=0))
        with self.assertRaisesRegex(ValueError, "APPROVAL_REQUIRED"):
            self.w.apply_changes(plan["preview_id"], plan["counts"], False)
        with self.assertRaisesRegex(ValueError, "COUNT_MISMATCH"):
            self.w.apply_changes(plan["preview_id"], {}, True)
        plan = self.w.preview_changes(token, opts)
        self.assertEqual(before, self.path.read_bytes())
        rec = self.commit(plan)
        self.assertEqual(len(list(Path(rec["backup_dir"]).glob("*.colpkg"))), 1)
        self.assertEqual(self.rows("select id from cards where flags=4 and queue=-1"), [(cid,)])
        with self.assertRaisesRegex(ValueError, "expired"):
            self.commit(plan)
        with self.assertRaisesRegex(ValueError, "STALE"):
            self.w.select_cards(selection_id=token)
        self.commit(self.w.preview_undo(rec["change_id"]))
        self.assertEqual(self.rows("select flags,queue from cards where id=" + str(cid)), [(0, 0)])

    def test_46_cards_context_and_precedence(self):
        sel = self.w.select_cards(Criteria(tags=["Pharm"]))
        self.assertEqual(sel["total"], 46)
        rules = [Rule(tag_prefix="Pharm::" + x, destination="Study::Topics::" + x) for x in "123"]
        opts = Changes(rules=rules, include_suspended=True, create_missing_decks=True)
        preview = self.w.preview_changes(sel["selection_id"], opts)
        self.assertEqual(preview["counts"]["cards"], 45)
        self.assertEqual(preview["conflicts"], 1)
        cid = preview["conflict_examples"][0]["card_id"]
        first = self.w.preview_changes(sel["selection_id"], opts.model_copy(update={"precedence": "first"}))
        self.assertEqual(first["counts"]["cards"], 46)
        opts.overrides = {str(cid): "Study::Topics::2"}
        preview = self.w.preview_changes(sel["selection_id"], opts)
        self.assertEqual(preview["counts"]["cards"], 46)
        history = "select id,nid,queue,ivl,due,reps,lapses,data from cards order by id"
        before = self.rows(history)
        self.commit(preview)
        self.assertEqual(before, self.rows(history))
        self.assertEqual(
            self.w.select_cards(Criteria(card_ids=[cid]))["cards"][0]["deck"], "Study::Topics::2"
        )
        self.assertEqual(self.w.select_cards(Criteria(require_tags=["Pharm::1", "Pharm::2"]))["total"], 1)

    def test_notes_and_stale(self):
        token = self.w.select_cards(Criteria(tags=["Test"]))["selection_id"]
        change = Changes(append_fields={"Back Extra": "<b>source</b>"}, add_tags=["Lesson::One"])
        plan = self.w.preview_changes(token, change)
        extra = self.w.preview_changes(token, Changes(flag=2))
        rec = self.commit(plan)
        with self.assertRaisesRegex(ValueError, "STALE"):
            self.commit(extra)
        self.assertEqual(self.w.select_cards(Criteria(tags=["Lesson"]))["total"], 2)
        self.commit(self.w.preview_undo(rec["change_id"]))
        self.assertEqual(self.w.select_cards(Criteria(tags=["Lesson"]))["total"], 0)
        with self.assertRaises(ValueError):
            self.w.preview_changes(decks=[DeckEdit(action="create", deck="Other::X")])

    def test_reporting_matching_audit(self):
        sel = self.w.select_cards()
        self.assertEqual(sel["total"], 48)
        data = self.w.study_report(sel["selection_id"], group_by="tag", new_per_day=[5])
        self.assertEqual(data["measured"]["new_available"], 47)
        self.assertEqual(data["measured"]["answers"], 0)
        self.assertIsNone(data["measured"]["all_answer_pass_percent"])
        matches = self.w.match_objectives(
            [
                Objective(label="one", question_tags=["Test::123"]),
                Objective(label="different"),
                Objective(label="absentxyz"),
            ]
        )
        self.assertEqual(matches["objectives"][2]["coverage"], "unmatched")
        self.assertEqual(len(matches["overlap"]), 1)
        self.assertEqual(matches["total"], 2)
        self.assertEqual(self.w.audit_cards(sel["selection_id"])["notes_checked"], 47)

    def test_batch_roundtrip(self):
        self.w.inbox.mkdir(parents=True)
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        (self.w.inbox / "tiny.png").write_bytes(png)
        notes = [
            Material(
                external_id="abc",
                deck="Study::Test",
                fields={"Front": "Photo {{image:tiny.png}}", "Back": "<b>Answer</b> {{image:tiny.png}}"},
                tags=["Lesson::One"],
            ),
            Material(
                external_id="def",
                deck="Study::Test",
                model="Cloze",
                expected_cards=2,
                fields={"Text": "{{c1::one}} and {{c2::two}}"},
            ),
        ]
        before = self.path.read_bytes()
        package = self.w.build_deck_package(notes)
        self.assertEqual(package["isolated_imports"], 2)
        self.assertTrue(Path(package["package"]).is_file())
        self.assertEqual(before, self.path.read_bytes())
        plan = self.w.preview_changes(notes=notes)
        self.assertEqual(plan["counts"]["cards"], 3)
        self.commit(plan)
        with self.assertRaisesRegex(ValueError, "External ID"):
            self.w.preview_changes(notes=notes)
        notes[0].fields = {"Back": "Revised"}
        notes[0].update_existing = True
        rec = self.commit(self.w.preview_changes(notes=notes[:1]))
        self.assertTrue(rec["can_undo"])
        self.assertEqual(self.w.select_cards(Criteria(decks=["Study::Test"]))["total"], 3)

    def test_invalid_authoring(self):
        for text in (
            "{{c1::oops",
            "{{c1::}}",
            "{{c1::a}} {{c2::b}}",
            "{{image:../other.png}}",
            "<script>bad</script>{{c1::a}}",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.w.preview_changes(
                    notes=[Material(deck="Study", external_id="broken", model="Cloze", fields={"Text": text})]
                )

    def rename_batch(self, pairs):
        return self.w.preview_changes(decks=[
            DeckEdit(action="rename", deck=old, value=new) for old, new in pairs])

    def test_nested_renames_and_swaps_are_order_independent(self):
        a, b = "Study::Source", "Study::Other"
        self.commit(self.w.preview_changes(decks=[
            DeckEdit(action="create", deck=path) for path in
            [a + "::Old::Leaf", a + "::Inherited", b + "::Child"]]))
        self.commit(self.w.preview_changes(decks=[
            DeckEdit(action="preset", deck=a, value="Rapid Learn", recursive=True)]))
        def snapshot():
            return {did: (name.replace(chr(31), "::"), kind)
                    for did, name, kind in self.rows("select id, name, kind from decks")}
        original = snapshot()
        pairs = [(a + "::Old", b + "::New"), (b, a), (a, b)]
        plan = self.rename_batch(pairs)
        self.assertEqual(plan["counts"], dict(decks=3, cards=23, notes=0, media=0))
        details = self.w.inspect_changes(plan["preview_id"])["items"]
        self.assertEqual(details[0]["children"], [a + "::Old::Leaf"])
        self.assertEqual(details[2]["children"], [a + "::Inherited"])
        result = self.commit(plan)
        expected = dict(pairs + [(a + "::Old::Leaf", b + "::New::Leaf"),
                                 (a + "::Inherited", b + "::Inherited"), (b + "::Child", a + "::Child")])
        self.assertEqual(snapshot(), {k: (expected.get(name, name), kind) for k, (name, kind) in original.items()})
        self.commit(self.w.preview_undo(result["change_id"]))
        self.assertEqual(snapshot(), original)

    def test_invalid_rename_batches_reject_every_edit(self):
        a, b = "Study::Source", "Study::Other"
        self.commit(self.w.preview_changes(decks=[
            DeckEdit(action="create", deck=b), DeckEdit(action="create", deck=a + "::Child")]))
        before = self.path.read_bytes()
        for pairs in (
            [(a, "Study::A"), (a, "Study::B")],
            [(a, "Study::A"), (b, "Study::a")],
            [(a, "Study::A"), (b, "Study::A::Child")],
            [(a, "Study::A"), (b, "Study::Missing::B")],
            [(a, "Study::A"), (b, "Other::B")],
            [(a, "Study::A"), (b, b + "::Inside")],
            [(a, "Study::A"), ("Study", "Study::B")],
            [(a, b)],
        ):
            with self.subTest(pairs=pairs), self.assertRaises(ValueError):
                self.rename_batch(pairs)
        with self.assertRaisesRegex(ValueError, "separately"):
            self.w.preview_changes(decks=[DeckEdit(action="create", deck="Study::C"),
                                         DeckEdit(action="rename", deck=a, value="Study::A")])
        self.assertEqual(self.path.read_bytes(), before)

    def test_rename_rollback_and_changed_subtree_undo(self):
        import ankiagent.mcp_workspace as module
        a, b = "Study::Source", "Study::Other"
        self.commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck=b)]))
        sql = "select id, name, kind from decks order by id"
        original = self.rows(sql)
        for fn in ("native_moves.py", "native_material.py"):
            (self.root / fn).write_bytes(module.WORKER.with_name(fn).read_bytes())
        worker = self.root / "worker.py"
        marker = '        s.col.decks.rename(s.normal[d["before"]], d["after"])'
        worker.write_text(module.WORKER.read_text().replace(
            marker, marker + '\n        raise ValueError("rename interrupted")'))
        pairs = [(a, b), (b, a)]
        plan = self.rename_batch(pairs)
        with patch.object(module, "WORKER", worker), self.assertRaisesRegex(ValueError, "rolled_back"):
            self.commit(plan)
        self.assertEqual(self.rows(sql), original)
        result = self.commit(self.rename_batch(pairs))
        self.commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck=b + "::Added")]))
        with self.assertRaisesRegex(ValueError, "subtree changed"):
            self.w.preview_undo(result["change_id"])

    def test_undo_rejects_reused_deck_names(self):
        a, b = "Study::Empty", "Study::Renamed"
        self.commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck=a)]))
        renamed = self.commit(self.rename_batch([(a, b)]))
        self.commit(self.rename_batch([(b, "Study::Elsewhere")]))
        self.commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck=b)]))
        with self.assertRaisesRegex(ValueError, "Deck identity changed"):
            self.w.preview_undo(renamed["change_id"])

        # Moving every card away leaves an empty source path that can also be reused.
        source = "Study::Source"
        token = self.w.select_cards(Criteria(decks=[source]))["selection_id"]
        moved = self.commit(self.w.preview_changes(token, Changes(destination="Study")))
        self.commit(self.rename_batch([(source, "Study::Original")]))
        self.commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck=source)]))
        with self.assertRaisesRegex(ValueError, "Deck identity changed"):
            self.w.preview_undo(moved["change_id"])

    def test_presets_rename_and_undo(self):
        plan = self.w.preview_changes(
            decks=[DeckEdit(action="preset", deck="Study", value="Rapid Learn", recursive=True)]
        )
        self.assertEqual(plan["counts"]["decks"], 2)
        rec = self.commit(plan)
        self.assertEqual({d["preset"] for d in self.w.inspect_collection()["decks"]}, {"Rapid Learn"})
        self.commit(self.w.preview_undo(rec["change_id"]))
        self.assertEqual({d["preset"] for d in self.w.inspect_collection()["decks"]}, {"Default"})
        self.commit(self.w.preview_changes(decks=[DeckEdit(action="create", deck="Study::Source::Child")]))
        rec = self.commit(
            self.w.preview_changes(
                decks=[DeckEdit(action="rename", deck="Study::Source", value="Study::Target")]
            )
        )
        self.assertIn("Study::Target::Child", [x["deck"] for x in self.w.inspect_collection()["decks"]])
        self.commit(self.w.preview_undo(rec["change_id"]))
        self.assertIn("Study::Source::Child", [x["deck"] for x in self.w.inspect_collection()["decks"]])

    def test_real_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def run():
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "run_mcp.py",
                    "--collection",
                    str(self.path),
                    "--cache-dir",
                    str(self.root / "cache"),
                    "--deck",
                    "Study",
                    "--enable-edits",
                    "--anki-python",
                    self.python,
                ],
            )
            async with stdio_client(params) as streams:
                async with ClientSession(*streams) as client:
                    await client.initialize()
                    tools = {x.name for x in (await client.list_tools()).tools}
                    self.assertIn("apply_changes", tools)

                    async def call(name, **args):
                        result = await client.call_tool(name, args)
                        self.assertFalse(result.isError, result.content)
                        return result.structuredContent

                    sel = await call("select_cards", criteria={"tags": ["Test"], "ordinals": [1]})
                    self.assertEqual(sel["total"], 1)
                    preview = await call(
                        "preview_changes", selection_id=sel["selection_id"], changes={"flag": 5}
                    )
                    rec = await call(
                        "apply_changes",
                        preview_id=preview["preview_id"],
                        approved_counts=preview["counts"],
                        confirmed=True,
                    )
                    self.assertEqual(rec["status"], "applied")
                    self.assertEqual(self.rows("select count(*) from cards where flags=5"), [(1,)])

        asyncio.run(run())

    def test_review_logs_native_fsrs_and_filtered_deck(self):
        self.native(
            """
import sys
from anki.collection import Collection
from anki.cards import FSRSMemoryState
c=Collection(sys.argv[1])
try:
    ids=sorted(c.find_cards("tag:Pharm -is:suspended"))
    for i,ivl in enumerate([35, 9, 45, 10]):
        card=c.get_card(ids[i])
        card.queue=card.type=2
        card.ivl=ivl
        card.due=c.sched.today-(i==2)
        card.reps=10
        card.lapses=6
        card.factor=2500
        card.memory_state=FSRSMemoryState(stability=22,difficulty=7)
        c.update_card(card)
        if i<2:
            card.start_timer()
            c.sched.answerCard(card,[1,3][i])
    card=c.get_card(ids[4])
    card.start_timer()
    c.sched.answerCard(card,3)
    d=c.sched.get_or_create_filtered_deck(0)
    d.name="Study::Filter"
    del d.config.search_terms[1:]
    d.config.search_terms[0].search="cid:"+str(ids[5])
    c.sched.add_or_update_filtered_deck(d)
finally:
    c.close()
"""
        )
        prior = self.rows("select * from revlog order by id")
        self.assertEqual(len(prior), 3)
        sel = self.w.select_cards()
        data = self.w.study_report(sel["selection_id"], period="week", group_by="deck", depth=2)["measured"]
        self.assertEqual((data["mature"]["percent"], data["young"]["percent"]), (0, 100))
        self.assertEqual(data["introductions"], 1)
        self.assertEqual(data["overdue"], 1)
        self.assertGreaterEqual(data["due_today"], 1)
        self.assertEqual(data["recent_misses"][0]["review_lapses"], 1)
        recall = self.w.select_cards(Criteria(phases=["mature"], recall_below=1), render=True)
        self.assertEqual(recall["total"], 1)
        self.assertAlmostEqual(recall["cards"][0]["fsrs"]["stability"], 22)
        filtered = self.w.select_cards(Criteria(decks=["Study::Filter"]))
        self.assertEqual(filtered["total"], 1)
        plan = self.w.preview_changes(filtered["selection_id"], Changes(flag=6))
        self.assertEqual(plan["skipped"]["filtered"], 1)
        self.assertIsNone(plan["preview_id"])
        cols = "select id,type,ivl,due,data,lapses,reps,queue from cards order by id"
        before = self.rows(cols)
        rec = self.commit(self.w.preview_changes(sel["selection_id"], Changes(flag=1)))
        self.assertEqual(before, self.rows(cols))
        self.assertEqual(prior, self.rows("select * from revlog order by id"))
        self.commit(self.w.preview_undo(rec["change_id"]))
        self.assertEqual(before, self.rows(cols))

    def test_rollback_and_unknown_outcome(self):
        import ankiagent.mcp_workspace as module

        shims = ("native_moves.py", "native_material.py")
        for fn in shims:
            (self.root / fn).write_bytes(module.WORKER.with_name(fn).read_bytes())
        worker = self.root / "worker.py"
        worker.write_text(
            module.WORKER.read_text().replace(
                "        guard = verify(s, plan, before, siblings, True)",
                "        raise ValueError('injected failure after edits')",
            )
        )
        query = "select id,did,queue,flags from cards order by id"
        before = self.rows(query)
        sel = self.w.select_cards(Criteria(tags=["Test"]))
        plan = self.w.preview_changes(sel["selection_id"], Changes(flag=2, destination="Study::Source"))
        with patch.object(module, "WORKER", worker), self.assertRaisesRegex(ValueError, "rolled_back"):
            self.commit(plan)
        self.assertEqual(before, self.rows(query))
        sel = self.w.select_cards(Criteria(tags=["Test"]))
        plan = self.w.preview_changes(sel["selection_id"], Changes(flag=3))
        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("worker", 300)
        ), self.assertRaisesRegex(ValueError, "UNCERTAIN"):
            self.commit(plan)
        self.assertEqual(self.w.change_history()["changes"][0]["status"], "pending")
        with self.assertRaisesRegex(ValueError, "expired"):
            self.commit(plan)

    def test_no_cross_scope_notes_and_duplicate_fronts(self):
        self.native(
            """
import sys
from anki.collection import Collection
c=Collection(sys.argv[1])
try:
    c.set_deck([sorted(c.find_cards("tag:Test"))[-1]],c.decks.id_for_name("Other"))
finally:
    c.close()
"""
        )
        sel = self.w.select_cards(Criteria(tags=["Test"]))
        self.assertEqual(sel["total"], 1)
        with self.assertRaisesRegex(ValueError, "out-of-scope"):
            self.w.preview_changes(sel["selection_id"], Changes(add_tags=["bad"], allow_siblings=True))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.w.preview_changes(
                notes=[
                    Material(external_id="dup", deck="Study", fields={"Front": "test topic 0", "Back": "x"})
                ]
            )

    def test_custom_model_and_missing_media(self):
        self.native(
            """
import sys
from anki.collection import Collection
c=Collection(sys.argv[1])
try:
    model=c.models.copy(c.models.by_name("Basic"),add=False)
    model["name"]="Lecture"
    c.models.add_field(model,c.models.new_field("Source"))
    c.models.add(model)
    n=c.new_note(model)
    n['Front']='Missing <img src="lost.png">'
    n['Back']='Answer'
    c.add_note(n,c.decks.id_for_name("Study"))
finally:
    c.close()
"""
        )
        self.assertIn("Source", self.w.inspect_collection(model="Lecture")["models"][0]["fields"])
        items = [
            Material(
                external_id="path:02",
                model="Lecture",
                deck="Study::Path",
                fields={"Front": "slide", "Back": "answer", "Source": "Lecture 2"},
            )
        ]
        self.assertEqual(self.w.build_deck_package(items)["isolated_imports"], 2)
        sel = self.w.select_cards(Criteria(fields={"Front": "Missing"}))
        self.assertEqual(self.w.audit_cards(sel["selection_id"])["counts"]["missing_media"], 1)

    def test_incremental_cache_follows_move_and_undo(self):
        self.service.status(refresh=True)
        self.assertEqual(self.service.collection_stats(deck="Study::Source")["availability"]["suspended"], 0)
        sel = self.w.select_cards(Criteria(tags=["Test"], ordinals=[2]))
        rec = self.commit(
            self.w.preview_changes(sel["selection_id"], Changes(destination="Study::Source", suspend=True))
        )
        self.assertTrue(rec["incremental"])
        self.assertTrue(rec["index_current"])
        self.assertEqual(self.service.collection_stats(deck="Study::Source")["counts"]["total"], 24)
        self.assertEqual(self.service.collection_stats(deck="Study::Source")["availability"]["suspended"], 1)
        self.assertEqual(self.service.collection_stats(deck="Study")["availability"]["suspended"], 2)
        direct = self.w.select_cards(Criteria(decks=["Study::Source"], suspended=True))
        self.assertEqual(direct["page_cid_query"], sel["page_cid_query"])
        self.assertTrue(self.commit(self.w.preview_undo(rec["change_id"]))["incremental"])
        self.assertEqual(self.service.collection_stats(deck="Study::Source")["counts"]["total"], 23)

    def test_vectors_and_stale_media(self):
        import hashlib

        sel = self.w.select_cards(Criteria(tags=["Test"]))
        guid = sel["cards"][0]["guid"]
        text = self.rows("select flds from notes where guid='" + guid.replace("'", "''") + "'")[0][0]
        path = self.w.inbox.parent / "embeddings.jsonl"
        self.w.inbox.mkdir(parents=True)
        row = {"guid": guid, "sha256": hashlib.sha256(text.encode()).hexdigest(), "vector": [1.0, 0.0]}
        path.write_text(json.dumps(row))
        obj = Objective(label="synonym", embedding=[1.0, 0.0])
        self.assertEqual(self.w.match_objectives([obj])["total"], 2)
        row["sha256"] = "outdated"
        path.write_text(json.dumps(row))
        self.assertEqual(self.w.match_objectives([obj])["total"], 0)
        img = self.w.inbox / "test.png"
        img.write_bytes(
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
            )
        )
        plan = self.w.preview_changes(
            notes=[
                Material(
                    external_id="check-media",
                    deck="Study",
                    fields={"Front": "Image {{image:test.png}}", "Back": "Answer"},
                )
            ]
        )
        img.write_bytes(img.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "rejected"):
            self.commit(plan)
        self.assertEqual(self.rows("select count(*) from notes"), [(48,)])

    def test_only_conflicts_are_inspectable_but_not_writable(self):
        token = self.w.select_cards(Criteria(require_tags=["Pharm::1", "Pharm::2"]))["selection_id"]
        plan = self.w.preview_changes(
            token,
            Changes(
                rules=[
                    Rule(tag_prefix="Pharm::1", destination="Study"),
                    Rule(tag_prefix="Pharm::2", destination="Study::Source"),
                ]
            ),
        )
        self.assertFalse(plan["applicable"])
        self.assertEqual(self.w.inspect_changes(plan["preview_id"], conflicts=True)["total"], 1)
        with self.assertRaisesRegex(ValueError, "NO_CHANGES"):
            self.commit(plan)
