"""Bundled as __init__.py in the optional Anki Agent reviewer add-on."""
import json
from pathlib import Path
import secrets
import sys

from aqt import gui_hooks, mw
from aqt.qt import QLocalServer

# A one-way local subscription. No HTTP port, commands, model credentials,
# card text or review history. Never wait for Desktop on Anki's GUI thread.
_server = QLocalServer()
_clients = set()
_card = None
_review = None
_phase = "idle"


def _send(client):
    event = {"phase": _phase}
    if _card is not None:
        event.update(review=_review, collection=mw.pm.collectionPath(),
                     cid=_card.id, nid=_card.nid, ordinal=_card.ord,
                     deck=mw.col.decks.name(_card.did))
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
        _send(client)


def _show(card, phase):
    global _card, _review, _phase
    # Anki redraws the same Card on edits, but creates a new object when
    # presenting it again (even when the same card is the next one due).
    if card is not _card:
        _review = secrets.token_hex(12) if card is not None else None
    _card, _phase = card, phase
    for client in tuple(_clients):
        _send(client)


def _start():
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
    gui_hooks.reviewer_did_show_question.append(lambda card: _show(card, "question"))
    gui_hooks.reviewer_did_show_answer.append(lambda card: _show(card, "answer"))
    gui_hooks.reviewer_will_end.append(lambda: _show(None, "idle"))
    gui_hooks.profile_will_close.append(lambda: _show(None, "idle"))


if sys.platform in ("darwin", "linux"):
    _start()
