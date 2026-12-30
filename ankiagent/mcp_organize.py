"""Tag-based card routing. No Anki imports or collection writes in the MCP process."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
from typing import Any
import unicodedata

from pydantic import BaseModel, ConfigDict

from .live import apply_record
from .mcp_collection import fingerprint, inside, parents, read_source, tag_levels
from .retrieval import bounded, strings

WORKER = Path(__file__).with_name("native_moves.py")
LIFETIME = 600


class TagRule(BaseModel):
    """Match a tag and its descendants. All additional prefixes, if supplied, must also match."""
    model_config = ConfigDict(extra="forbid", strict=True)
    tag_prefix: str
    destination: str
    require_prefixes: list[str] | None = None


def prefixes(values):
    items = strings(values, "tag prefixes", 20)
    if any(any(c.isspace() for c in v) or "" in v.split("::") for v in items):
        raise ValueError("Use full tag paths from browse_tags, without wildcards or empty levels.")
    return {v.casefold() for v in items}


def validate_destination(name, scope):
    parts = name.split("::")
    if (not inside(name, scope) or len(name) > 500 or len(parts) > 30
            or any(not p or p != p.strip() or ':' in p or '"' in p for p in parts)
            or any(ord(c) < 32 for c in name) or unicodedata.normalize("NFC", name) != name):
        raise ValueError("Use an exact, in-scope destination deck path with valid :: separators.")


def atomic_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    temp.replace(path)


class Organizer:
    def __init__(self, service, python=None):
        self.service = service
        self.python = python
        self.root = service.db_path.parent / "deck-changes"
        self.lock = threading.Lock()
        self.plans = {}

    def _remember(self, plan):
        with self.lock:
            now = time.monotonic()
            self.plans = {k: v for k, v in self.plans.items() if v[0] > now}
            if len(self.plans) >= 5:
                self.plans.pop(next(iter(self.plans)))
            token = secrets.token_hex(16)
            self.plans[token] = (now + LIFETIME, plan)
            return token

    def _get(self, preview_id, consume=False):
        with self.lock:
            item = self.plans.pop(preview_id, None) if consume else self.plans.get(preview_id)
            if not item or item[0] <= time.monotonic():
                raise ValueError("Preview expired, was used or is unknown. Preview the change again.")
            return item[1]

    def _summary(self, plan, conflicts=None, **counts):
        moves = plan["moves"]
        destinations = Counter(m["to"] for m in moves)
        return {"preview_id": self._remember(plan) if moves else None,
                "expires_in_seconds": LIFETIME, "edits_enabled": bool(self.python),
                "cards_to_move": len(moves), "notes_to_move": len({m["nid"] for m in moves}),
                "destinations": dict(destinations), "new_decks": plan["new_decks"],
                "examples": moves[:5], "conflict_examples": (conflicts or [])[:5], **counts,
                "guidance": "No changes made. Inspect individual cards with inspect_deck_moves. "
                            "Obtain approval for this exact preview before applying. New deck presets "
                            "may affect future reviews. Undo restores card placement and keeps empty decks."}

    def preview_deck_moves(self, source_deck: str, rules: list[TagRule],
                           exclude_decks: list[str] | None = None,
                           exclude_tag_prefixes: list[str] | None = None,
                           include_suspended: bool = False,
                           create_missing_decks: bool = False) -> dict[str, Any]:
        """Preview tag-to-deck moves within one source subtree (empty means entire indexed scope).
        Each rule has tag_prefix, destination and optional require_prefixes (AND).
        Whole tag levels include descendants. Skip conflicting destinations, filtered cards, exclusions
        and by default suspended cards. Never move sibling cards outside the source or indexed scope.
        """
        bounded(len(rules), 1, 50, "number of rules")
        excluded = strings(exclude_decks, "exclude_decks", 50) if exclude_decks else []
        blocked = prefixes(exclude_tag_prefixes) if exclude_tag_prefixes else set()
        scope = self.service.deck_scope or ""
        with read_source(self.service) as (con, decks, identity):
            known = set(decks.values())
            if (source_deck and source_deck not in known) or set(excluded) - known:
                raise ValueError("Unknown source or excluded deck. Copy exact paths from browse_decks.")
            spellings = {n.casefold(): n for n in known}
            targets = []
            for rule in rules:
                validate_destination(rule.destination, scope)
                for path in parents(rule.destination):
                    if not inside(path, scope):
                        continue
                    if spellings.setdefault(path.casefold(), path) != path:
                        raise ValueError(f"Use exact deck capitalization for {path!r}.")
                if rule.destination not in known and not create_missing_decks:
                    raise ValueError(f"Missing deck {rule.destination!r}. Set create_missing_decks=true to preview creation.")
                targets.append((prefixes([rule.tag_prefix, *(rule.require_prefixes or [])]), rule.destination))
            moves, conflicts = [], []
            skipped = Counter()
            matched = [0] * len(targets)
            rows = con.execute("SELECT c.id,c.nid,c.did,c.odid,c.queue,n.guid,n.tags "
                               "FROM cards c JOIN notes n ON n.id=c.nid ORDER BY c.id")
            for row in rows:
                origin = decks.get(row["did"])
                if not origin or not inside(origin, source_deck):
                    continue
                levels = tag_levels(row["tags"])
                destinations = set()
                for i, (required, destination) in enumerate(targets):
                    if required <= levels:
                        destinations.add(destination)
                        matched[i] += 1
                if not destinations:
                    continue
                if blocked & levels or any(inside(origin, d) for d in excluded):
                    skipped["excluded"] += 1
                elif row["odid"]:
                    skipped["filtered"] += 1
                elif row["queue"] == -1 and not include_suspended:
                    skipped["suspended"] += 1
                elif len(destinations) > 1:
                    conflicts.append({"card_id": row["id"], "from": origin, "choices": sorted(destinations)})
                elif origin in destinations:
                    skipped["already_in_place"] += 1
                else:
                    moves.append({"card_id": row["id"], "nid": row["nid"], "guid": row["guid"],
                                  "from": origin, "to": destinations.pop(), "suspended": row["queue"] == -1})
        new = sorted({d for m in moves for d in parents(m["to"]) if inside(d, scope) and d not in known})
        plan = {"identity": identity, "moves": moves, "new_decks": new, "undo_of": None}
        return self._summary(plan, conflicts, source_deck=source_deck or scope,
                             skipped=dict(skipped), conflicting_cards=len(conflicts),
                             rule_matches_before_exclusions=matched)

    def inspect_deck_moves(self, preview_id: str, offset: int = 0, limit: int = 50) -> dict[str, Any]:
        """Page through the exact proposed cards. cid_query selects only this page in Anki."""
        bounded(offset, 0, 10**9, "offset")
        bounded(limit, 1, 100, "limit")
        moves = self._get(preview_id)["moves"]
        page = moves[offset:offset+limit]
        return {"cards": page, "total": len(moves),
                "cid_query": "cid:" + ",".join(str(m["card_id"]) for m in page) if page else None,
                "next_offset": offset+limit if offset+limit < len(moves) else None}

    def _history(self, change_id):
        if not re.fullmatch("[a-f0-9]{32}", change_id):
            raise ValueError("Invalid change ID.")
        path = self.root / change_id / "record.json"
        if not path.is_file():
            raise ValueError("Unknown change ID.")
        record = json.loads(path.read_text(encoding="utf-8"))
        if (record["collection"] != str(self.service.collection_path)
                or record["scope"] != (self.service.deck_scope or "")):
            raise ValueError("Change belongs to another collection or scope.")
        return record

    def deck_change_history(self, limit: int = 10) -> dict[str, Any]:
        """List recent local move batches, including backup paths and interrupted operations."""
        bounded(limit, 1, 50, "limit")
        changes = []
        for path in sorted(self.root.glob("*/record.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                record = self._history(path.parent.name)
            except ValueError:
                continue
            changes.append({k: v for k, v in record.items() if k not in ("moves", "identity", "collection", "deck_guard")})
            if len(changes) == limit:
                break
        return {"changes": changes}

    def preview_undo_deck_moves(self, change_id: str) -> dict[str, Any]:
        """Preview restoring original decks for a verified batch. Leaves created decks intact."""
        record = self._history(change_id)
        if record["status"] != "applied":
            raise ValueError("Only verified applied changes can be reversed.")
        moves = []
        with read_source(self.service) as (con, decks, identity):
            if identity[:2] != record["identity"][:2]:
                raise ValueError("The collection file was replaced. Review the saved backup.")
            if any(decks.get(did) != name for name, did in record.get("deck_guard", {}).items()):
                raise ValueError("Deck identity changed. Cannot safely reverse this batch.")
            for old in record["moves"]:
                row = con.execute("SELECT c.nid,c.did,c.odid,c.queue,n.guid FROM cards c "
                                  "JOIN notes n ON n.id=c.nid WHERE c.id=?", (old["card_id"],)).fetchone()
                if (not row or row["nid"] != old["nid"] or row["guid"] != old["guid"] or row["odid"]
                        or decks.get(row["did"]) != old["to"] or old["from"] not in decks.values()):
                    raise ValueError("Cards or decks have changed since the move. Cannot safely reverse this batch.")
                moves.append({**old, "from": old["to"], "to": old["from"], "suspended": row["queue"] == -1})
        return self._summary({"identity": identity, "moves": moves, "new_decks": [], "undo_of": change_id})

    def apply_deck_moves(self, preview_id: str, approved_card_count: int, confirmed: bool) -> dict[str, Any]:
        """WRITE. Only after explicit user approval of this exact preview and count. Pause reviews with Live enabled or quit Anki.
        Apply once, with a native backup. For uncertain outcomes check deck_change_history before retrying.
        """
        if not self.python or confirmed is not True:
            raise ValueError("Editing must be enabled and this exact preview explicitly approved.")
        plan = self._get(preview_id, consume=True)
        if approved_card_count != len(plan["moves"]):
            raise ValueError("Approved count differs. Preview again.")
        source = self.service.collection_path
        if fingerprint(source) != plan["identity"]:
            raise ValueError("Collection changed. Pause reviews and preview again.")
        change_id = secrets.token_hex(16)
        folder = self.root / change_id
        folder.mkdir(mode=0o700, parents=True)
        record = dict(plan, collection=str(source), scope=self.service.deck_scope or "",
                      change_id=change_id, card_count=len(plan["moves"]), created_at=time.time(),
                      status="pending", backup_dir=str(folder))
        path = folder / "record.json"
        atomic_json(path, record)
        try:
            live = getattr(self.service, "live", False) and apply_record(path, record)
            if not live:
                result = subprocess.run([self.python, "-I", str(WORKER), str(path)], capture_output=True,
                                        text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"Outcome uncertain for {change_id}. Check deck_change_history before retrying.") from exc
        saved = self._history(change_id)
        if (not live and result.returncode) or saved["status"] != "applied":
            message = saved.get("error", "Outcome uncertain. Check the collection and backup before retrying.")
            raise ValueError(f"Batch {change_id} ({saved['status']}): {message}")
        response = {"change_id": change_id, "backend": "live" if live else "native", "cards_moved": len(plan["moves"]),
                    "backup_dir": str(folder), "undo_of": plan["undo_of"], "status": "applied"}
        try:
            status = self.service.status(refresh=True)
            response["index_current"] = status["source_changed"] is False
        except Exception:
            response.update(index_current=False, warning="Moves verified. Refresh collection_status. Do not reapply.")
        return response
