"""Read Desktop previews locally and delegate confirmed changes to native Anki."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess
import tempfile

from .anki_runtime import WORKER, native_runtime
from .collection_source import read_collection
from .settings import data_dir
from .live import apply_record


class CollectionError(RuntimeError):
    """The collection is unavailable or the change was verifiably rejected."""


@dataclass
class Snapshot:
    path: Path
    identity: list
    decks: set[str]
    cards: dict[int, dict]
    deck_ids: dict[str, int] = field(default_factory=dict)


def runtime() -> str:
    try:
        return native_runtime(None)
    except ValueError as exc:
        raise CollectionError(str(exc)) from exc


def snapshot(path: Path, *, nids=None, card_ids=None) -> Snapshot:
    path = path.expanduser().resolve()
    if path.name != "collection.anki2" or not path.is_file():
        raise CollectionError("Select a local collection.anki2 in Setup to move or restore cards.")
    column, ids = ("c.nid", nids) if nids is not None else ("c.id", card_ids or [])
    cards = {}
    try:
        with read_collection(path, live=True) as (con, decks, identity):
            for start in range(0, len(ids), 500):
                chunk = ids[start:start+500]
                marks = ",".join("?" for _ in chunk)
                rows = con.execute(f"""SELECT c.id,c.nid,n.guid,c.did,c.queue,c.odid
                    FROM cards c JOIN notes n ON n.id=c.nid WHERE {column} IN ({marks})""", chunk)
                for cid, nid, guid, did, queue, odid in rows:
                    if did not in decks:
                        raise CollectionError("Missing deck. Finish syncing and try again.")
                    cards[cid] = {"card_id": cid, "nid": nid, "guid": guid, "from": decks[did],
                                  "suspended": queue == -1, "filtered": bool(odid)}
        return Snapshot(path, identity, set(decks.values()), cards, {name: did for did, name in decks.items()})
    except (ValueError, OSError) as exc:
        raise CollectionError(str(exc)) from exc


def apply(view: Snapshot, destinations: dict[int, str], *, suspension=None) -> dict[str, int]:
    if not destinations:
        return {}
    record = {"collection": str(view.path), "scope": "", "identity": view.identity,
              "moves": [dict(view.cards[cid], to=name) for cid, name in destinations.items()],
              "new_decks": sorted(set(destinations.values()) - view.decks), "status": "pending"}
    if suspension is not None:
        record["suspension"] = suspension
    root = data_dir() / "desktop-changes"
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = Path(tempfile.mkdtemp(dir=root)) / "record.json"
        path.write_text(json.dumps(record), encoding="utf-8")
    except OSError as exc:
        raise CollectionError(f"Could not prepare the backup. {exc}") from exc
    try:
        if not apply_record(path, record):
            subprocess.run([runtime(), "-I", str(WORKER), str(path)], capture_output=True, timeout=180)
    except ValueError as exc:
        status = json.loads(path.read_text())["status"]
        if status in ("rejected", "rolled_back") or (status == "pending" and "UNCERTAIN" not in str(exc)):
            raise CollectionError(str(exc)) from exc
        raise RuntimeError("Unverified live change. Check recent changes.") from exc
    except OSError as exc:
        raise CollectionError(f"Could not prepare the backup or start Anki. {exc}") from exc
    # Timeouts, unreadable responses and unfinished records must retain recovery history.
    saved = json.loads(path.read_text(encoding="utf-8"))
    if saved["status"] in ("rejected", "rolled_back"):
        raise CollectionError(saved["error"])
    if saved["status"] != "applied":
        raise RuntimeError("Unverified native change.")
    return saved.get("deck_guard", {})
