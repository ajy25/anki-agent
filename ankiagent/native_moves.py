"""Run only in a separate, isolated Anki Python process. No MCP or desktop imports."""
from __future__ import annotations

from collections import defaultdict
import json
import os
from pathlib import Path
import sys
import zipfile

from anki.collection import Collection


def save(path, record, status, error=None):
    record["status"] = status
    if error:
        record["error"] = error
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as stream:
        json.dump(record, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def check_source(record):
    path = Path(record["collection"])
    stat = path.stat()
    signature = {"database": [stat.st_mtime_ns, stat.st_size]}
    wal = Path(str(path) + "-wal")
    if wal.exists():
        info = wal.stat()
        if info.st_size:
            signature["-wal"] = [info.st_mtime_ns, info.st_size]
    if [stat.st_dev, stat.st_ino, signature] != record["identity"]:
        raise ValueError("Collection changed. Quit Anki, then preview again.")
    if path.suffix != ".anki2" or path.is_symlink():
        raise ValueError("Expected a native .anki2 collection.")


def check_cards(col, record, side):
    scope = record["scope"]
    names = {d.id: d.name for d in col.decks.all_names_and_ids(include_filtered=False)}
    for move in record["moves"]:
        card = col.get_card(move["card_id"])
        name = move[side]
        suspended = record.get("suspension", move["suspended"]) if side == "to" else move["suspended"]
        if (scope and name != scope and not name.startswith(scope + "::")
                or names.get(card.did) != name or card.odid or card.nid != move["nid"]
                or col.get_note(card.nid).guid != move["guid"]
                or (card.queue == -1) != suspended):
            raise ValueError("A card changed or is filtered/outside scope. Preview again.")


def verified_backup(col, folder):
    created = col.create_backup(backup_folder=str(folder), force=True, wait_for_completion=True)
    backups = list(folder.glob("*.colpkg"))
    if not created or len(backups) != 1:
        raise ValueError("Anki could not create the required collection backup.")
    backup = backups[0]
    with zipfile.ZipFile(backup) as archive:
        if archive.testzip() is not None or not any(
            entry.filename.startswith("collection.anki") and entry.file_size > 0 for entry in archive.infolist()
        ):
            raise ValueError("Collection backup verification failed.")
    return backup


def apply(col, path, record):
    check_cards(col, record, "from")
    batches = defaultdict(list)
    for move in record["moves"]:
        batches[move["to"]].append(move["card_id"])
    scope = record["scope"]
    for name in batches:
        if scope and name != scope and not name.startswith(scope + "::"):
            raise ValueError("Destination is outside the configured scope.")
        deck = col.decks.by_name(name)
        if deck and (deck["dyn"] or deck["name"] != name):
            raise ValueError("Invalid or filtered destination. Select a normal deck.")
        if (deck is None) != (name in record["new_decks"]):
            raise ValueError("Destination changed. Preview again.")
    verified_backup(col, path.parent)
    save(path, record, "in_progress")
    anchor = col.add_custom_undo_entry("AnkiAgent deck moves")
    try:
        for name, ids in batches.items():
            if "suspension" in record:
                change = col.sched.suspend_cards if record["suspension"] else col.sched.unsuspend_cards
                change(ids)
                col.merge_undo_entries(anchor)
                continue
            did = col.decks.id_for_name(name)
            if did is None:
                did = col.decks.add_normal_deck_with_name(name).id
                col.merge_undo_entries(anchor)
            if col.decks.get(did)["name"] != name:
                raise ValueError("Anki normalized the destination name. Choose another name.")
            col.set_deck(ids, did)
            col.merge_undo_entries(anchor)
        check_cards(col, record, "to")
    except Exception as exc:
        # All actions in this fresh process belong to this batch. Never undo
        # anything prior to the custom marker.
        try:
            if col.undo_status().last_step != anchor:
                col.merge_undo_entries(anchor)
            col.undo()
            check_cards(col, record, "from")
        except Exception:
            save(path, record, "uncertain", "Rollback could not be verified. Check the backup before retrying.")
        else:
            save(path, record, "rolled_back", f"Move failed and original card placement was verified. {exc}")
        raise


def main(path):
    record = json.loads(path.read_text(encoding="utf-8"))
    if record["status"] != "pending":
        raise ValueError("Already processed.")
    try:
        check_source(record)
        try:
            col = Collection(record["collection"])
        except Exception as exc:
            raise ValueError("Could not open the collection exclusively. Quit Anki, check the runtime and preview again.") from exc
        try:
            apply(col, path, record)
        finally:
            col.close()
        save(path, record, "applied")
    except Exception as exc:
        if record["status"] == "pending":
            save(path, record, "rejected", str(exc))
        elif record["status"] == "in_progress":
            save(path, record, "uncertain", "Check card placement and the backup before retrying.")
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.exit(0)
    sys.exit(main(Path(sys.argv[1])))
