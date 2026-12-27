"""Query the indexed Anki deck.

Fast mode: BM25 over the FTS5 index, with a small query mini-language that
supports field prefixes and tag filters.

Smart mode lives in llm.py — it calls back into `fast_search` to gather
candidates, then reranks with the LLM.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Iterable

from .ingest import DB_PATH


# ---------------------------------------------------------------------------
# Tag display
# ---------------------------------------------------------------------------


def tag_label(tag: str) -> str:
    """Short, user-facing label for a tag: its last `::`-separated segment."""
    return tag.rsplit("::", 1)[-1]


def _like_escape(s: str) -> str:
    """Escape LIKE wildcards in a needle (used with ESCAPE '\\')."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------------------
# Query parsing
# ---------------------------------------------------------------------------

# A user query may contain:
#   plain tokens      -> full-text match across front/back/tags
#   "quoted phrase"   -> phrase match
#   tag:<substring>   -> require the tag column to contain the substring
#   guid:<prefix>     -> match on GUID prefix (bypasses FTS)
#   front:<word>      -> match the front field only
#   back:<word>       -> match the back field only
#
# We translate these into FTS5 syntax. Unrecognized prefixes are treated as
# plain tokens.

_FIELD_PREFIXES = {"front", "back", "tags", "extras"}
_TAG_SAFE_RE = re.compile(r"[^A-Za-z0-9_:/#\-]")

# Drop common English function words so a conversational query like
# "drug that causes bradycardia" reduces to its medical terms under FTS5's
# implicit AND semantics.
_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "then", "of", "in", "on",
    "at", "to", "from", "by", "for", "with", "without", "into", "onto",
    "is", "are", "was", "were", "be", "been", "being", "am",
    "do", "does", "did", "done",
    "has", "have", "had", "having",
    "can", "could", "would", "should", "will", "shall", "may", "might", "must",
    "that", "this", "these", "those", "there", "here",
    "which", "what", "who", "whom", "whose", "when", "where", "why", "how",
    "it", "its", "as", "also",
    "i", "we", "you", "he", "she", "they", "them", "me", "us",
    "not", "no", "nor",
    "cause", "causes", "caused", "causing",
    "about", "some", "any", "all", "such", "than", "very", "so",
})


@dataclass
class ParsedQuery:
    fts: str                    # compiled FTS5 MATCH string (empty = no text filter)
    tag_filters: list[str]      # tag substrings (AND)
    guid_prefix: str | None     # optional GUID prefix filter


def _tokenize(q: str) -> list[str]:
    """Tokenize a user query, preserving "quoted phrases" as single tokens."""
    out: list[str] = []
    buf: list[str] = []
    in_quote = False
    for ch in q:
        if ch == '"':
            if in_quote:
                out.append('"' + "".join(buf) + '"')
                buf = []
                in_quote = False
            else:
                if buf:
                    out.append("".join(buf))
                    buf = []
                in_quote = True
        elif ch.isspace() and not in_quote:
            if buf:
                out.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        out.append(('"' + "".join(buf) + '"') if in_quote else "".join(buf))
    return [t for t in out if t]


def _sanitize_fts_token(tok: str) -> str:
    """Make a token safe for FTS5 MATCH.

    FTS5 has a handful of operator characters. For user-typed plain tokens we
    drop anything that could confuse the parser and wrap in quotes. Phrase
    tokens (already quoted by the user) are passed through after escaping.
    """
    if tok.startswith('"') and tok.endswith('"'):
        inner = tok[1:-1].replace('"', '""')
        return f'"{inner}"'
    cleaned = re.sub(r'[^A-Za-z0-9]+', " ", tok).strip()
    if not cleaned:
        return ""
    # Individual words inside are OR'd by adjacency in a phrase, but we
    # actually want AND between them. Return as separate quoted words joined
    # by space so FTS treats them as an implicit AND.
    parts = cleaned.split()
    return " ".join(f'"{p}"' for p in parts)


def parse_query(q: str) -> ParsedQuery:
    q = q.strip()
    if not q:
        return ParsedQuery(fts="", tag_filters=[], guid_prefix=None)

    tokens = _tokenize(q)
    fts_parts: list[str] = []
    tag_filters: list[str] = []
    guid_prefix: str | None = None

    for tok in tokens:
        low = tok.lower()
        if low.startswith("tag:"):
            val = tok[4:].strip('"')
            val = _TAG_SAFE_RE.sub("", val)
            if val:
                tag_filters.append(val)
            continue
        if low.startswith("guid:"):
            val = tok[5:].strip('"')
            # Anki GUIDs use punctuation. Both search paths bind and LIKE-escape this value.
            if val:
                guid_prefix = val
            continue
        # field:value
        if ":" in tok and not tok.startswith('"'):
            field, _, rest = tok.partition(":")
            if field.lower() in _FIELD_PREFIXES and rest:
                safe = _sanitize_fts_token(rest)
                if safe:
                    fts_parts.append(f"{field.lower()}:({safe})")
                continue
        # Drop function-word-only tokens (but keep multi-word phrases intact).
        if not tok.startswith('"') and low in _STOPWORDS:
            continue
        safe = _sanitize_fts_token(tok)
        if safe:
            fts_parts.append(safe)

    return ParsedQuery(
        fts=(" AND " if any(":(" in term for term in fts_parts) else " ").join(fts_parts),
        tag_filters=tag_filters,
        guid_prefix=guid_prefix,
    )


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

# One connection per thread. The server handles requests on many threads at
# once, and sharing a single connection between them (check_same_thread=False)
# let concurrent queries corrupt SQLite's memory: "database disk image is
# malformed" errors and hard crashes (SIGSEGV / SIGABRT inside libsqlite3).
# The index is in WAL mode, so separate connections read concurrently.
_local = threading.local()
_generation = 0


def get_conn(db_path: Path | None = None) -> sqlite3.Connection:
    path = str(db_path or DB_PATH)
    con = getattr(_local, "con", None)
    if con is not None and (_local.generation != _generation or _local.path != path):
        con.close()
        con = None
    if con is None:
        con = sqlite3.connect(path, timeout=10)
        con.row_factory = sqlite3.Row
        _local.con, _local.generation, _local.path = con, _generation, path
    return con


def reset_conn() -> None:
    """Make every thread reopen its connection (e.g. after the index is
    rebuilt or moved). Each thread closes its own stale one on next use."""
    global _generation
    _generation += 1
    con = getattr(_local, "con", None)
    if con is not None:
        con.close()
        _local.con = None


# ---------------------------------------------------------------------------
# Fast search
# ---------------------------------------------------------------------------

# Match the fact tested on the front before passing mentions in tags and extras.
BM25 = "bm25(notes_fts, 0, 5, 3, 0.5, 1)"
SNIPPET_SQL = "snippet(notes_fts, {col}, '<mark>', '</mark>', ' … ', 16)"


def _hydrate(con: sqlite3.Connection, guids: list[str]) -> dict[str, dict]:
    if not guids:
        return {}
    if len(guids) > 900:
        return {g: n for i in range(0, len(guids), 900)
                for g, n in _hydrate(con, guids[i:i + 900]).items()}
    placeholders = ",".join("?" * len(guids))
    rows = con.execute(
        f"""SELECT guid, front, back, front_html, back_html, extras, tags_raw, deck, nid, fields_html
            FROM notes WHERE guid IN ({placeholders})""",
        guids,
    ).fetchall()
    out = {}
    for r in rows:
        tag_list = r["tags_raw"].split() if r["tags_raw"] else []
        keys = r.keys()
        out[r["guid"]] = {
            "guid": r["guid"],
            "nid": r["nid"] if "nid" in keys else 0,
            "front": r["front"],
            "back": r["back"],
            "front_html": r["front_html"],
            "back_html": r["back_html"],
            "extras_html": json.loads(r["extras"]),
            "tags_raw": r["tags_raw"],
            "tags": tag_list,
            "deck": r["deck"] if "deck" in keys else "",
            "fields_html": json.loads(r["fields_html"]),
        }
    return out


def _conditions(parsed, deck, state, tags, exact_tags, any_tags, question_tags):
    where, args = [], []
    if parsed.guid_prefix:
        where.append("n.guid LIKE ? ESCAPE char(92)")
        args.append(_like_escape(parsed.guid_prefix) + "%")
    deck = deck.strip()
    if deck:
        where.append("EXISTS (SELECT 1 FROM note_decks d WHERE d.guid=n.guid AND "
                     "(d.deck=? OR d.deck LIKE ? ESCAPE char(92)))")
        args += [deck, _like_escape(deck) + "::%"]
    if state:
        if state not in STATES:
            raise ValueError("Unknown card state.")
        clause = "EXISTS (SELECT 1 FROM card_states c WHERE c.guid=n.guid AND " + STATES[state]
        if deck:
            clause += " AND (c.deck=? OR c.deck LIKE ? ESCAPE char(92))"
            args += [deck, _like_escape(deck) + "::%"]
        where.append(clause + ")")
    for tag in exact_tags:
        if tag:
            where.append("EXISTS (SELECT 1 FROM note_tags t WHERE t.guid=n.guid AND t.tag=?)")
            args.append(tag)
    groups = [[t] for t in [*parsed.tag_filters, *tags] if t]
    groups.append([t for t in any_tags if t])
    for group in groups:
        if group:
            likes = " OR ".join(["t.tag LIKE ? ESCAPE char(92)"] * len(group))
            where.append(f"EXISTS (SELECT 1 FROM note_tags t WHERE t.guid=n.guid AND ({likes}))")
            args.extend("%" + _like_escape(t) + "%" for t in group)
    if question_tags is not None:
        where.append("n.guid IN (SELECT guid FROM note_tags WHERE tag IN (" +
                     ",".join("?" * len(question_tags)) + "))")
        args.extend(question_tags)

    return where, args


_LOCAL_OPERATOR = re.compile(
    r"\b(?:" + "|".join(sorted(_FIELD_PREFIXES | {"guid", "nid", "tag", "deck"})) + r"):", re.I
)


def plain_semantic_query(query):
    return '"' not in query and not _LOCAL_OPERATOR.search(query)


def _neighbors(con, where, args, *, query="", guid="", limit=40, usage=None):
    # Desktop has a live index. The MCP tool opens its own read-only snapshot.
    from . import semantic
    index = semantic.current()
    if not index or not index.enabled or not index.rows:
        return []
    allowed = None
    if where:
        allowed = {r[0] for r in con.execute("SELECT n.guid FROM notes n WHERE " + " AND ".join(where), args)}
    try:
        matches = index.nearest(query=query, guid=guid, allowed=allowed, limit=limit, usage=usage)
        return matches if semantic.current() is index else []
    except Exception:
        # Network outages never prevent local keyword retrieval or tutoring.
        return []


def focus_query(text: str, limit=10) -> str:
    """Bound pasted prose and keep short acronyms while dropping common prompt words."""
    words = re.findall(r"[^\W_]+", text[:2000], flags=re.UNICODE)
    skip = {"the", "and", "for", "are", "with", "this", "that", "from", "can", "what",
            "how", "why", "does", "which", "these", "when", "would", "should", "between",
            "explain", "please", "difference", "card", "answer", "most", "following"}
    terms = dict.fromkeys(w for w in words if (len(w) >= 3 or w.isupper())
                          and w.casefold() not in skip and not w.isdigit())
    return " ".join(list(terms)[:limit] or words[:limit])


def related_notes(guid, deck="", limit=3, *, text=""):
    # Reuse the current card's vector without paying for a new embedding.
    # A deck without a vector for this card still gets a local keyword search.
    from . import semantic
    index = semantic.current()
    if index and index.enabled and guid in index.rows:
        where, args = _conditions(parse_query(""), deck, "", (), (), (), None)
        con = get_conn()
        ids = _neighbors(con, where, args, guid=guid, limit=limit)
        if ids:
            notes = _hydrate(con, ids)
            return [notes[g] for g in ids if g in notes]
    query = focus_query(text)
    if not query:
        return []
    hits = fast_search(query, deck=deck, limit=limit + 1)
    return [n for n in hits if n["guid"] != guid][:limit]


def drug_profile_notes(note, deck="", limit=6):
    """Supplement similar cards with other facets of each named AnKing drug."""
    text = f"{note.get('front', '')}\n{note.get('back', '')}"
    families = {}
    for tag in note.get("tags") or ():
        if not re.match(r"^#AK_Library::\d+_Pharmacology::", tag):
            continue
        family, _, facet = tag.rpartition("::")
        name = family.rsplit("::", 1)[-1].replace("_", " ")
        # Cross-tags often name drugs that are absent from the card itself.
        if facet.startswith("*") and name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I):
            families[family] = None
            if len(families) >= limit:
                break
    if not families:
        return []

    # Fetch only IDs until we have chosen a small, balanced set of excerpts.
    facets = ("Clinical_Use", "Mechanism", "Adverse_Effects", "Contraindications")
    groups = {f"{family}::*{facet}": [] for facet in facets for family in families}
    where, args = _conditions(parse_query(""), deck, "", (), (), (), None)
    where.extend(["t.tag IN (" + ",".join("?" for _ in groups) + ")", "n.guid != ?"])
    con = get_conn()
    rows = con.execute("SELECT t.tag, n.guid FROM note_tags t JOIN notes n ON n.guid=t.guid WHERE "
                       + " AND ".join(where) + " ORDER BY t.guid", [*args, *groups, note["guid"]])
    for tag, guid in rows:
        groups[tag].append(guid)
    # Give each drug's indications a slot before taking a second mechanism note.
    ids = {}
    for row in zip_longest(*groups.values()):
        for guid in row:
            if guid:
                ids[guid] = None
        if len(ids) >= limit:
            break
    chosen = list(ids)[:limit]
    notes = _hydrate(con, chosen)
    return [notes[g] for g in chosen if g in notes]


def fuse_ranks(lexical, neighbors):
    # Reciprocal rank fusion needs no calibration between BM25 and cosine.
    # Rank IDs before pagination so a note present in both lists appears once.
    scores = {}
    for ranking in (lexical, neighbors):
        for position, guid in enumerate(ranking):
            scores[guid] = scores.get(guid, 0.) + 1 / (60 + position)
    return sorted(scores, key=scores.get, reverse=True)


def _fuse(con, lexical, neighbors, offset, limit, broadened):
    lexical = list(lexical)
    similar_only = set(neighbors).difference(lexical)
    ranking = fuse_ranks(lexical, neighbors)
    ids = ranking[offset:offset + limit]
    notes = _hydrate(con, ids)
    return {"results": [dict(notes[g], semantic_only=g in similar_only, match_by_meaning=g in neighbors)
                        for g in ids if g in notes],
            "semantic": True, "total": len(ranking), "broadened": broadened}


def fast_search(query: str, *, limit: int = 50, **filters) -> list[dict]:
    """Bounded retrieval for Tutor, AI assist and Deep search."""
    return search_page(query, limit=limit, **filters)["results"]


def search_page(query: str, *, limit: int = 30, offset: int = 0, count: bool = False,
                tags: Iterable[str] = (), exact_tags: Iterable[str] = (),
                any_tags: Iterable[str] = (), any_keywords: Iterable[str] = (),
                deck: str = "", state: str = "", question_tags: list[str] | None = None,
                semantic_query: str = "", embedding_usage=None) -> dict:
    """Apply all filters in SQLite before ranking and pagination."""
    con = get_conn()
    parsed = parse_query(query)
    where, args = _conditions(parsed, deck, state, tags, exact_tags, any_tags, question_tags)
    extra = []
    if (semantic_query and question_tags is None and not parsed.guid_prefix
            and not parsed.tag_filters and plain_semantic_query(semantic_query)):
        extra = _neighbors(con, where, args, query=semantic_query, usage=embedding_usage)

    fts = parsed.fts
    parts = [_sanitize_fts_token(str(kw).strip()) for kw in any_keywords if str(kw).strip()]
    terms = [f"({t})" if " " in t else t for t in parts if t]
    if terms:
        group = "(" + " OR ".join(terms) + ")"
        fts = f"({fts}) AND {group}" if fts else group
    if not fts and not where:
        if extra:
            return _fuse(con, [], extra, offset, limit, False)
        return {"results": [], "total": 0, "broadened": False}
    fields = "n.guid, n.nid"
    rank = BM25
    source = " FROM notes n"
    if fts:
        source += " JOIN notes_fts ON notes_fts.guid=n.guid"
        where.append("notes_fts MATCH ?")
        args.append(fts)
        fields += (f", {rank} AS score, {SNIPPET_SQL.format(col=1)} AS snippet_front,"
                   f" {SNIPPET_SQL.format(col=2)} AS snippet_back")
    else:
        fields += ", 0.0 AS score, '' AS snippet_front, '' AS snippet_back"
    base = source + " WHERE " + " AND ".join(where)
    sql = "SELECT " + fields + base + " ORDER BY score, n.guid LIMIT ? OFFSET ?"
    def fetch():
        return con.execute(sql, [*args, limit, offset]).fetchall()
    # Hybrid mode only needs the ranked GUIDs until the final page is known.
    if extra:
        order = rank + ", n.guid" if fts else "n.guid"
        sql = "SELECT n.guid" + base + " ORDER BY " + order + " LIMIT ? OFFSET ?"
        def fetch_ranked():
            return con.execute(sql, [*args, -1 if count else max(80, limit + offset), 0]).fetchall()
        fetch = fetch_ranked
    rows = fetch()
    broadened = False
    if (not rows and fts and not terms and ":(" not in fts and '"' not in query
            and (extra or not offset or not con.execute("SELECT 1" + base + " LIMIT 1", args).fetchone())):
        relaxed = re.sub(r'"\s+"', '" OR "', fts)
        if relaxed != fts:
            args[-1] = relaxed
            rows = fetch()
            broadened = bool(rows)
    if extra:
        return _fuse(con, (r["guid"] for r in rows), extra, offset, limit, broadened)
    notes = _hydrate(con, [r["guid"] for r in rows])
    out = {"results": [{**notes[r["guid"]], **dict(r)} for r in rows], "broadened": broadened}
    if count:
        out["total"] = con.execute("SELECT COUNT(*)" + base, args).fetchone()[0]
    return out


STATES = {
    "new": "c.type=0", "learning": "c.type=1", "relearning": "c.type=3",
    "young": "(c.type=2 AND c.interval_days BETWEEN 0 AND 20)",
    "mature": "(c.type=2 AND c.interval_days>=21)", "suspended": "c.queue=-1",
    "buried": "c.queue IN (-2,-3)",
}


def add_badges(notes, deck=""):
    """Annotate desktop results only. One note may have several card states."""
    if not notes:
        return
    try:
        con = get_conn()
    except sqlite3.OperationalError as exc:
        # Already-retrieved Tutor sources are usable without a local badge index.
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_CANTOPEN:
            return
        raise
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='card_states'").fetchone():
        return
    scope = " AND (c.deck=? OR c.deck LIKE ? ESCAPE char(92))" if deck else ""
    counts = ", ".join(f"SUM({condition}) AS {key}" for key, condition in STATES.items())
    by_guid = {n["guid"]: n for n in notes if n.get("guid")}
    ids = list(by_guid)
    for i in range(0, len(ids), 800):
        page = ids[i:i+800]
        params = page + ([deck, _like_escape(deck) + "::%"] if deck else [])
        for row in con.execute(f"SELECT guid, {counts} FROM card_states c WHERE guid IN ("
                               + ",".join("?" * len(page)) + ")" + scope + " GROUP BY guid", params):
            by_guid[row["guid"]]["states"] = {k: row[k] for k in STATES if row[k]}


def notes_by_nids(nids: list[int]) -> dict[int, dict]:
    """Full notes keyed by Anki note id (for previewing a move)."""
    con = get_conn()
    guid_by_nid: dict[int, str] = {}
    for i in range(0, len(nids), 900):
        chunk = [int(n) for n in nids[i : i + 900]]
        for r in con.execute(
            f"SELECT nid, guid FROM notes WHERE nid IN ({','.join('?' * len(chunk))})", chunk
        ):
            guid_by_nid[int(r["nid"])] = r["guid"]
    full = _hydrate(con, list(guid_by_nid.values()))
    return {nid: full[g] for nid, g in guid_by_nid.items() if g in full}


def get_note(guid: str, *, deck: str = "", tags=(), exact_tags=()) -> dict | None:
    con = get_conn()
    if deck or tags or exact_tags:
        where, args = _conditions(parse_query(""), deck, "", tags, exact_tags, (), None)
        if where and not con.execute("SELECT 1 FROM notes n WHERE n.guid=? AND " + " AND ".join(where),
                                     [guid, *args]).fetchone():
            return None
    full = _hydrate(con, [guid])
    return full.get(guid)


def stats() -> dict:
    con = get_conn()
    meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    return {
        "notes": int(meta.get("note_count") or 0),
        "tags": int(meta.get("tag_count") or 0),
        # The deck the index was built from; empty means the whole collection.
        "deck": (meta.get("deck_name") or "").strip(),
    }


def deck_tree() -> list[dict]:
    """Build the nested deck hierarchy for the sidebar selector.

    Returns a list of root nodes, each {path, label, count, children}, where
    `count` is the number of unique notes in the deck and its subdecks. A
    note with cards in multiple subdecks is counted once at their parent.
    Empty when the source has no deck metadata (e.g. a TSV export).
    """
    con = get_conn()
    exact: dict[str, set[str]] = {}
    for r in con.execute(
        "SELECT nd.deck, nd.guid FROM note_decks nd JOIN notes n ON n.guid = nd.guid"
    ):
        if r["deck"]:
            exact.setdefault(r["deck"], set()).add(r["guid"])
    if not exact:
        return []

    # Materialize a node for every deck path AND every ancestor path.
    nodes: dict[str, dict] = {}
    for path in exact:
        parts = path.split("::")
        for i in range(1, len(parts) + 1):
            p = "::".join(parts[:i])
            nodes.setdefault(
                p, {"label": parts[i - 1], "guids": set(), "children": set()}
            )
        for i in range(2, len(parts) + 1):
            nodes["::".join(parts[: i - 1])]["children"].add("::".join(parts[:i]))
    for path, guids in exact.items():
        nodes[path]["guids"] = guids

    # Union identities rather than adding counts: subdecks may share notes.
    for p in sorted(nodes, key=lambda s: s.count("::"), reverse=True):
        n = nodes[p]
        for child in n["children"]:
            n["guids"].update(nodes[child]["guids"])

    def build(p: str) -> dict:
        n = nodes[p]
        kids = sorted(n["children"], key=lambda c: nodes[c]["label"].lower())
        return {
            "path": p,
            "label": n["label"],
            "count": len(n["guids"]),
            "children": [build(c) for c in kids],
        }

    roots = [p for p in nodes if "::" not in p]
    return [build(p) for p in sorted(roots, key=lambda p: nodes[p]["label"].lower())]


def top_tags(limit: int = 200) -> list[tuple[str, int]]:
    con = get_conn()
    rows = con.execute(
        "SELECT tag, count FROM tags ORDER BY count DESC LIMIT ?", (limit,)
    ).fetchall()
    return [(r["tag"], int(r["count"])) for r in rows]


def find_tags(substring: str, limit: int = 25) -> list[dict]:
    """Tag-discovery helper for AI-assisted search.

    Returns up to `limit` distinct tags whose path contains `substring`
    (case-insensitive), most-used first, as [{tag, count}]. The deck has
    ~40k tags, so callers locate real tag paths by probing substrings
    rather than enumerating everything.
    """
    s = (substring or "").strip()
    if not s:
        return []
    con = get_conn()
    # Escape LIKE wildcards in the user/LLM-supplied needle.
    esc = _like_escape(s)
    rows = con.execute(
        "SELECT tag, count FROM tags "
        "WHERE tag LIKE ? ESCAPE '\\' COLLATE NOCASE "
        "ORDER BY count DESC LIMIT ?",
        (f"%{esc}%", max(1, min(limit, 60))),
    ).fetchall()
    return [{"tag": r["tag"], "count": int(r["count"])} for r in rows]


def tag_children(prefix: str = "", limit: int = 80) -> list[dict]:
    """Browse the tag tree one level at a time.

    Returns the immediate child levels under `prefix` (a tag path such as
    "#Study_Step1" or "#Study_Step1::#B&B"; "" = top level) as
    [{tag, notes}], where `notes` is the number of distinct notes tagged
    anywhere beneath that child. Lets the AI find resources whose tag names
    it can't guess (e.g. "Boards and Beyond" is tagged "#B&B").
    """
    p = (prefix or "").strip().strip(":")
    con = get_conn()
    if p:
        rows = con.execute(
            "SELECT guid, tag FROM note_tags WHERE tag LIKE ? ESCAPE '\\' COLLATE NOCASE",
            (_like_escape(p) + "::%",),
        )
        depth = p.count("::") + 1
    else:
        rows = con.execute("SELECT guid, tag FROM note_tags")
        depth = 0
    notes: dict[str, set[str]] = {}
    for r in rows:
        parts = r["tag"].split("::")
        if len(parts) <= depth:
            continue
        notes.setdefault("::".join(parts[: depth + 1]), set()).add(r["guid"])
    ranked = sorted(notes.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))
    return [{"tag": t, "notes": len(g)} for t, g in ranked[: max(1, min(limit, 200))]]


def sidebar_tags(limit: int = 40) -> list[dict]:
    """Most-used tags in the deck, for the sidebar quick-filter list.

    Deck-agnostic: no hand-picked tags. Each entry is the full tag path, a
    short label (last path segment), and its note count.
    """
    return [
        {"tag": tag, "label": tag_label(tag), "count": count}
        for tag, count in top_tags(limit)
    ]
