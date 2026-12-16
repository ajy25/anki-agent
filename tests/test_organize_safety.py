"""Regression coverage for collection identity, reviewed selections, and recovery.

All Anki calls use stateful fakes. No real collection or provider is contacted.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_move_to_deck as move_tests
from ankiagent import desktop_collection as anki, ingest, organize


class OrganizeSafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.collection = self.root / "User 1" / "collection.anki2"
        self.collection.parent.mkdir()
        for p in (patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": str(self.root / "app")}),
                  patch.object(ingest, "DECK_PATH", self.collection),
                  patch.dict(organize._previews, {}, clear=True),
                  patch.object(organize, "_sync_cache")):
            p.start()
            self.addCleanup(p.stop)
        self.client = move_tests.app_module.app.test_client()

    def connect(self, fake):
        fake.install(self)
        return fake

    def move(self, nids=None, target="GI"):
        nids = nids or [1]
        preview = organize.preview_move(nids, target)
        return organize.move_notes(nids, target, preview_id=preview["preview_id"])

    def test_missing_collection_blocks_preview_status_and_picker(self):
        response = self.client.post("/api/move/preview", json={"nids": [1], "target": "GI"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("collection.anki2", response.get_json()["error"])
        for url in ("/api/anki/status", "/api/anki/decks"):
            self.assertEqual(self.client.get(url).status_code, 503)
        self.assertFalse(self.collection.exists())

    def test_invalid_collection_and_export_fail_closed(self):
        for path in (self.collection, self.root / "deck.txt"):
            path.write_text("invalid")
            with patch.object(ingest, "DECK_PATH", path), self.assertRaises(anki.CollectionError):
                organize.preview_move([1], "GI")

    def test_symlink_to_selected_profile_resolves_to_same_identity(self):
        self.connect(move_tests.FakeAnki())
        alias = self.root / "profile-link"
        alias.symlink_to(self.collection.parent, target_is_directory=True)
        with patch.object(ingest, "DECK_PATH", alias / "collection.anki2"):
            self.assertEqual(organize.preview_move([1], "GI")["cards_to_move"], 2)
        anki.snapshot.assert_called_once_with(self.collection, nids=[1])

    def test_same_path_replacement_or_new_destination_invalidates_preview(self):
        fake = self.connect(move_tests.FakeAnki())
        for change in ("profile", "destination"):
            body = {"nids": [1], "target": "New"}
            body["preview_id"] = self.client.post("/api/move/preview", json=body).get_json()["preview_id"]
            if change == "profile":
                fake.identity = [1, 2, {}]
            else:
                fake.decks.add("New")
            self.assertEqual(self.client.post("/api/move", json=body).status_code, 409)
        self.assertNotIn("changeDeck", fake.calls)

    def test_setup_switch_invalidates_preview_even_when_anki_matches_new_setup(self):
        fake = self.connect(move_tests.FakeAnki())
        preview = organize.preview_move([1], "GI")
        other = self.root / "Other" / "collection.anki2"
        with patch.object(ingest, "DECK_PATH", other):
            with self.assertRaises(organize.StalePreview):
                organize.move_notes([1], "GI", preview_id=preview["preview_id"])
        self.assertNotIn("changeDeck", fake.calls)

    def test_undo_is_bound_to_originating_collection_and_legacy_entries_fail_closed(self):
        fake = self.connect(move_tests.FakeAnki())
        moved = self.move()
        writes = fake.calls.count("changeDeck")
        with patch.object(ingest, "DECK_PATH", self.root / "Other" / "collection.anki2"):
            self.assertEqual(organize.list_moves(), [])
            with self.assertRaises(ValueError):
                organize.undo_move(moved["id"])
        entries = organize._read_history()
        del entries[0]["collection"]
        organize._write_history(entries)
        with self.assertRaisesRegex(ValueError, "no saved profile"):
            organize.undo_move(moved["id"])
        self.assertEqual(fake.calls.count("changeDeck"), writes)

    def test_write_routes_require_preview_and_token_is_single_use(self):
        fake = self.connect(move_tests.FakeAnki())
        body = {"nids": [1], "target": "GI"}
        self.assertEqual(self.client.post("/api/move", json=body).status_code, 409)
        preview = self.client.post("/api/move/preview", json=body).get_json()
        body["preview_id"] = preview["preview_id"]
        self.assertEqual(self.client.post("/api/move", json=body).status_code, 200)
        self.assertEqual(self.client.post("/api/move", json=body).status_code, 409)
        self.assertEqual(fake.calls.count("changeDeck"), 1)

    def test_expired_and_modified_previews_cannot_be_applied(self):
        fake = self.connect(move_tests.FakeAnki())
        for mutation in ("expired", "target", "notes"):
            with self.subTest(mutation=mutation):
                preview = organize.preview_move([1], "GI")
                token = preview["preview_id"]
                if mutation == "expired":
                    organize._previews[token]["created"] -= organize.PREVIEW_TTL + 1
                with self.assertRaises(organize.StalePreview):
                    organize.move_notes([2] if mutation == "notes" else [1],
                                        "Other" if mutation == "target" else "GI", preview_id=token)
        self.assertNotIn("changeDeck", fake.calls)

    def test_new_cloze_or_changed_original_deck_requires_new_move_preview(self):
        for mutation in ("new_card", "moved_card"):
            with self.subTest(mutation=mutation):
                fake = move_tests.FakeAnki()
                with patch.object(anki, "snapshot", side_effect=fake.snapshot):
                    preview = organize.preview_move([1], "GI")
                    if mutation == "new_card":
                        fake.cards[13] = (1, "Study Deck::B&B")
                    else:
                        fake.cards[11] = (1, "Elsewhere")
                    with self.assertRaises(organize.StalePreview):
                        organize.move_notes([1], "GI", preview_id=preview["preview_id"])
                    self.assertNotIn("changeDeck", fake.calls)

    def test_lost_move_response_preserves_originals_and_allows_undo(self):
        fake = self.connect(move_tests.FakeAnki())
        original = dict(fake.cards)
        preview = organize.preview_move([1], "GI")
        def lost_response(view, updates):
            fake.apply(view, updates)
            raise TimeoutError("response lost after commit")
        with patch.object(anki, "apply", side_effect=lost_response):
            response = self.client.post("/api/move", json={"nids": [1], "target": "GI",
                                                         "preview_id": preview["preview_id"]})
        self.assertEqual(response.status_code, 503)
        self.assertIn("recovery record", response.get_json()["error"])
        self.assertNotIn("Nothing was changed", response.get_json()["error"])
        self.assertEqual(fake.deck_of(11), "GI")
        entry = organize._read_history()[-1]
        self.assertEqual(entry["status"], "uncertain")
        self.assertEqual(entry["collection"], str(self.collection))
        self.assertEqual(entry["cards"][0], [11, 1, original[11][1]])
        organize.undo_move(entry["id"])
        self.assertEqual(fake.cards, original)

    def test_failed_completion_log_update_keeps_pending_recovery_record(self):
        fake = self.connect(move_tests.FakeAnki())
        with patch.object(organize, "_update_entry", side_effect=OSError("disk full")):
            with self.assertRaises(organize.ChangeUncertain):
                self.move()
        entry = organize._read_history()[-1]
        self.assertEqual(entry["status"], "pending")
        self.assertEqual(fake.deck_of(11), "GI")
        organize.undo_move(entry["id"])
        self.assertEqual(fake.deck_of(11), "Study Deck::B&B")

    def test_failed_undo_keeps_record_for_safe_retry(self):
        fake = self.connect(move_tests.FakeAnki())
        moved = self.move([1, 2])
        def partial(view, updates):
            fake.apply(view, updates)
            raise TimeoutError("undo response lost")
        with patch.object(anki, "apply", side_effect=partial):
            with self.assertRaises(organize.ChangeUncertain):
                organize.undo_move(moved["id"])
        self.assertEqual(organize._read_history()[-1]["status"], "uncertain")
        organize.undo_move(moved["id"])
        self.assertEqual(fake.deck_of(11), "Study Deck::B&B")
        self.assertEqual(fake.deck_of(21), "Study Deck::Pathoma")

    def test_uncertain_history_is_not_pruned_or_hidden_by_new_changes(self):
        pending = {"id": "recover", "collection": str(self.collection), "status": "uncertain", "cards": []}
        entries = [pending] + [{"id": str(i), "collection": str(self.collection), "status": "done", "cards": []}
                               for i in range(organize.HISTORY_LIMIT + 5)]
        organize._write_history(entries)
        self.assertEqual(len(organize._read_history()), organize.HISTORY_LIMIT + 1)
        self.assertIn("recover", [e["id"] for e in organize.list_moves()])


if __name__ == "__main__":
    unittest.main()
