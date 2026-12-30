"""Bundled as __init__.py in the optional Anki Agent reviewer add-on."""
import json
from pathlib import Path
import secrets
import sys

from aqt import gui_hooks, mw
from aqt.qt import QLocalServer

# A one-way local subscription. No HTTP port, commands, model credentials,
# card text or review log. Never wait for Desktop on Anki's GUI thread.
_server = QLocalServer()
_clients = set()
_card = None
_review = None
_phase = "idle"
_live = None


def _prediction():
    # The scheduler's idempotent read includes the current card. Never advance it.
    try:
        cards = mw.col.sched.get_queued_cards(fetch_limit=2).cards
        if len(cards) < 2 or cards[0].card.id != _card.id:
            return None
        card = cards[1].card
        if card.id != _card.id:
            return dict(cid=card.id, nid=card.note_id, ordinal=card.template_idx,
                        deck=mw.col.decks.name(card.deck_id), reps=card.reps)
    except Exception:
        # Some schedulers and preview modes cannot expose a second card.
        return None


def _event(grade=None):
    event = {"phase": _phase, "protocol": 4}
    if _card is None:
        return event
    event.update(review=_review, collection=mw.pm.collectionPath(), cid=_card.id,
                 nid=_card.nid, ordinal=_card.ord, deck=mw.col.decks.name(_card.did),
                 reps=_card.reps)
    try:
        event["dayCutoff"] = mw.col.sched.day_cutoff
    except Exception:
        pass
    if grade is not None:
        event.update(phase="graded", grade=grade)
    elif _phase == "question":
        following = _prediction()
        if following:
            event["next"] = following
    return event


def _send(client, event):
    if client.bytesToWrite() > 65536:
        client.abort()
    else:
        client.write((json.dumps(event) + "\n").encode())


def _subscribe():
    while _server.hasPendingConnections():
        client = _server.nextPendingConnection()
        _clients.add(client)
        client.disconnected.connect(lambda c=client: _clients.discard(c))
        client.disconnected.connect(client.deleteLater)
        _send(client, _event())


def _broadcast(grade=None):
    if _clients:
        event = _event(grade)
        for client in tuple(_clients):
            _send(client, event)


def _graded(reviewer, card, ease):
    if _card is not None and card.id == _card.id and ease in (1, 2, 3, 4):
        if _live:
            _live.graded(card, ease)
        _broadcast(ease)


def _show(card, phase):
    global _card, _review, _phase
    # Anki redraws the same Card on edits, but creates a new object when
    # presenting it again (even when the same card is the next one due).
    if card is not _card:
        _review = secrets.token_hex(12) if card is not None else None
    _card, _phase = card, phase
    if _live:
        _live.shown(card, phase)
    _broadcast()


def _start():
    global _live
    if __package__:
        from .live_addon import Live
        _live = Live(mw, gui_hooks, QLocalServer)
    gui_hooks.reviewer_did_show_question.append(lambda card: _show(card, "question"))
    gui_hooks.reviewer_did_show_answer.append(lambda card: _show(card, "answer"))
    gui_hooks.reviewer_did_answer_card.append(_graded)
    gui_hooks.reviewer_will_end.append(lambda: _show(None, "idle"))
    gui_hooks.profile_will_close.append(lambda: _show(None, "idle"))
    root = Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "ankiagent"
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = root / "review.sock"
        if path.is_socket():
            QLocalServer.removeServer(str(path))
        _server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        _server.newConnection.connect(_subscribe)
        if not _server.listen(str(path)):
            print("Anki Agent could not start the local reviewer connection:", _server.errorString())
            return
    except OSError as error:
        print("Anki Agent could not start the local reviewer connection:", error)
        return



if sys.platform in ("darwin", "linux"):
    _start()
