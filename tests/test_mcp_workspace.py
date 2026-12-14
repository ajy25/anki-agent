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
