"""Consistent, read-only views of the selected local Anki collection."""
from contextlib import closing, contextmanager
import sqlite3

from .ingest import source_signature
from .parse import looks_like_anki_collection, read_collection as connect
from .live import readable


def inside(name: str, parent: str) -> bool:
    return not parent or name == parent or name.startswith(parent + "::")


def fingerprint(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, source_signature(path)]


@contextmanager
def read_collection(path, scope="", *, live=False):
    if not looks_like_anki_collection(path):
        raise ValueError("A local collection.anki2 is required. TSV and offline indexes are unsupported here.")
    before = fingerprint(path)
    try:
        with readable(path, live) as source, closing(connect(source)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            decks = {row["id"]: row["name"].replace("\x1f", "::")
                     for row in con.execute("SELECT id,name FROM decks")}
            decks = {did: name for did, name in decks.items() if inside(name, scope)}
            if scope and not decks:
                raise ValueError("The configured deck is missing. Check the selected profile and scope.")
            yield con, decks, before
    except sqlite3.Error as exc:
        if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ValueError("Collection in use. Quit Anki after syncing, then try again.") from exc
        raise ValueError(f"Cannot read this Anki collection ({exc}). Check the profile and finish syncing.") from exc
    if before != fingerprint(path):
        raise ValueError("Collection changed while reading. Finish syncing and try again.")
