"""Legacy suspend / unsuspend history and removed desktop routes.

A fake AnkiConnect tracks the suspended card IDs for undo verification.
"""

import importlib
import os
import tempfile
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"DECK_PATH": "/unused/collection.anki2", "DECK_NAME": ""}):
    from ankiagent import anki_connect, ingest, organize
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
                     patch.object(anki_connect, "invoke", side_effect=self.invoke)):
            mock.start()
            self.addCleanup(mock.stop)

    def invoke(self, action, **params):
        self.calls.append(action)
        if action == "version":
            return 6
        if action == "getMediaDirPath":
            return str(ingest.DECK_PATH.parent / "collection.media")
        if action == "findCards":
            term, _, state = params["query"].partition(" ")
            ids = {int(cid) for cid in term.removeprefix("cid:").split(",")} & {101, 201, 301}
            if state == "is:suspended":
                ids &= self.suspended
            elif state == "-is:suspended":
                ids -= self.suspended
            return list(ids)
        if action == "suspend":
            self.suspended.update(params["cards"])
            return True
        if action == "unsuspend":
            self.suspended.difference_update(params["cards"])
            return None  # Some versions return null. Verify against the actual state.
        raise AssertionError(action)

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
        def no_change(action, **params):
            return False if action == "suspend" else self.invoke(action, **params)
        with patch.object(anki_connect, "invoke", side_effect=no_change):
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
