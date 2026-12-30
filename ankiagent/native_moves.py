"""Native operations shared by the isolated worker and the optional Anki add-on."""
from __future__ import annotations

from collections import defaultdict
import hashlib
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
        raise ValueError("Collection changed. Pause reviews and preview again.")
    if path.suffix != ".anki2" or path.is_symlink():
        raise ValueError("Expected a native .anki2 collection.")


def check_cards(col, record, side):
    scope = record["scope"]
    names = {d.id: d.name for d in col.decks.all_names_and_ids(include_filtered=False)}
    deck_ids, flags = {}, {}
    for move in record["moves"]:
        card = col.get_card(move["card_id"])
        name = move[side]
        suspended = record.get("suspension", move["suspended"]) if side == "to" else move["suspended"]
        if (scope and name != scope and not name.startswith(scope + "::")
                or names.get(card.did) != name or card.odid or card.nid != move["nid"]
                or col.get_note(card.nid).guid != move["guid"]
                or (card.queue == -1) != suspended):
            raise ValueError("A card changed or is filtered/outside scope. Preview again.")
        deck_ids[name] = card.did
        flags[card.id] = card.user_flag()
    return deck_ids, flags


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


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def chunks(items):
    ids = sorted(map(int, items))
    for i in range(0, len(ids), 500):
        yield ",".join(map(str, ids[i : i + 500]))


def schedule(col, ids):
    # Ignore mod/usn and the three independently editable card attributes. Check every other column.
    cards, reviews = {}, []
    for part in chunks(ids):
        for row in col.db.all(
            "select id,nid,ord,type,due,ivl,factor,reps,lapses,left,odue,odid,"
            "flags & ~7,data,queue from cards where id in (" + part + ") order by id"
        ):
            cards[row[0]] = row[1:]
        reviews.extend(col.db.all("select * from revlog where cid in (" + part + ") order by id"))
    return cards, digest(reviews)


def fsrs_settings(col, did):
    """Compare the FSRS model and retention, including the per-deck override."""
    preset = col.decks.config_dict_for_deck_id(did)
    # Deck overrides use whole percentages, presets use fractions.
    override = col.decks.get(did).get("desiredRetention")
    retention = preset.get("desiredRetention") if override is None else override / 100
    params = preset.get("fsrsParams6") or preset.get("fsrsParams5") or preset.get("fsrsWeights")
    return params, retention, preset.get("sm2Retention"), preset.get("ignoreRevlogsBeforeDate") or ""


def move_cards(col, ids, did, checkpoint):
    """Keep compatible memory states. Let Anki invalidate the others for recomputation."""
    settings = {did: fsrs_settings(col, did)}
    preserve, native, resets = [], [], set()
    for cid in ids:
        card = col.get_card(cid)
        if card.odid:
            raise ValueError("Cannot move a filtered card.")
        if card.memory_state is not None:
            if card.did not in settings:
                settings[card.did] = fsrs_settings(col, card.did)
            if settings[card.did] == settings[did]:
                card.did = did
                preserve.append(card)
                continue
            resets.add(cid)
        native.append(cid)
    if preserve:
        col.update_cards(preserve)
        checkpoint()
    if native:
        col.set_deck(native, did)
        checkpoint()
    return resets


def memory_cleared(old, new):
    # set_deck drops the cached state, leaving original position, last review,
    # custom data and all other non-FSRS keys intact.
    source, target = json.loads(old or "{}"), json.loads(new or "{}")
    if not isinstance(source, dict) or not isinstance(target, dict):
        return False
    keys = {"s", "d", "dr", "decay"}
    return {"s", "d"} <= source.keys() and target == {k: v for k, v in source.items() if k not in keys}


def verify_schedule(col, before, resets=(), toggled=()):
    actual = schedule(col, before[0])
    if before[1] != actual[1]:
        raise ValueError("Review history changed.")
    for cid, old in before[0].items():
        new = actual[0][cid]
        if old[:-2] != new[:-2] or (old[-1] != new[-1] and cid not in toggled):
            raise ValueError("Unexpected scheduling change.")
        if old[-2] != new[-2] and not (cid in resets and memory_cleared(old[-2], new[-2])):
            raise ValueError("Unexpected scheduling change in card data.")
    return digest(actual)


def apply(col, path, record):
    sources, flags = check_cards(col, record, "from")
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
    before = schedule(col, [m["card_id"] for m in record["moves"]])
    resets = set()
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
            resets.update(move_cards(col, ids, did, lambda: col.merge_undo_entries(anchor)))
        destinations, actual_flags = check_cards(col, record, "to")
        if actual_flags != flags:
            raise ValueError("Card flags changed during the move.")
        verify_schedule(col, before, resets, before[0] if "suspension" in record else ())
        record["deck_guard"] = sources | destinations
    except Exception as exc:
        # The isolated worker or the serialized Anki operation owns this batch.
        # Never undo anything prior to the custom marker.
        try:
            if col.undo_status().last_step != anchor:
                col.merge_undo_entries(anchor)
            if col.undo_status().last_step != anchor:
                raise ValueError("Undo marker changed.")
            col.undo()
            if check_cards(col, record, "from") != (sources, flags):
                raise ValueError("Original decks or flags were not restored.")
            verify_schedule(col, before)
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
