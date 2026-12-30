"""Exercise Anki's local profile lifecycle without accessing user preferences."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ankiagent import live
from ankiagent.live_addon import LIVE_ENABLED, Live


class LivePreferenceTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(patch.object(live, "directory", return_value=self.root / "live"))
        self.warning = Mock()
        self.enterContext(patch.dict(sys.modules, {
            "aqt.qt": SimpleNamespace(QTimer=Mock()),
            "aqt.utils": SimpleNamespace(showWarning=self.warning),
        }))
        self.profiles = {}
        self.launch()

    def launch(self):
        self.hooks = SimpleNamespace(profile_did_open=[], profile_will_close=[], state_did_undo=[])
        self.mw = Mock()
        self.server_type = Mock()
        self.server_type.return_value.listen.return_value = True
        self.session = Live(self.mw, self.hooks, self.server_type)
        self.click = self.session.menu.triggered.connect.call_args.args[0]

    def load(self, name):
        pm = self.mw.pm
        pm.profile = self.profiles.get(name, {}).copy()
        pm.save.side_effect = lambda: self.profiles.update({name: pm.profile.copy()})
        self.mw.col.path = str(self.root / name / "collection.anki2")
        self.hooks.profile_did_open[0]()

    def close(self):
        self.hooks.profile_will_close[0]()
        self.assertIsNone(self.session.token)
        self.assertFalse(live.endpoints(self.mw.col.path)[1].exists())
        self.session.menu.setChecked.assert_called_with(False)

    def test_restart_switch_and_persistent_opt_out(self):
        self.load("first")
        self.assertIsNone(self.session.token)
        self.click(True)
        first_token = self.session.token
        self.assertTrue(first_token)
        self.session.history.append(({"grade": 3}, 1))
        self.close()
        self.assertFalse(self.session.history)
        self.assertEqual(self.profiles, {"first": {LIVE_ENABLED: True}})
        self.load("second")
        self.assertIsNone(self.session.token)
        self.close()
        self.launch()
        self.load("first")
        self.session.menu.setChecked.assert_called_with(True)
        self.assertTrue(self.session.token)
        self.assertNotEqual(self.session.token, first_token)
        self.mw.pm.save.assert_not_called()
        self.click(False)
        self.assertIsNone(self.session.token)
        self.close()
        self.launch()
        self.load("first")
        self.server_type.assert_not_called()
        self.assertFalse(self.profiles["first"][LIVE_ENABLED])
        self.warning.assert_not_called()

    def test_manual_undo_tracks_grades_across_intervening_edits(self):
        self.load("first")
        self.click(True)
        col = self.mw.col
        col.tr.actions_answer_card.return_value = "Answer Card"
        col.decks.name.return_value = "Study"
        for step in (10, 11):
            col.undo_status.return_value = SimpleNamespace(undo="Answer Card", last_step=step)
            self.session.graded(SimpleNamespace(id=step, nid=step, did=1), 3)
        for counter, expected in [(12, [False, False]), (11, [False, True]), (10, [True, True])]:
            self.hooks.state_did_undo[0](SimpleNamespace(counter=counter))
            self.assertEqual([item["undone"] for item, _ in self.session.history], expected)
        self.close()

    def test_failed_activation_does_not_opt_in(self):
        self.load("first")
        self.server_type.return_value.listen.return_value = False
        self.click(True)
        self.assertIsNone(self.session.token)
        self.session.menu.setChecked.assert_called_with(False)
        self.mw.pm.save.assert_not_called()
        self.warning.assert_called_once()

    def test_disable_stops_live_even_when_saving_fails(self):
        self.load("first")
        self.click(True)
        self.mw.pm.save.side_effect = OSError("disk full")
        self.click(False)
        self.assertIsNone(self.session.token)
        self.assertFalse(self.mw.pm.profile[LIVE_ENABLED])
        self.warning.assert_called_once()
