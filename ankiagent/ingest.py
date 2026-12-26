"""Build the SQLite + FTS5 index for the Anki deck.

Run directly: `python ingest.py [--force]`.

Startup reuses a matching index and refreshes review-only changes in place.
An explicit rebuild always replaces the full index.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
import sqlite3
import sys
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from .parse import anki_rows, html_to_text, iter_deck_notes, looks_like_anki_collection, read_collection


load_dotenv()

# Project root is the parent of this package; cache/ lives alongside the code,
# not inside the package directory.
ROOT = Path(__file__).resolve().parents[1]


def _resolve_deck_path() -> Path:
    """Deck source from DECK_PATH in .env (`~` and $VARS expanded).

    DECK_PATH may point at a live Anki collection (collection.anki2) or a TSV
    export. It is required — there is no bundled fallback.
    """
    raw = os.environ.get("DECK_PATH", "").strip()
    if not raw:
        raise RuntimeError(
            "DECK_PATH is not set. Add it to .env, e.g.\n"
            "  DECK_PATH=~/Library/Application Support/Anki2/<profile>/collection.anki2"
        )
    return Path(os.path.expandvars(os.path.expanduser(raw)))


DECK_PATH = _resolve_deck_path()
# Which deck to index from a live collection (Anki sidebar name, `::` between
# levels). Selects that deck and all subdecks. Empty = index the whole
# collection. Ignored for TSV exports.
DECK_NAME = os.environ.get("DECK_NAME", "").strip() or None
CACHE_DIR = Path(os.environ.get("ANKIAGENT_CACHE_DIR") or ROOT / "cache").expanduser()
DB_PATH = CACHE_DIR / "anki.db"

# Bump when the schema or stored HTML changes so existing caches rebuild.
SCHEMA_VERSION = "7"  # Include review intervals for snapshot maturity statistics.


SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS notes (
    guid       TEXT PRIMARY KEY,
    front      TEXT NOT NULL,
    back       TEXT NOT NULL,
    front_html TEXT NOT NULL,
    back_html  TEXT NOT NULL,
    extras     TEXT NOT NULL,   -- JSON array of sanitized extra-field HTML
    tags_raw   TEXT NOT NULL,
    deck       TEXT NOT NULL DEFAULT '',  -- primary (first) deck path, for display
    nid        INTEGER NOT NULL DEFAULT 0, -- Anki note id (notes.id), searchable as nid:
    fields_html TEXT NOT NULL DEFAULT '{}'
);

CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    guid UNINDEXED,
    front,
    back,
    tags,
    extras,
    tokenize = "porter unicode61 remove_diacritics 2"
);

CREATE TABLE IF NOT EXISTS tags (
    tag   TEXT PRIMARY KEY,
    count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS note_tags (
    guid TEXT NOT NULL,
    tag  TEXT NOT NULL,
    PRIMARY KEY (guid, tag)
);

CREATE INDEX IF NOT EXISTS idx_note_tags_tag ON note_tags(tag);

-- Deck membership: one row per (note, deck path) since a note can span decks.
CREATE TABLE IF NOT EXISTS note_decks (
    guid TEXT NOT NULL,
    deck TEXT NOT NULL,
    PRIMARY KEY (guid, deck)
);

CREATE INDEX IF NOT EXISTS idx_note_decks_deck ON note_decks(deck);

CREATE TABLE IF NOT EXISTS card_states (
    card_id INTEGER PRIMARY KEY,
    guid TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    deck TEXT NOT NULL,
    queue INTEGER NOT NULL,
    type INTEGER NOT NULL,
    reviews INTEGER NOT NULL,
    lapses INTEGER NOT NULL,
    interval_days INTEGER
);
CREATE INDEX IF NOT EXISTS idx_card_states_guid ON card_states(guid);

-- Per-deck note counts (exact path) for the sidebar deck tree.
CREATE TABLE IF NOT EXISTS decks (
    deck  TEXT PRIMARY KEY,
    count INTEGER NOT NULL
);
"""


def source_signature(path: Path) -> dict:
    """Detect both checkpointed changes and writes still in Anki's WAL."""
    signature = {}
    for suffix in ("", "-wal"):
        candidate = Path(str(path) + suffix)
        try:
            stat = candidate.stat()
        except FileNotFoundError:
            continue
        if suffix and stat.st_size == 0:
            continue
        signature[suffix or "database"] = [stat.st_mtime_ns, stat.st_size]
    return signature


def _matches_scope(meta: dict, deck_path: Path, deck_name: str | None) -> bool:
    return (meta.get("schema_version") == SCHEMA_VERSION
            and meta.get("deck_path") == str(deck_path)
            and (meta.get("deck_name") or "") == (deck_name or ""))


def needs_rebuild(
    db_path: Path, deck_path: Path, deck_name: str | None = DECK_NAME
) -> bool:
    if not db_path.exists():
        return True
    try:
        deck_mtime = deck_path.stat().st_mtime
    except FileNotFoundError:
        return False
    db_mtime = db_path.stat().st_mtime
    if deck_mtime > db_mtime:
        return True
    try:
        with closing(sqlite3.connect(db_path)) as con:
            (count,) = con.execute("SELECT COUNT(*) FROM notes").fetchone()
            if count == 0:
                return True
            meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    except sqlite3.DatabaseError:
        return True
    return (not _matches_scope(meta, deck_path, deck_name)
            or json.loads(meta.get("source_signature") or "{}") != source_signature(deck_path))


def _refresh_reviews(db_path: Path, deck_path: Path, deck_name: str | None) -> bool:
    """Update only scheduling data if the scoped notes and card identities still match."""
    if not db_path.is_file() or not looks_like_anki_collection(deck_path):
        return False
    with closing(sqlite3.connect(db_path)) as cache, cache:
        cache.execute("BEGIN IMMEDIATE")
        meta = dict(cache.execute("SELECT key, value FROM meta"))
        if not _matches_scope(meta, deck_path, deck_name) or meta.get("card_states_available") != "1":
            return False

        with closing(read_collection(deck_path)) as source:
            # One read transaction includes pending WAL entries. Record the signature
            # before reading so a concurrent Anki write still shows as a later change.
            signature = source_signature(deck_path)
            snapshot_at = datetime.now(timezone.utc).isoformat()
            source.execute("BEGIN")
            data = anki_rows(source, deck_name)
            if not data.states_available:
                return False
            cards = {row[0]: row[1:] for row in cache.execute(
                "SELECT card_id, guid, ordinal, deck, queue, type, reviews, lapses, interval_days "
                "FROM card_states"
            )}
            changes = []
            for card in data.cards:
                previous = cards.pop(card["id"], None)
                identity = (card["guid"], card["ord"], data.decks.get(card["did"], ""))
                if not previous or previous[:3] != identity:
                    return False
                state = (card["queue"], card["type"], card["reps"], card["lapses"], card["ivl"])
                if previous[3:] != state:
                    changes.append((*state, card["id"]))
            if cards or not data.matches_notes(cache):
                return False

        # Publish the review changes and their timestamp together, after all checks.
        cache.executemany(
            "UPDATE card_states SET queue=?, type=?, reviews=?, lapses=?, interval_days=? WHERE card_id=?",
            changes,
        )
        cache.executemany("UPDATE meta SET value=? WHERE key=?", [
            (json.dumps(signature), "source_signature"),
            (str(signature["database"][0] / 1e9), "deck_mtime"),
            (snapshot_at, "snapshot_at"),
        ])
    return True


def build(
    deck_path: Path = DECK_PATH,
    db_path: Path = DB_PATH,
    deck_name: str | None = DECK_NAME,
) -> dict:
    if not deck_path.exists():
        raise FileNotFoundError(f"Deck file not found: {deck_path}")
    signature = source_signature(deck_path)
    snapshot_at = datetime.now(timezone.utc).isoformat()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="anki-index-", suffix=".db", dir=db_path.parent)
    os.close(fd)
    staging = Path(temporary)

    start = time.perf_counter()
    con = sqlite3.connect(staging)
    try:
        con.executescript(SCHEMA)
        cur = con.cursor()

        notes_batch: list[tuple] = []
        fts_batch: list[tuple] = []
        ntag_batch: list[tuple] = []
        ndeck_batch: list[tuple] = []
        card_batch: list[tuple] = []
        states_available = True
        tag_counts: dict[str, int] = {}
        deck_counts: dict[str, int] = {}

        BATCH = 1000
        n_notes = 0

        def flush():
            nonlocal notes_batch, fts_batch, ntag_batch, ndeck_batch, card_batch
            if notes_batch:
                cur.executemany(
                    "INSERT OR REPLACE INTO notes "
                    "(guid, front, back, front_html, back_html, extras, tags_raw, deck, nid, fields_html) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    notes_batch,
                )
                cur.executemany(
                    "INSERT INTO notes_fts (guid, front, back, tags, extras) VALUES (?, ?, ?, ?, ?)",
                    fts_batch,
                )
                if ntag_batch:
                    cur.executemany(
                        "INSERT OR IGNORE INTO note_tags (guid, tag) VALUES (?, ?)",
                        ntag_batch,
                    )
                if ndeck_batch:
                    cur.executemany(
                        "INSERT OR IGNORE INTO note_decks (guid, deck) VALUES (?, ?)",
                        ndeck_batch,
                    )
                if card_batch:
                    cur.executemany("INSERT INTO card_states "
                                    "(card_id,guid,ordinal,deck,queue,type,reviews,lapses,interval_days) "
                                    "VALUES (?,?,?,?,?,?,?,?,?)", card_batch)
                notes_batch = []
                fts_batch = []
                ntag_batch = []
                ndeck_batch = []
                card_batch = []

        for note in iter_deck_notes(deck_path, deck_name=deck_name):
            states_available = states_available and note.cards is not None
            for card in note.cards or []:
                card_batch.append((card["card_id"], note.guid, card["ordinal"], card["deck"],
                                   card["queue"], card["type"], card["reviews"], card["lapses"],
                                   card.get("interval_days")))
            primary_deck = note.decks[0] if note.decks else ""
            notes_batch.append((*note.to_row(), primary_deck, note.nid,
                                json.dumps(note.fields_html, ensure_ascii=False)))
            fts_batch.append((note.guid, note.front, note.back, " ".join(note.tags),
                              " ".join(html_to_text(x) for x in note.extras_html)))
            for t in note.tags:
                ntag_batch.append((note.guid, t))
                tag_counts[t] = tag_counts.get(t, 0) + 1
            for d in note.decks:
                ndeck_batch.append((note.guid, d))
                deck_counts[d] = deck_counts.get(d, 0) + 1
            n_notes += 1
            if n_notes % BATCH == 0:
                flush()
        flush()

        cur.executemany(
            "INSERT OR REPLACE INTO tags (tag, count) VALUES (?, ?)",
            tag_counts.items(),
        )
        cur.executemany(
            "INSERT OR REPLACE INTO decks (deck, count) VALUES (?, ?)",
            deck_counts.items(),
        )

        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("schema_version", SCHEMA_VERSION),
        )
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("deck_path", str(deck_path)),
        )
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("deck_name", deck_name or ""),
        )
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("deck_mtime", str(deck_path.stat().st_mtime)),
        )
        cur.execute("INSERT OR REPLACE INTO meta (key,value) VALUES (?,?)",
                    ("source_signature", json.dumps(signature)))
        cur.executemany("INSERT OR REPLACE INTO meta (key,value) VALUES (?,?)", [
            ("snapshot_at", snapshot_at),
            ("card_states_available", "1" if states_available and n_notes else "0"),
        ])
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("note_count", str(n_notes)),
        )
        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("tag_count", str(len(tag_counts))),
        )

        con.commit()
        # Publish one complete file; a failed rebuild leaves the previous index.
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("PRAGMA journal_mode=DELETE")
    except Exception:
        con.close()
        staging.unlink(missing_ok=True)
        raise
    finally:
        con.close()
        for suffix in ("-wal", "-shm"):
            Path(str(staging) + suffix).unlink(missing_ok=True)
    os.replace(staging, db_path)

    elapsed = time.perf_counter() - start
    return {
        "notes": n_notes,
        "tags": len(tag_counts),
        "seconds": round(elapsed, 2),
        "db_size_bytes": db_path.stat().st_size,
    }


def ensure_built(force: bool = False) -> dict | None:
    """Build only if needed. Returns build stats or None if cache was reused."""
    if not force:
        if not needs_rebuild(DB_PATH, DECK_PATH, DECK_NAME):
            return None
        try:
            if _refresh_reviews(DB_PATH, DECK_PATH, DECK_NAME):
                return None
        except sqlite3.DatabaseError:
            # A damaged or older cache can still be replaced by a fresh build.
            pass
    return build(deck_path=DECK_PATH, db_path=DB_PATH, deck_name=DECK_NAME)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the Anki SQLite/FTS5 index.")
    ap.add_argument("--force", action="store_true", help="Rebuild even if up-to-date.")
    args = ap.parse_args()

    if not args.force and not needs_rebuild(DB_PATH, DECK_PATH):
        print(f"Index up-to-date at {DB_PATH}")
        return 0

    scope = f" (deck: {DECK_NAME})" if DECK_NAME else " (whole collection)"
    print(f"Building index from {DECK_PATH}{scope} ...")
    stats = build()
    print(
        f"Indexed {stats['notes']:,} notes, {stats['tags']:,} unique tags "
        f"in {stats['seconds']}s -> {DB_PATH} "
        f"({stats['db_size_bytes'] / 1_000_000:.1f} MB)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
