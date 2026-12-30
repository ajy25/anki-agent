"""Parse the supported 19-field Anki TSV export into structured note records.

The deck file is a tab-separated export from Anki:
  - First few lines are `#key:value` metadata comments.
  - Each subsequent line is one note: 19 tab-separated fields.
  - Field 18 (index 17) = note GUID.
  - Field 19 (index 18) = space-separated hierarchical tags.
  - Fields 1..17 contain HTML with cloze deletions and Anki-specific markup.

We also expose helpers to clean HTML for full-text search and to render
display HTML with images preserved.
"""

from __future__ import annotations

import csv
from contextlib import closing, contextmanager
import html
import json
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterator


# Anki cloze syntax: {{c1::answer}} or {{c1::answer::hint}}
CLOZE_RE = re.compile(r"\{\{c\d+::(.*?)(?:::.*?)?\}\}", re.DOTALL)
# Anki sound tokens: [sound:foo.mp3]
SOUND_RE = re.compile(r"\[sound:[^\]]+\]")
# Anki type-in tokens: [type:foo]
TYPE_RE = re.compile(r"\[type:[^\]]+\]")


@dataclass
class Note:
    guid: str
    front: str           # plain text for search
    back: str            # plain text for search
    front_html: str      # sanitized HTML for display
    back_html: str       # sanitized HTML for display
    extras_html: list[str] = field(default_factory=list)   # fields 3..17, sanitized
    tags_raw: str = ""
    tags: list[str] = field(default_factory=list)
    # Full hierarchical deck path(s) this note's cards live in, "::" between
    # levels (e.g. "Study Deck::Review::5. Hematology"). A note can span
    # more than one deck. Empty for TSV exports (no deck metadata).
    decks: list[str] = field(default_factory=list)
    # Anki's numeric note id (notes.id) — searchable in the Anki browser as
    # `nid:<id>`. 0 for TSV exports, which carry no note id.
    nid: int = 0
    # Original named fields retain cloze numbers for note-level inspection.
    fields_html: dict[str, str] = field(default_factory=dict)
    # Individual cards from the same collection snapshot, in the indexed scope.
    # None means this source (e.g. TSV) cannot supply scheduling state.
    cards: list[dict] | None = None

    def to_row(self) -> tuple:
        return (
            self.guid,
            self.front,
            self.back,
            self.front_html,
            self.back_html,
            json.dumps(self.extras_html, ensure_ascii=False),
            self.tags_raw,
        )


class _HTMLToText(HTMLParser):
    """Minimal HTML -> text. Drops tags, keeps text content."""

    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[str] = []
        self._skip_depth = 0   # inside <script>/<style>

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip_depth += 1
        elif tag in ("br", "p", "div", "li", "tr"):
            self._chunks.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip_depth:
            self._skip_depth -= 1
        elif tag in ("p", "div", "li", "tr"):
            self._chunks.append(" ")

    def handle_data(self, data):
        if not self._skip_depth:
            self._chunks.append(data)

    def text(self) -> str:
        return "".join(self._chunks)


def html_to_text(s: str) -> str:
    """Strip HTML and Anki markup, returning whitespace-normalized plain text."""
    if not s:
        return ""
    # Flatten cloze first so the answer text remains.
    s = CLOZE_RE.sub(r"\1", s)
    s = SOUND_RE.sub(" ", s)
    s = TYPE_RE.sub(" ", s)
    parser = _HTMLToText()
    try:
        parser.feed(s)
    except Exception:
        # Malformed HTML — fall back to a regex strip.
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()
    text = parser.text()
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# Tags allowed when rendering note HTML. Bleach is applied later for safety;
# image sources are rewritten to the media endpoint before presentation.
DISPLAY_ALLOWED_TAGS = {
    "a", "b", "i", "em", "strong", "u", "s", "sub", "sup",
    "div", "span", "p", "br", "hr",
    "ul", "ol", "li",
    "table", "thead", "tbody", "tr", "th", "td",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "code", "pre",
    "mark", "img",
}
DISPLAY_ALLOWED_ATTRS = {
    "a": ["href", "title"],
    "span": ["class"],
    "div": ["class"],
    "mark": ["data-cloze"],
    "img": ["src", "alt", "title", "width", "height", "loading", "decoding"],
}


def render_html(s: str) -> str:
    """Convert raw Anki HTML to display HTML.

    - Preserve <img>; strip <audio> entirely.
    - Convert cloze {{c1::X}} -> <mark data-cloze="1">X</mark>.
    - Drop [sound:...] tokens.
    - Leave other tags for downstream sanitization (bleach in app.py).
    """
    if not s:
        return ""
    s = re.sub(r"<audio\b[^>]*>.*?</audio>", "", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"<source\b[^>]*>", "", s, flags=re.IGNORECASE)
    s = SOUND_RE.sub("", s)
    s = TYPE_RE.sub("", s)

    def cloze_repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        # Recursively render any nested HTML inside the cloze answer.
        return f'<mark data-cloze="1">{inner}</mark>'

    s = CLOZE_RE.sub(cloze_repl, s)
    return s


def split_tags(tags_raw: str) -> list[str]:
    if not tags_raw:
        return []
    return [t for t in tags_raw.split() if t]


def iter_notes(path: str | Path) -> Iterator[Note]:
    """Yield Note records from a supported 19-field Anki TSV export."""
    p = Path(path)
    with p.open("r", encoding="utf-8", newline="") as f:
        # Skip leading `#key:value` metadata lines.
        while True:
            pos = f.tell()
            line = f.readline()
            if not line:
                return
            if not line.startswith("#"):
                f.seek(pos)
                break

        # csv handles tab-quoted fields per the Anki export convention.
        reader = csv.reader(f, delimiter="\t", quotechar='"')
        for row in reader:
            if len(row) < 19:
                # Pad short rows so indexing is safe.
                row = row + [""] * (19 - len(row))
            front_raw = row[0]
            back_raw = row[1]
            extras_raw = row[2:17]
            guid = row[17].strip()
            tags_raw = row[18].strip()
            if not guid:
                continue
            yield Note(
                guid=guid,
                front=html_to_text(front_raw),
                back=html_to_text(back_raw),
                front_html=render_html(front_raw),
                back_html=render_html(back_raw),
                extras_html=[render_html(x) for x in extras_raw if x.strip()],
                tags_raw=tags_raw,
                tags=split_tags(tags_raw),
                fields_html={f"Field {i + 1}": value for i, value in enumerate(row[:17])},
            )


# --- Live Anki collection (.anki2) ------------------------------------------
#
# Instead of a static TSV export, we can read the student's actual Anki
# collection on disk (e.g. ~/Library/Application Support/Anki2/<profile>/
# collection.anki2). It's an SQLite database. We select notes by *deck name*
# (the hierarchical name shown in Anki's sidebar, e.g. "Study Deck"),
# which selects that deck and all of its subdecks. This works for any deck.
# Each note's fields are mapped onto our
# Note by name (Text/Front -> front, Extra/Back -> back, the rest -> extras),
# with a positional fallback so arbitrary note types still parse.

# Anki separator used both inside notes.flds AND between deck-name levels.
_ANKI_FIELD_SEP = "\x1f"
# SQLite file magic — lets us tell a real collection from a TSV export.
_SQLITE_MAGIC = b"SQLite format 3\x00"

# Field-name preferences when mapping an arbitrary note type onto front/back.
# First present name wins; otherwise we fall back to field position.
_FRONT_FIELD_NAMES = ("Text", "Front", "Question", "Header")
_BACK_FIELD_NAMES = ("Extra", "Back Extra", "Back", "Answer")
# Fields that are never useful as searchable content.
_SKIP_FIELD_NAMES = {"ankihub_id"}


def looks_like_anki_collection(path: str | Path) -> bool:
    """True if `path` is an SQLite database (an Anki collection), not a TSV."""
    try:
        with open(path, "rb") as f:
            return f.read(16) == _SQLITE_MAGIC
    except OSError:
        return False


def _open_anki_collection(path: str | Path) -> tuple[sqlite3.Connection, Path]:
    """Snapshot the live collection to a temp dir and open it read-only.

    Use a read-only source connection and SQLite backup so the snapshot includes
    uncheckpointed WAL changes consistently. No source data is modified. Caller
    must close the connection and remove the returned temp directory.
    """
    src = Path(path)
    tmpdir = Path(tempfile.mkdtemp(prefix="ankiagent_deck_"))
    tmp = tmpdir / "collection.anki2"
    # SQLite's backup API captures a coherent view including the WAL. Copying
    # the database and WAL separately races Anki's writes/checkpoints.
    try:
        with closing(read_collection(src)) as source, \
                closing(sqlite3.connect(tmp)) as target:
            source.backup(target)
        return read_collection(tmp), tmpdir
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise


def read_collection(path: str | Path) -> sqlite3.Connection:
    """Read live Anki data, including its WAL. Use BEGIN for a multi-query snapshot."""
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    # Anki indexes use a custom collation that bare SQLite lacks.
    con.create_collation("unicase", lambda a, b: (a > b) - (a < b))
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def desktop_source(path: Path):
    """Prefer SQLite's read-only WAL view. Only an exclusive lock needs Live."""
    if not looks_like_anki_collection(path):
        yield path  # TSV import
        return
    try:
        with closing(read_collection(path)) as con:
            con.execute("PRAGMA busy_timeout=150")
            con.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    except sqlite3.OperationalError as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
    else:
        yield path
        return

    # Never retry the caller's work, including a partially built index.
    from .live import readable
    with readable(path) as snapshot:
        if snapshot == path:
            raise ValueError("Anki has locked this collection. Wait for sync to finish and click Refresh. "
                             "If it stays locked, sync and quit Anki, then click Refresh.")
        yield snapshot


def list_anki_decks(path: str | Path, *, include_subdecks: bool = False) -> list[str]:
    """A single read sees a consistent deck list without copying the collection."""
    with closing(read_collection(path)) as con:
        roots = {
            r["name"].replace(_ANKI_FIELD_SEP, "::") if include_subdecks else r["name"].split(_ANKI_FIELD_SEP, 1)[0]
            for r in con.execute("SELECT name FROM decks")
        }
        if not include_subdecks:
            roots.discard("Default")
        return sorted(roots)


@dataclass
class AnkiRows:
    """Raw inputs shared by full indexing and review-only refreshes."""
    fields: dict[int, dict[int, str]]
    decks: dict[int, str]
    notes: sqlite3.Cursor
    cards: sqlite3.Cursor
    states_available: bool

    def matches_notes(self, cache: sqlite3.Connection) -> bool:
        """Check the actual ordered fields and tags, including edits within one second."""
        stored = {guid: (nid, tags, raw) for guid, nid, tags, raw in cache.execute(
            "SELECT guid, nid, tags_raw, fields_html FROM notes"
        )}
        if not stored:
            return False
        for row in self.notes:
            names = self.fields.get(row["mid"], {})
            parts = (row["flds"] or "").split(_ANKI_FIELD_SEP)
            # A missing field definition or an ignored field in the first position
            # can affect positional front/back selection. Reparse those layouts.
            if len(names) != len(parts) or names.get(0) in _SKIP_FIELD_NAMES:
                return False
            raw = json.dumps(named_fields(names, parts), ensure_ascii=False)
            if stored.pop(row["guid"], None) != (row["nid"], (row["tags"] or "").strip(), raw):
                return False
        return not stored


def anki_rows(con: sqlite3.Connection, deck_name: str | None) -> AnkiRows:
    fields: dict[int, dict[int, str]] = {}
    for r in con.execute("SELECT ntid, ord, name FROM fields"):
        fields.setdefault(r["ntid"], {})[r["ord"]] = r["name"]
    decks = {
        r["id"]: r["name"].replace(_ANKI_FIELD_SEP, "::")
        for r in con.execute("SELECT id, name FROM decks")
    }
    state_names = ("id", "ord", "queue", "type", "reps", "lapses")
    columns = {r["name"] for r in con.execute("PRAGMA table_info(cards)")}
    states_available = set(state_names) <= columns
    card_select = "SELECT n.guid AS guid, c.did AS did"
    if states_available:
        card_select += ", " + ", ".join(f"c.{name}" for name in state_names)
        card_select += ", c.ivl" if "ivl" in columns else ", NULL AS ivl"
    card_select += " FROM notes n JOIN cards c ON c.nid = n.id"
    note_select = "SELECT id AS nid, guid, flds, tags, mid FROM notes"
    ids = []
    if deck_name:
        needle = deck_name.strip()
        ids = [i for i, name in decks.items() if name == needle or name.startswith(needle + "::")]
        if not ids:
            roots = sorted({name.split("::", 1)[0] for name in decks.values()} - {"Default"})
            raise ValueError(
                f"No Anki deck named {deck_name!r}. Available decks: "
                + ", ".join(repr(x) for x in roots)
            )
        placeholders = ",".join("?" * len(ids))
        # Deduplicate integer note IDs before reading potentially large HTML fields.
        note_select += f" WHERE id IN (SELECT nid FROM cards WHERE did IN ({placeholders}))"
        card_select += f" WHERE c.did IN ({placeholders})"
    return AnkiRows(fields, decks, con.execute(note_select, ids), con.execute(card_select, ids),
                    states_available)


def named_fields(names: dict[int, str], parts: list[str]) -> dict[str, str]:
    return {names.get(i, str(i)): value for i, value in enumerate(parts)
            if names.get(i, str(i)) not in _SKIP_FIELD_NAMES}


def _map_fields(names: dict[int, str], parts: list[str]) -> tuple[str, str, list[str]]:
    """Split a note's fields into (front, back, extras) by name, then position."""
    by_name = {names.get(i, str(i)): parts[i] for i in range(len(parts))}

    front_key = next((n for n in _FRONT_FIELD_NAMES if n in by_name), None)
    if front_key is None:
        front_key = names.get(0, "0")
    back_key = next(
        (n for n in _BACK_FIELD_NAMES if n in by_name and n != front_key), None
    )
    if back_key is None:
        # First field that isn't the front and isn't noise.
        back_key = next(
            (
                names.get(i)
                for i in range(1, len(parts))
                if names.get(i) not in (front_key, *_SKIP_FIELD_NAMES)
            ),
            None,
        )

    front_raw = by_name.get(front_key, "")
    back_raw = by_name.get(back_key, "") if back_key else ""
    extras_raw = [
        v
        for k, v in by_name.items()
        if k not in (front_key, back_key) and k not in _SKIP_FIELD_NAMES and v.strip()
    ]
    return front_raw, back_raw, extras_raw


def iter_notes_anki2(
    path: str | Path, deck_name: str | None = None
) -> Iterator[Note]:
    """Yield Note records straight from a live Anki collection (.anki2).

    If `deck_name` is given, only notes with a card in that deck (or any of its
    subdecks) are yielded; the name is the one shown in Anki, with `::` between
    levels (e.g. "Study Deck" or "Study Deck::Review"). If omitted,
    the whole collection is indexed. Fields are mapped onto front/back/extras by
    name with a positional fallback, so any note type parses.
    """
    con, tmpdir = _open_anki_collection(path)
    try:
        data = anki_rows(con, deck_name)
        # Map each note guid -> the set of deck paths its cards live in (scoped
        # to the selected deck subtree when deck_name is given).
        decks_by_guid: dict[str, set[str]] = {}
        cards_by_guid: dict[str, list[dict]] = {}
        for cr in data.cards:
            nm = data.decks.get(cr["did"])
            if nm:
                decks_by_guid.setdefault(cr["guid"], set()).add(nm)
            if data.states_available:
                cards_by_guid.setdefault(cr["guid"], []).append({
                    "card_id": cr["id"], "ordinal": cr["ord"], "deck": nm or "",
                    "queue": cr["queue"], "type": cr["type"],
                    "reviews": cr["reps"], "lapses": cr["lapses"],
                    "interval_days": cr["ivl"],
                })

        for r in data.notes:
            names = data.fields.get(r["mid"], {})
            parts = (r["flds"] or "").split(_ANKI_FIELD_SEP)
            front_raw, back_raw, extras_raw = _map_fields(names, parts)
            guid = (r["guid"] or "").strip()
            tags_raw = (r["tags"] or "").strip()
            if not guid:
                continue
            yield Note(
                guid=guid,
                front=html_to_text(front_raw),
                back=html_to_text(back_raw),
                front_html=render_html(front_raw),
                back_html=render_html(back_raw),
                extras_html=[render_html(x) for x in extras_raw],
                tags_raw=tags_raw,
                tags=split_tags(tags_raw),
                decks=sorted(decks_by_guid.get(guid, ())),
                nid=int(r["nid"] or 0),
                fields_html=named_fields(names, parts),
                cards=cards_by_guid.get(guid, []) if data.states_available else None,
            )
    finally:
        con.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def iter_deck_notes(path: str | Path, deck_name: str | None = None) -> Iterator[Note]:
    """Yield Note records from either a live Anki collection or a TSV export.

    Dispatches on file content: an SQLite database is read as a collection
    (.anki2, filtered by `deck_name`), anything else is parsed as a supported
    19-field Anki TSV text export (.txt). TSV exports have no deck metadata,
    so `deck_name` is ignored for them.
    """
    p = Path(path)
    if p.suffix.lower() == ".apkg":
        raise ValueError(
            f"{p} is an .apkg package. Import it into Anki first, then point "
            "DECK_PATH at your profile's collection.anki2."
        )
    if looks_like_anki_collection(p):
        yield from iter_notes_anki2(p, deck_name=deck_name)
    else:
        yield from iter_notes(p)
