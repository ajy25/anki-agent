"""Legacy suspend / unsuspend history and removed desktop routes.

A fake worker tracks the suspended card IDs for undo verification.
"""

import importlib
import os
import tempfile
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import desktop_collection, ingest, organize
with patch.object(ingest, "ensure_built", return_value=None):
    app_module = importlib.import_module("ankiagent.app")

GI = "Study Deck::GI subdeck"


class LegacyUndoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.suspended = {301}
        self.calls = []
        for mock in (patch.dict(os.environ, {"ANKIAGENT_DATA_DIR": tmp.name}),
                     patch.object(desktop_collection, "snapshot", side_effect=self.snapshot),
                     patch.object(desktop_collection, "apply", side_effect=self.apply)):
            mock.start()
            self.addCleanup(mock.stop)

    def snapshot(self, path, *, card_ids):
        cards = {cid: {"from": GI, "suspended": cid in self.suspended, "filtered": False}
                 for cid in card_ids if cid in {101, 201, 301}}
        return desktop_collection.Snapshot(path, [], {GI}, cards)

    def apply(self, view, updates, *, suspension):
        self.calls.append(suspension)
        if suspension:
            self.suspended.update(updates)
        else:
            self.suspended.difference_update(updates)

    def save_legacy_change(self, action, cards, status="done"):
        organize._write_history([{"id": "legacy", "action": action, "target": GI,
                                  "status": status, "cards": cards, "collection": organize._collection()}])

    def test_undo_legacy_suspend_from_recent_changes(self):
        self.suspended.add(201)
        self.save_legacy_change("suspend", [201])
        client = app_module.app.test_client()
        history = client.get("/api/moves").get_json()["moves"]
        self.assertEqual(history[0]["action"], "suspend")
        result = client.post("/api/moves/legacy/undo", json={}).get_json()
        self.assertEqual(result["restored"], 1)
        self.assertEqual(self.suspended, {301})
        self.assertEqual(organize.list_moves()[0]["status"], "undone")
        with self.assertRaises(ValueError):
            organize.undo_move("legacy")

    def test_partial_legacy_changes_skip_missing_and_already_reverted_cards(self):
        for action in ("suspend", "unsuspend"):
            with self.subTest(action=action):
                self.suspended = {301}
                self.save_legacy_change(action, [201, 301, 999], "uncertain")
                result = organize.undo_move("legacy")
                self.assertEqual((result["restored"], result["skipped"]), (1, 2))
                self.assertEqual(self.suspended, set() if action == "suspend" else {201, 301})

    def test_unverified_undo_preserves_recovery(self):
        self.save_legacy_change("unsuspend", [201])
        with patch.object(desktop_collection, "apply", side_effect=TimeoutError):
            with self.assertRaises(organize.ChangeUncertain):
                organize.undo_move("legacy")
        self.assertEqual(organize.list_moves()[0]["status"], "uncertain")
        self.assertEqual(organize.undo_move("legacy")["restored"], 1)

    def test_new_suspend_and_unsuspend_routes_are_unavailable(self):
        client = app_module.app.test_client()
        for url in ("/api/cards/preview", "/api/cards/apply"):
            response = client.post(url, json={"action": "suspend", "deck": GI})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.calls, [])
