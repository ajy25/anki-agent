"""On-demand read-only views of a native collection, within the MCP deck scope."""
from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, time, timedelta
import sqlite3
from typing import Any

from .ingest import source_signature
from .parse import looks_like_anki_collection
from .retrieval import bounded, strings


def inside(name: str, parent: str) -> bool:
    return not parent or name == parent or name.startswith(parent + "::")


def parents(name: str):
    while name:
        yield name
        name = name.rpartition("::")[0]


def tag_levels(tags: str) -> set[str]:
    return {level for tag in tags.casefold().split() for level in parents(tag)}


def fingerprint(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, source_signature(path)]


@contextmanager
def read_source(service):
    path = service.collection_path
    if not looks_like_anki_collection(path):
        raise ValueError("A local collection.anki2 is required. TSV and offline indexes are unsupported here.")
    before = fingerprint(path)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            scope = service.deck_scope or ""
            decks = {row["id"]: row["name"].replace("\x1f", "::")
                     for row in con.execute("SELECT id,name FROM decks")}
            decks = {did: name for did, name in decks.items() if inside(name, scope)}
            if scope and not decks:
                raise ValueError("The configured deck is missing. Check the selected profile and scope.")
            yield con, decks, before
    except sqlite3.Error as exc:
        raise ValueError(f"Cannot read this Anki collection ({exc}). Check the profile and finish syncing.") from exc
    if before != fingerprint(path):
        raise ValueError("Collection changed while reading. Finish syncing and try again.")


class CollectionViews:
    def __init__(self, service):
        self.service = service

    def browse_decks(self, parent: str = "", contains: str = "", limit: int = 50,
                     offset: int = 0) -> dict[str, Any]:
        """List immediate child decks, or search all descendants by contains. Counts include subdecks."""
        bounded(limit, 1, 100, "limit")
        bounded(offset, 0, 100000, "offset")
        with read_source(self.service) as (con, decks, _):
            scope = self.service.deck_scope or ""
            parent = parent or scope
            if parent and parent not in decks.values():
                raise ValueError("Unknown deck within this scope. Use browse_decks() for the root.")
            direct = {decks[r["did"]]: (r["cards"], r["suspended"])
                      for r in con.execute("SELECT did, COUNT(*) cards, SUM(queue=-1) suspended FROM cards GROUP BY did")
                      if r["did"] in decks}
            totals, suspended = Counter(), Counter()
            for name, (count, inactive) in direct.items():
                for ancestor in parents(name):
                    totals[ancestor] += count
                    suspended[ancestor] += inactive
            names = sorted((n for n in decks.values() if n != parent and inside(n, parent)
                            and (contains.casefold() in n.casefold() if contains
                                 else n.rpartition("::")[0] == parent)), key=str.casefold)
            return {"unit": "card", "parent": parent, "total": len(names),
                    "parent_cards": totals[parent] if parent else sum(x[0] for x in direct.values()),
                    "decks": [{"deck": n, "cards": totals[n], "direct_cards": direct.get(n, (0,))[0],
                               "suspended": suspended[n]} for n in names[offset:offset+limit]],
                    "next_offset": offset + limit if offset + limit < len(names) else None}

    def review_history(self, days: int = 7, deck: str = "",
                       tag_prefixes: list[str] | None = None) -> dict[str, Any]:
        """Daily answer counts, time, and review-phase pass rate. Local calendar days including today.
        Filters use current decks and tags (any whole prefix). Excludes manual scheduling and deleted cards.
        """
        bounded(days, 1, 366, "days")
        tags = {t.casefold() for t in strings(tag_prefixes, "tag_prefixes", 20)} if tag_prefixes else set()
        today = date.today()
        start = today - timedelta(days=days - 1)
        since = int(datetime.combine(start, time.min).timestamp() * 1000)
        until = int(datetime.now().timestamp() * 1000)
        daily = {str(start + timedelta(days=i)): Counter() for i in range(days)}
        unique = set()
        with read_source(self.service) as (con, decks, _):
            if deck and deck not in decks.values():
                raise ValueError("Unknown deck within this scope. Check browse_decks.")
            selected = {r["id"] for r in con.execute("SELECT c.id,c.did,n.tags FROM cards c JOIN notes n ON n.id=c.nid")
                        if r["did"] in decks and inside(decks[r["did"]], deck)
                        and (not tags or tags & tag_levels(r["tags"]))}
            for ts, cid, ease, kind, ms in con.execute(
                    "SELECT id,cid,ease,type,time FROM revlog WHERE id BETWEEN ? AND ? "
                    "AND ease BETWEEN 1 AND 4 AND type IN (0,1,2,3)", (since, until)):
                if cid not in selected:
                    continue
                unique.add(cid)
                bucket = daily[str(datetime.fromtimestamp(ts / 1000).date())]
                bucket["answers"] += 1
                bucket["ms"] += ms
                if kind == 1:
                    bucket["reviews"] += 1
                    bucket["passed"] += int(ease > 1)

        def summary(counts):
            reviews = counts["reviews"]
            return {"answers": counts["answers"], "recorded_minutes": round(counts["ms"] / 60000, 2),
                    "reviews": reviews, "passed": counts["passed"],
                    "review_pass_percent": round(100 * counts["passed"] / reviews, 2) if reviews else None}

        totals = Counter()
        for counts in daily.values():
            totals.update(counts)
        return {"deck": deck or self.service.deck_scope or "", "tag_prefixes": tag_prefixes or [],
                "unique_cards": len(unique), **summary(totals),
                "daily": [{"date": day, **summary(counts)} for day, counts in daily.items()],
                "definition": "Local midnight to now. Answers include learning, review, relearning and filtered "
                              "study. Pass rate counts Hard/Good/Easy on review rows only. Current card membership "
                              "and recorded answer times, not elapsed study time or Anki's day rollover."}
