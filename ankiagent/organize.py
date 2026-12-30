"""Move a set of notes' cards into another Anki deck, with an undo log.

Search supplies a list of note IDs. The user selects a destination and
reviews the preview before confirming. Each card's original deck is saved
before the move so it can be restored later.

Confirmed changes use the enabled live add-on or the isolated native worker.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from collections import Counter, OrderedDict
from pathlib import Path

from . import desktop_collection as anki
from . import ingest, search
from .settings import data_dir

HISTORY_LIMIT = 50           # move batches kept for undo
MAX_NOTES = 20000            # safety bound on the notes one change acts on
_DECK_NAME_MAX = 250
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_lock = threading.RLock()
PREVIEW_TTL = 600
PREVIEW_LIMIT = 100
_previews: OrderedDict[str, dict] = OrderedDict()


class StalePreview(ValueError):
    """The user must review the selection again before it can be changed."""


class ChangeUncertain(anki.CollectionError):
    """Anki may have applied the write; its recovery record must be retained."""


def refresh_index():
    """Publish a complete snapshot and invalidate previews captured before refresh."""
    with _lock:
        if not ingest.DECK_PATH.is_file():
            raise ValueError("Collection unavailable. Finish syncing and retry.")
        ingest.ensure_built(force=True)
        search.reset_conn()
        from . import semantic
        semantic.attach()
        _previews.clear()


def _collection() -> str:
    return str(Path(ingest.DECK_PATH).expanduser().resolve())


def _check_collection(expected: str | None = None) -> str:
    current = _collection()
    if expected is not None and expected != current:
        raise ValueError("This change belongs to a different collection. Select its profile in Setup first.")
    return current


def _remember_preview(collection: str, selection: dict, snapshot: dict) -> str:
    with _lock:
        now = time.monotonic()
        for key in list(_previews):
            if now - _previews[key]["created"] >= PREVIEW_TTL:
                del _previews[key]
        while len(_previews) >= PREVIEW_LIMIT:
            _previews.popitem(last=False)
        token = uuid.uuid4().hex
        # Copy caller-owned lists, including nested card lists.
        _previews[token] = json.loads(json.dumps({
            "created": now, "collection": collection, "selection": selection, "snapshot": snapshot,
        }))
        return token


def _take_preview(token: str | None, collection: str, selection: dict) -> dict:
    # Called while holding _lock. One attempt consumes the preview, including
    # failed or uncertain writes, so a duplicate click cannot apply it twice.
    preview = _previews.pop(token, None) if isinstance(token, str) else None
    if (not preview or time.monotonic() - preview["created"] >= PREVIEW_TTL
            or preview["collection"] != collection or preview["selection"] != selection):
        raise StalePreview("This preview is missing, expired, or no longer matches. Preview the change again.")
    return preview["snapshot"]


def _require_snapshot(reviewed: dict, current: dict) -> None:
    if reviewed != current:
        raise StalePreview("The cards changed since the preview. Nothing was changed by this request. Preview again.")


def _uncertain(change_id: str, error: Exception) -> None:
    # The original pending record still exists if updating its status fails.
    try:
        _update_entry(change_id, status="uncertain")
    except OSError:
        pass
    raise ChangeUncertain(
        "Anki may have applied some or all of this change. Its recovery record is saved in "
        "Recent changes; check Anki or use Undo there before trying again."
    ) from error


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def clean_deck_name(raw: object) -> str:
    """Normalize a user-typed deck path ("GI", "Step 1 :: GI") or raise ValueError."""
    if not isinstance(raw, str):
        raise ValueError("Choose a deck to move the cards to.")
    name = raw.strip()
    if not name:
        raise ValueError("Choose a deck to move the cards to.")
    if _CONTROL_RE.search(name) or len(name) > _DECK_NAME_MAX:
        raise ValueError("That deck name isn't valid.")
    parts = [p.strip() for p in name.split("::")]
    if any(not p for p in parts):
        raise ValueError("Deck names can't have empty levels (check the '::' separators).")
    return "::".join(parts)


def clean_nids(raw: object, limit: int = MAX_NOTES) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("There are no cards to move.")
    nids = []
    for value in raw:
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError("Card list contained an invalid note id.") from None
        if n > 0:
            nids.append(n)
    nids = sorted(set(nids))
    if not nids:
        raise ValueError("There are no cards to move.")
    if len(nids) > limit:
        raise ValueError(f"That's more than {limit:,} notes. Narrow the search first.")
    return nids


def _outside_index_scope(target: str) -> bool:
    scope = (ingest.DECK_NAME or "").strip()
    return bool(scope) and not (target == scope or target.startswith(scope + "::"))


# ---------------------------------------------------------------------------
# History (undo log)
# ---------------------------------------------------------------------------


def history_path() -> Path:
    return data_dir() / "move_history.json"


def _read_history() -> list[dict]:
    try:
        data = json.loads(history_path().read_text())
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_history(entries: list[dict]) -> None:
    path = history_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix="moves-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            recent_ids = {e["id"] for e in entries[-HISTORY_LIMIT:]}
            json.dump([e for e in entries if e["id"] in recent_ids
                       or e.get("status") in ("pending", "uncertain")], f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _update_entry(move_id: str, **changes) -> None:
    entries = _read_history()
    for e in entries:
        if e.get("id") == move_id:
            e.update(changes)
    _write_history(entries)


def list_moves(limit: int = 10) -> list[dict]:
    """Recent changes (moves, suspends), newest first, without per-card detail."""
    out = []
    entries = [e for e in _read_history() if e.get("collection") == _collection()]
    # Recovery records remain visible even after many subsequent changes.
    recent_ids = {e["id"] for e in entries[-limit:]}
    for e in reversed(entries):
        if e["id"] not in recent_ids and e.get("status") not in ("pending", "uncertain"):
            continue
        action = e.get("action", "move")
        cards = e.get("cards") or []
        out.append({k: e.get(k) for k in ("id", "created", "target", "label", "status")}
                   | {"action": action, "cards": len(cards),
                      "from_decks": sorted({c[2] for c in cards}) if action == "move" else []})
    return out


# ---------------------------------------------------------------------------
# Search-cache sync (so the sidebar and card deck labels reflect the move
# without a full re-index)
# ---------------------------------------------------------------------------


def _sync_cache(decks_by_nid: dict[int, set[str]], updates: dict[int, str]) -> None:
    try:
        con = search.get_conn()
        with con:
            con.executemany("UPDATE card_states SET deck=? WHERE card_id=?",
                            [(name, cid) for cid, name in updates.items()])
            for nid, decks in decks_by_nid.items():
                row = con.execute("SELECT guid FROM notes WHERE nid = ?", (nid,)).fetchone()
                if not row or not decks:
                    continue
                guid = row["guid"]
                current = {r[0] for r in con.execute("SELECT DISTINCT deck FROM card_states WHERE guid=?", (guid,))}
                decks = current or decks
                con.execute("DELETE FROM note_decks WHERE guid = ?", (guid,))
                con.executemany("INSERT OR IGNORE INTO note_decks (guid, deck) VALUES (?, ?)",
                                [(guid, d) for d in decks])
                con.execute("UPDATE notes SET deck = ? WHERE guid = ?", (sorted(decks)[0], guid))
    except Exception:
        # The cache is a convenience; Anki already holds the truth.
        pass


# ---------------------------------------------------------------------------
# Preview / move / undo
# ---------------------------------------------------------------------------


def _plan(collection: str, nids: list[int], target: str, source: str):
    if source and _outside_index_scope(source):
        raise ValueError("Choose a source within the indexed deck.")
    view = anki.snapshot(Path(collection), nids=nids)
    scope = source or ingest.DECK_NAME
    by_note = {}
    to_move = []
    already = 0
    for cid, card in view.cards.items():
        nid, deck = card["nid"], card["from"]
        by_note.setdefault(nid, []).append(cid)
        if deck == target:
            already += 1
        elif not scope or deck == scope or deck.startswith(scope + "::"):
            if card["filtered"]:
                raise ValueError("Empty the filtered deck in Anki before moving these cards.")
            to_move.append((cid, nid, deck))
    _check_collection(collection)
    return view, by_note, to_move, already


def _move_snapshot(view, target, by_note, to_move, already):
    return {"identity": view.identity, "target_exists": target in view.decks,
            "cards": sorted([list(c) for c in to_move]), "already": already,
            "notes": sorted([[nid, sorted(cards)] for nid, cards in by_note.items()])}


def preview_move(nids: list[int], target: str, source: str = "") -> dict:
    """Describe a move without changing anything."""
    target = clean_deck_name(target)
    collection = _check_collection()
    view, by_note, to_move, already = _plan(collection, nids, target, source)
    from_counts = Counter(deck for _, _, deck in to_move)
    target_exists = target in view.decks
    token = _remember_preview(collection, {"action": "move", "nids": sorted(nids), "target": target, "source": source},
                              _move_snapshot(view, target, by_note, to_move, already))
    return {
        "preview_id": token,
        "target": target,
        "target_exists": target_exists,
        "notes": len(by_note),
        "outside_source": sum(map(len, by_note.values())) - len(to_move) - already,
        "missing_notes": len(nids) - len(by_note),
        "cards_to_move": len(to_move),
        "already_in_target": already,
        "from_decks": [{"deck": d, "cards": n} for d, n in from_counts.most_common()],
        "outside_index_scope": _outside_index_scope(target),
        "index_scope": ingest.DECK_NAME or "",
    }


def move_notes(nids: list[int], target: str, *, preview_id: str | None = None, label: str = "", source: str = "") -> dict:
    """Move the selected notes' in-scope cards into `target`, logging originals first."""
    target = clean_deck_name(target)
    with _lock:
        collection = _check_collection()
        reviewed = _take_preview(preview_id, collection,
                                 {"action": "move", "nids": sorted(nids), "target": target, "source": source})
        view, by_note, to_move, already = _plan(collection, nids, target, source)
        _require_snapshot(reviewed, _move_snapshot(view, target, by_note, to_move, already))
        if not to_move:
            return {"id": None, "moved": 0, "already_in_target": already, "target": target}
        move_id = uuid.uuid4().hex[:12]
        involved = {deck for _, _, deck in to_move} | {target}
        entry = {
            "id": move_id, "created": int(time.time()), "target": target,
            "label": str(label)[:200], "status": "pending", "collection": collection,
            # [card id, note id, original deck] — enough to restore exactly.
            "cards": [list(c) for c in to_move],
            "guids": {str(nid): view.cards[cid]["guid"] for cid, nid, _ in to_move},
            "deck_guard": {name: view.deck_ids[name] for name in involved if name in view.deck_ids},
        }
        # Log BEFORE writing so even a crash mid-move can be undone.
        _write_history(_read_history() + [entry])
        actual = {cid: target for cid, _, _ in to_move}
        try:
            # The worker also knows the ID of a newly created target deck.
            guard = anki.apply(view, actual)
            _update_entry(move_id, status="done", deck_guard=guard or entry["deck_guard"])
        except anki.CollectionError:
            _write_history([e for e in _read_history() if e["id"] != move_id])
            raise
        except Exception as error:
            _uncertain(move_id, error)
    _sync_cache({nid: {target} for _, nid, _ in to_move}, actual)
    return {"id": move_id, "moved": len(to_move), "already_in_target": already,
            "notes": len(by_note), "target": target}


def undo_move(move_id: str) -> dict:
    """Return a batch's cards to their original decks.

    Only cards still sitting in the batch's target deck are moved back, so a
    card you have since moved elsewhere by hand is left alone.
    """
    with _lock:
        entry = next((e for e in _read_history() if e.get("id") == move_id), None)
        if entry is None:
            raise ValueError("That move is no longer in the history.")
        if entry.get("status") == "undone":
            raise ValueError("That change was already undone.")
        if not entry.get("collection"):
            raise ValueError("This older change has no saved profile identity and cannot be safely undone here.")
        _check_collection(entry["collection"])
        if entry.get("action") in CARD_ACTIONS:
            return _undo_card_action(entry)
        cards = [(int(c), int(n), str(d)) for c, n, d in entry["cards"]]
        view = anki.snapshot(Path(entry["collection"]), card_ids=[c for c, _, _ in cards])
        guard = entry.get("deck_guard", {})
        updates = {}
        decks_by_nid: dict[int, set[str]] = {}
        for cid, nid, original in cards:
            card = view.cards.get(cid)
            if (not card or card["nid"] != nid or card["filtered"]
                    or entry.get("guids", {}).get(str(nid), card["guid"]) != card["guid"]):
                continue
            if card["from"] == entry["target"]:
                if original not in view.decks:
                    raise ValueError(f"Original deck {original} is missing. Restore it before undoing.")
                if any(name in guard and guard[name] != view.deck_ids.get(name)
                       for name in (original, entry["target"])):
                    raise ValueError("A different deck now uses the same name. Cannot safely undo this move.")
                updates[cid] = original
            decks_by_nid.setdefault(nid, set()).add(updates.get(cid, card["from"]))
        _restore(entry, view, updates)
    _sync_cache(decks_by_nid, updates)
    return {"id": move_id, "restored": len(updates),
            "skipped": len(cards) - len(updates), "decks": sorted(set(updates.values()))}


def _restore(entry, view, updates, **options):
    _check_collection(entry["collection"])
    try:
        if updates:
            anki.apply(view, updates, **options)
        _update_entry(entry["id"], status="undone", undone_at=int(time.time()))
    except anki.CollectionError:
        raise
    except Exception as error:
        _uncertain(entry["id"], error)


# Older desktop versions also recorded suspension changes. Keep undo available.
CARD_ACTIONS = ("suspend", "unsuspend")


def _undo_card_action(entry: dict) -> dict:
    """Reverse a suspend/unsuspend for cards still in the state it left them."""
    cards = [int(c) for c in entry["cards"]]
    view = anki.snapshot(Path(entry["collection"]), card_ids=cards)
    suspended = entry["action"] == "suspend"
    revert = {cid: card["from"] for cid, card in view.cards.items()
              if card["suspended"] == suspended and not card["filtered"]}
    _restore(entry, view, revert, suspension=not suspended)
    return {"id": entry["id"], "restored": len(revert), "skipped": len(cards) - len(revert),
            "decks": [entry.get("target") or ""]}
