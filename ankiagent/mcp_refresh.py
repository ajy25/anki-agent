"""Refresh a previously current MCP cache after a verified card-only operation.

Only the disposable staging index is modified. Fall back to the normal rebuild
when the source, cache, schema, scope or type of change is not as expected.
"""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from .ingest import SCHEMA_VERSION
from .mcp_collection import read_source, fingerprint


def refresh_cards(service, record):
    inverse = (record.get("inverse") or {}).get("plan", {})
    if set(inverse) != {"cards"} or record.get("created_note_ids"):
        return False
    cache = service.db_path
    source = service.collection_path
    if not cache.is_file() or cache.is_symlink() or cache.samefile(source):
        return False
    with service._lock, tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
        target = Path(tmp) / "index.db"
        with closing(sqlite3.connect(target)) as stage:
            with closing(sqlite3.connect(cache.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                meta = dict(old.execute("SELECT key,value FROM meta"))
                if (
                    meta.get("schema_version") != SCHEMA_VERSION
                    or meta.get("deck_path") != str(source)
                    or meta.get("deck_name") != (service.deck_scope or "")
                    or json.loads(meta.get("source_signature", "{}")) != record["identity"][2]
                    or meta.get("card_states_available") != "1"
                ):
                    return False
                old.backup(stage)
            targets = {int(cid) for cid in inverse["cards"]}
            touched = set()
            with read_source(service) as (con, decks, stamp):
                if stamp != record.get("after_identity"):
                    return False
                # A native open may also unbury other cards at rollover.
                rows = con.execute(
                    "SELECT c.id,n.guid,c.did,c.queue,c.type,c.reps,c.lapses,c.ivl "
                    "FROM cards c JOIN notes n ON c.nid=n.id"
                )
                previous = {
                    r[0]: r[1:]
                    for r in stage.execute(
                        "SELECT card_id,guid,deck,queue,type,reviews,lapses,interval_days FROM card_states"
                    )
                }
                for cid, guid, did, *values in rows:
                    if did not in decks:
                        continue
                    before = previous.pop(cid, None)
                    if not before or before[0] != guid:
                        return False
                    targets.discard(cid)
                    if before[1:] != (decks[did], *values):
                        stage.execute(
                            "UPDATE card_states SET deck=?,queue=?,type=?,reviews=?,lapses=?,interval_days=? "
                            "WHERE card_id=?",
                            (decks[did], *values, cid),
                        )
                        if before[1] != decks[did]:
                            touched.add(guid)
                if previous or targets:
                    return False
                for guid in touched:
                    stage.execute("DELETE FROM note_decks WHERE guid=?", (guid,))
                    stage.execute(
                        "INSERT INTO note_decks SELECT DISTINCT guid,deck FROM card_states WHERE guid=?",
                        (guid,),
                    )
                    stage.execute(
                        "UPDATE notes SET deck=(SELECT min(deck) FROM note_decks WHERE guid=?) WHERE guid=?",
                        (guid, guid),
                    )
                if touched:
                    stage.execute("DELETE FROM decks")
                    stage.execute("INSERT INTO decks SELECT deck,count(*) FROM note_decks GROUP BY deck")
                stage.executemany(
                    "UPDATE meta SET value=? WHERE key=?",
                    [
                        (json.dumps(stamp[2]), "source_signature"),
                        (str(source.stat().st_mtime), "deck_mtime"),
                        (datetime.now(timezone.utc).isoformat(), "snapshot_at"),
                    ],
                )
                stage.commit()
        if fingerprint(source) != stamp:
            return False
        target.chmod(0o600)
        os.replace(target, cache)
        return True
