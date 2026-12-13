"""Local study summaries. Numeric tags are meaningful only within a chosen branch."""
from collections import Counter, defaultdict
import re
from typing import Any

from . import search


def branches(con, deck=""):
    counts = Counter()
    rows = "SELECT tag FROM tags WHERE tag GLOB '*::[0-9]*'"
    args = []
    if deck:
        clause, args = in_deck(deck, "d.deck")
        rows = ("SELECT DISTINCT t.tag FROM note_tags t JOIN note_decks d ON d.guid=t.guid "
                "WHERE t.tag GLOB '*::[0-9]*'" + clause)
    for tag, in con.execute(rows, args):
        prefix, _, leaf = tag.rpartition("::")
        if prefix and re.fullmatch("[0-9]{1,12}", leaf):
            counts[prefix] += 1
    return [{"tag_prefix": p, "ids": counts[p]} for p in sorted(counts, key=lambda p: (-counts[p], p))]


def id_tags(con, ids, prefix):
    if not isinstance(prefix, str) or not prefix or any(not level for level in prefix.split("::")):
        raise ValueError("Choose a tag branch with numeric children.")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any(
            not isinstance(i, str) or not re.fullmatch("[0-9]{1,12}", i) for i in ids):
        raise ValueError("Use 1–100 numeric IDs, up to 12 digits each.")
    mapping = {str(int(i)): [] for i in ids}
    found = False
    start = prefix + "::"
    for tag, in con.execute("SELECT tag FROM tags WHERE tag>=? AND tag<?", (start, prefix + ":;")):
        leaf = tag[len(start):]
        if re.fullmatch("[0-9]{1,12}", leaf):
            found = True
            key = str(int(leaf))
            if key in mapping:
                mapping[key].append(tag)
    if not found:
        raise ValueError("No numeric children under that exact tag path. Choose a branch from the local index.")
    return mapping


def in_deck(deck, col):
    if not deck:
        return "", []
    return f" AND ({col}=? OR {col} LIKE ? ESCAPE char(92))", [deck, search._like_escape(deck) + "::%"]


def block(con, mapping, deck="", state="", exact_tags=()):
    """Count distinct notes per ID, and count each in-scope card once in the union."""
    meta = dict(con.execute("SELECT key, value FROM meta"))
    available = meta.get("card_states_available") == "1"
    if state and (state not in search.STATES or not available):
        raise ValueError("Choose an available card state.")
    csql, cargs = in_deck(deck, "c.deck")
    dsql, dargs = in_deck(deck, "d.deck")
    where = ""
    params = []
    if deck:
        where += " AND EXISTS (SELECT 1 FROM note_decks d WHERE d.guid=n.guid" + dsql + ")"
        params.extend(dargs)
    for t in exact_tags:
        where += " AND EXISTS (SELECT 1 FROM note_tags x WHERE x.guid=n.guid AND x.tag=?)"
        params.append(t)
    if state:
        where += (" AND EXISTS (SELECT 1 FROM card_states c WHERE c.guid=n.guid AND "
                  + search.STATES[state] + csql + ")")
        params.extend(cargs)
    all_notes, all_cards, groups = {}, {}, []

    def totals(notes, cards):
        counts = {"notes": len(notes), "cards": len(cards) if available else None}
        for label in ("mature", "suspended", "new"):
            counts[label] = sum(bool(r[label]) for r in cards.values()) if available else None
        return counts

    for key, tags in mapping.items():
        notes, cards = {}, {}
        for tag in tags:
            rows = con.execute(
                "SELECT n.guid,n.nid,c.card_id,(c.type=2 AND c.interval_days>=21) AS mature,"
                "c.queue=-1 AS suspended,c.type=0 AS new FROM note_tags t "
                "JOIN notes n ON n.guid=t.guid LEFT JOIN card_states c ON c.guid=n.guid" + csql
                + " WHERE t.tag=?" + where, [*cargs, tag, *params])
            for row in rows:
                notes[row["guid"]] = row["nid"]
                if row["card_id"] is not None:
                    cards[row["card_id"]] = row
        groups.append({"question_id": key, **totals(notes, cards)})
        all_notes.update(notes)
        all_cards.update(cards)
    nids = sorted(set(all_notes.values()))
    return {"groups": groups, "total": totals(all_notes, all_cards),
            "unresolved": [g["question_id"] for g in groups if not g["notes"]],
            "snapshot_at": meta.get("snapshot_at"), "deck": deck or meta.get("deck_name", ""),
            "anki_query": "nid:" + ",".join(map(str, nids)) if nids and all(nids) else None,
            "definition": "Distinct notes and their in-scope cards. Suspended overlaps other states. "
                          "Mature means a review interval of at least 21 days."}


class StudyTools:
    def __init__(self, service):
        self.service = service

    def question_block_stats(self, question_ids: list[str], tag_prefix: str, deck: str = "") -> dict[str, Any]:
        """Count notes, new, mature and suspended cards per numeric child tag and across a deduplicated block.
        Choose an exact tag_prefix with browse_tags. No question text or card content is returned.
        """
        with self.service.connect() as con:
            return block(con, id_tags(con, question_ids, tag_prefix), deck)

    def study_gaps(self, tag_prefix: str, deck: str = "", min_cards: int = 5,
                   include_suspended: bool = False, limit: int = 20) -> dict[str, Any]:
        """Rank immediate child tag branches by lowest mature-card share. Counts overlap across branches.
        Excludes suspended cards by default. This measures scheduling progress, not knowledge.
        """
        from .retrieval import bounded
        bounded(min_cards, 1, 1000000, "min_cards")
        bounded(limit, 1, 100, "limit")
        if not tag_prefix or tag_prefix.endswith("::"):
            raise ValueError("Choose a parent tag from browse_tags.")
        clause, args = in_deck(deck, "c.deck")
        if not include_suspended:
            clause += " AND c.queue!=-1"
        counts = defaultdict(dict)
        with self.service.connect() as con:
            snapshot = self._snapshot(con)
            start = tag_prefix + "::"
            for tag, cid, mature in con.execute(
                    "SELECT t.tag,c.card_id,c.type=2 AND c.interval_days>=21 FROM note_tags t "
                    "JOIN card_states c ON c.guid=t.guid WHERE t.tag>=? AND t.tag<?" + clause,
                    [start, tag_prefix + ":;", *args]):
                counts[start + tag[len(start):].split("::")[0]][cid] = bool(mature)
        rows = [{"tag": name, "cards": len(cards), "mature": sum(cards.values()),
                 "mature_percent": round(100 * sum(cards.values()) / len(cards), 2)}
                for name, cards in counts.items() if len(cards) >= min_cards]
        rows.sort(key=lambda r: (r["mature_percent"], -r["cards"], r["tag"]))
        return {"snapshot_at": snapshot, "groups": rows[:limit], "total_groups": len(rows),
                "deck": deck or self.service.deck_scope or "", "include_suspended": include_suspended}

    def find_leech_cards(self, deck: str = "", min_lapses: int = 8, limit: int = 20,
                         include_suspended: bool = False) -> dict[str, Any]:
        """Find cards by recorded lapse count, independent of the leech tag or deck settings.
        Returns card IDs, GUIDs, counts and an Anki search. Excludes suspended cards by default.
        """
        from .retrieval import bounded
        bounded(limit, 1, 100, "limit")
        bounded(min_lapses, 1, 1000000, "min_lapses")
        clause, args = in_deck(deck, "c.deck")
        if not include_suspended:
            clause += " AND c.queue!=-1"
        with self.service.connect() as con:
            snapshot = self._snapshot(con)
            rows = [dict(r) for r in con.execute(
                "SELECT card_id,guid,deck,lapses,reviews,queue FROM card_states c WHERE lapses>=?"
                + clause + " ORDER BY lapses DESC,card_id LIMIT ?", [min_lapses, *args, limit])]
        return {"snapshot_at": snapshot, "cards": rows, "min_lapses": min_lapses,
                "anki_query": "cid:" + ",".join(str(r["card_id"]) for r in rows) if rows else None}

    @staticmethod
    def _snapshot(con):
        meta = dict(con.execute("SELECT key,value FROM meta"))
        if meta.get("card_states_available") != "1":
            raise ValueError("Card statistics require a native collection snapshot.")
        return meta.get("snapshot_at")
