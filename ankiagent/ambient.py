"""Read the optional reviewer's local events and match them to the Tutor index."""
from __future__ import annotations

import json
from pathlib import Path
import re
import select
import socket
import sys
from .addon_package import ADDON_NAME, ADDON_ID, ANKIWEB_PACKAGE, addon_package

from . import ingest, search
from .collection_source import inside
from .parse import html_to_text, _map_fields


def _card_text(row) -> str:
    front, back = row["front"], row["back"]
    fields = json.loads(row["fields_html"])
    raw, _, _ = _map_fields(dict(enumerate(fields)), list(fields.values()))
    # A note may test several different facts. Identify only the blanks on
    # this card, omitting optional hints and leaving the full sentence intact.
    cloze = re.compile(r"\{\{c%d::(.*?)(?:::.*?)?\}\}" % (row["ordinal"] + 1), re.S)
    answers = [html_to_text(value) for value in cloze.findall(raw)]
    focus = ", ".join(filter(None, answers))
    if focus:
        front = f"{front}\n\nCloze answer: {focus}"
    return "\n\n".join(filter(None, (front, back))).strip()


def _indexed_card(cid, deck):
    row = search.get_conn().execute("""
        SELECT c.ordinal, c.deck, n.nid, n.front, n.back, n.fields_html, n.guid
        FROM card_states c JOIN notes n ON n.guid=c.guid
        WHERE c.card_id=?
    """, (cid,)).fetchone()
    if row and inside(row["deck"], deck) and inside(row["deck"], ingest.DECK_NAME or ""):
        return row
    return None


def review_note(cid, deck: str, text: str):
    """Only seed a citation for a first turn matching that indexed card."""
    if not isinstance(cid, str) or not cid.isdecimal() or len(cid) > 19:
        return None
    row = _indexed_card(cid, deck)
    if not row or _card_text(row) != text:
        return None
    return search.get_note(row["guid"])


def _review_card(event, deck):
    if not inside(event["deck"], ingest.DECK_NAME or "") or not inside(event["deck"], deck):
        return {"phase": "outside"}
    row = _indexed_card(event["cid"], deck)
    if not row or row["nid"] != event["nid"] or row["ordinal"] != event["ordinal"]:
        return {"phase": "missing"}
    card = {"cardId": str(event["cid"])}
    if type(event.get("reps")) is int:
        card["reps"] = event["reps"]
    if event.get("phase") == "graded":
        return card
    card["text"] = _card_text(row)
    if not card["text"]:
        return {"phase": "empty"}
    return card


def review_event(event: dict, deck: str, *, lookahead=True) -> dict:
    phase = event["phase"]
    if phase == "idle":
        return {"phase": "idle"}
    if phase not in ("question", "answer", "graded") or not event["review"]:
        raise ValueError("Unexpected reviewer event")
    if Path(event["collection"]).resolve() != ingest.DECK_PATH.resolve():
        return {"phase": "profile"}
    card = _review_card(event, deck)
    if "phase" in card:
        return card
    card.update(phase=phase, review=event["review"])
    if type(event.get("dayCutoff")) is int:
        card["dayCutoff"] = event["dayCutoff"]
    if phase == "graded":
        if type(event.get("grade")) is not int or event["grade"] not in (1, 2, 3, 4):
            raise ValueError("Unexpected grade")
        card["grade"] = event["grade"]
    if lookahead and phase == "question" and isinstance(event.get("next"), dict):
        # A bad prediction must not block the current card.
        try:
            candidate = _review_card(event["next"], deck)
            if candidate.get("text") and candidate["cardId"] != card["cardId"]:
                card["next"] = candidate
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            pass
    return card


def _events(connection):
    pending = b""
    while True:
        if not select.select([connection], [], [], 1)[0]:
            yield None  # Also detects a browser that closed during a long review.
            continue
        chunk = connection.recv(8192)
        if not chunk:
            return
        pending += chunk
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            yield json.loads(line)
        if len(pending) > 65536:
            raise ValueError("Invalid reviewer message")


def _review_socket():
    root = Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache")
    return str(root / "ankiagent" / "review.sock")


def _supported():
    return sys.platform in ("darwin", "linux") and ingest.DECK_PATH.name == "collection.anki2"


def _addon_folders(root):
    yield root / ADDON_ID
    # AnkiWeb uses a numeric folder but keeps the bundled manifest.
    for path in root.glob("[0-9]*/manifest.json"):
        try:
            manifest = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and manifest.get("package") == ANKIWEB_PACKAGE:
            yield path.parent


def setup_status() -> str:
    """Check the add-on without opening a Tutor session or looking up a card."""
    if not _supported():
        return "unsupported"
    if not search.get_conn().execute("SELECT 1 FROM card_states LIMIT 1").fetchone():
        return "no_cards"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(1)
            connection.connect(_review_socket())
            # A socket file can survive a crash. Verify Anki's initial greeting
            # and return only the connection state, even during a live review.
            with connection.makefile("rb") as stream:
                event = json.loads(stream.readline(65536))
            if isinstance(event, dict) and event.get("phase") in ("idle", "question", "answer"):
                return {4: "connected", 3: "ambient_only"}.get(event.get("protocol"), "legacy")
    except (OSError, ValueError):
        pass
    # A working connection takes precedence over an old, disabled file install.
    root = ingest.DECK_PATH.parent.parent / "addons21"
    status = "missing"
    for addon in _addon_folders(root):
        if not (addon / "__init__.py").is_file():
            continue
        try:
            meta = json.loads((addon / "meta.json").read_text())
            if isinstance(meta, dict) and meta.get("disabled"):
                status = "disabled"
                continue
        except (OSError, ValueError):
            pass
        return "installed"
    return status


def review_stream(deck: str, ready=None, *, lookahead=True):
    """EventSource reconnects after Anki restarts. Never replay a stored card."""
    yield "retry: 2000\n\n"
    if not _supported():
        yield 'data: {"phase":"unsupported"}\n\n'
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(2)
            connection.connect(_review_socket())
            for event in _events(connection):
                if ready and not ready():
                    yield 'data: {"phase":"setup"}\n\n'
                    return
                if event is None:
                    yield ": keepalive\n\n"
                else:
                    yield f"data: {json.dumps(review_event(event, deck, lookahead=lookahead))}\n\n"
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        pass
    yield 'data: {"phase":"disconnected"}\n\n'
