"""Qt host for the shipped add-on. Uses a disposable native Anki collection, simulated GUI."""
from pathlib import Path
from types import SimpleNamespace as NS
import json
import os
import sys

# The parent expects a single JSON line. Native Anki can print slow-operation
# diagnostics on stdout even while the disposable collection is being created.
ready = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)

from PyQt6.QtCore import QCoreApplication, QTimer
from PyQt6.QtNetwork import QLocalServer
from anki.collection import Collection
from anki.lang import set_lang

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
app = QCoreApplication([])
set_lang("en_US")
col = Collection(str(root / "collection.anki2"))
did = col.decks.add_normal_deck_with_name("Study").id
cards = []
for idx, deck in enumerate([did, did, 1]):
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"] = f"Question {idx}"
    note["Back"] = f"Secret {idx}"
    note.tags = ["Lesson" + str(idx)]
    col.add_note(note, deck)
    cards.extend(note.card_ids())

if (root / "fsrs").exists():
    col.set_config("fsrs", True)
    for cid in cards[:2]:
        card = col.get_card(cid)
        card.start_timer()
        col.sched.answerCard(card, 4)
    preset = col.decks.add_config("Alternate")
    preset["desiredRetention"] = 0.86
    col.decks.update_config(preset)
    dest = col.decks.get(col.decks.add_normal_deck_with_name("Study::Alternate").id)
    dest["conf"] = preset["id"]
    col.decks.update_dict(dest)


class Hook(list):
    def __call__(self, *args):
        for fn in self:
            fn(*args)


hooks = NS(**{key: Hook() for key in ("reviewer_did_show_question", "reviewer_did_show_answer",
    "reviewer_did_answer_card", "reviewer_will_end", "profile_did_open", "profile_will_close", "state_did_undo")})


class Operation:
    def __init__(self, parent, op, success=None):
        self.op, self.ok = op, success

    def success(self, cb):
        self.ok = cb
        return self

    def failure(self, cb):
        self.fail = cb
        return self

    def run_in_background(self):
        def run():
            try:
                self.ok(self.op(col))
            except Exception as exc:
                self.fail(exc)
        QTimer.singleShot(0, run)


class Reviewer:
    state = None
    stale = False

    def refresh_if_needed(self):
        if self.stale:
            self.stale = False
            start("review")

    def _showAnswer(self):
        self.state = "answer"
        hooks.reviewer_did_show_answer(self.card)

    def _answerCard(self, grade):
        self.state = "transition"
        col.sched.answerCard(self.card, grade)
        self.card.load()
        hooks.reviewer_did_answer_card(self, self.card, grade)
        start("review")


def start(state):
    mw.state = state
    reviewer = mw.reviewer
    reviewer.card = col.sched.getCard()
    if reviewer.card:
        reviewer.state = "question"
        hooks.reviewer_did_show_question(reviewer.card)
    else:
        hooks.reviewer_will_end()
        mw.state = "overview"


menu = NS(triggered=NS(connect=lambda fn: None), setChecked=lambda v: None, setCheckable=lambda v: None)
mw = NS(col=col, state="deckBrowser", moveToState=start, reviewer=Reviewer(),
        pm=NS(collectionPath=lambda: col.path, profile={}, save=lambda: None), progress=NS(busy=lambda: False),
        form=NS(menuTools=NS(addAction=lambda _: menu)))
hooks.state_did_undo.append(lambda _: setattr(mw.reviewer, "stale", True))
browser = NS()


def open_browser(name, parent, *, search):
    query, = search
    assert query.startswith("cid:")
    selected = [int(value) for value in query[4:].split(",")]
    # Include a user-selected card outside the client's configured deck.
    browser.selected_cards = lambda: selected + cards[2:]
    dialogs._dialogs[name][1] = browser
    return browser


dialogs = NS(_dialogs={"Browser": [None, None]}, open=open_browser)
if sys.argv[2:]:
    from PyQt6.QtNetwork import QLocalSocket
    from PyQt6.QtCore import QSocketNotifier
    class PairedServer(QLocalServer):
        def listen(self, path):
            self.ready = []
            self.watch = []
            if path.endswith("review.sock"):
                return True
            for fd in map(int, sys.argv[2:]):
                watch = QSocketNotifier(fd, QSocketNotifier.Type.Read)
                self.watch.append(watch)
                def incoming(*_, descriptor=fd, notifier=watch):
                    notifier.setEnabled(False)
                    client = QLocalSocket(self)
                    assert client.setSocketDescriptor(descriptor)
                    self.ready.append(client)
                    self.newConnection.emit()
                watch.activated.connect(incoming)
            return True
        def hasPendingConnections(self):
            return bool(self.ready)
        def nextPendingConnection(self):
            return self.ready.pop(0)
    QLocalServer = PairedServer
sys.modules["aqt"] = NS(mw=mw, gui_hooks=hooks, dialogs=dialogs)
sys.modules["aqt.qt"] = NS(QLocalServer=QLocalServer, QTimer=QTimer)
sys.modules["aqt.operations"] = NS(QueryOp=Operation, CollectionOp=Operation)
addon = __import__(next(root.glob("*/manifest.json")).parent.name)
addon.live_addon.live.directory = lambda: root / "ipc"
hooks.profile_did_open()
assert addon._live.token is None
addon._live.toggle(True)
with ready:
    print(json.dumps(cards), file=ready)
timer = QTimer()
timer.timeout.connect(lambda: app.quit() if (root / "stop").exists() else None)
timer.start(30)
QTimer.singleShot(90000, app.quit)
app.exec()
hooks.profile_will_close()
col.close()
