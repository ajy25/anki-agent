"""Native runtime entry point. Reads and previews run against disposable SQLite snapshots."""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import secrets
import sys
import unicodedata

from anki.collection import Collection

# -I excludes the script directory. Only load helpers beside this installed script.
if __package__:
    from .native_moves import (
        check_source, chunks, digest, move_cards, save, schedule, verified_backup, verify_schedule,
    )
    from . import native_material
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from native_moves import (
        check_source, chunks, digest, move_cards, save, schedule, verified_backup, verify_schedule,
    )
    import native_material


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def inside(name, scope):
    return not scope or name == scope or name.startswith(scope + "::")


def levels(tags):
    result = set()
    for tag in tags:
        tag = tag.casefold()
        while tag and tag not in result:
            result.add(tag)
            tag = tag.rpartition("::")[0]
    return result


def valid_tags(tags):
    for tag in tags:
        require(
            tag and len(tag) <= 500 and all(tag.split("::")) and not re.search(r'[\s\x00-\x1f<>"*]', tag),
            "Invalid tag. Use exact full paths.",
        )
    return tags


def page(rows, t):
    start, size = t["offset"], t["limit"]
    return rows[start : start + size], (start + size if start + size < len(rows) else None)


def query(key, ids):
    return key + ":" + ",".join(map(str, ids)) if ids else None


def phase(kind, interval):
    return ("new", "learning", "mature" if interval >= 21 else "young", "relearning")[kind]


def state(col, cid):
    s = col.card_stats_data(cid)
    return dict(
        stability=s.memory_state.stability if s.HasField("memory_state") else None,
        difficulty=s.memory_state.difficulty if s.HasField("memory_state") else None,
        retrievability=s.fsrs_retrievability if s.HasField("fsrs_retrievability") else None,
        desired_retention=s.desired_retention if s.HasField("desired_retention") else None,
    )


class Session:
    def __init__(self, col, task):
        self.col, self.t = col, task
        self.scope = task["scope"]
        self.decks = {d.id: d.name for d in col.decks.all_names_and_ids() if inside(d.name, self.scope)}
        self.normal = {
            d.name: d.id for d in col.decks.all_names_and_ids(include_filtered=False) if d.id in self.decks
        }
        self.configs = {x["id"]: x for x in col.decks.all_config()}
        self.presets = {
            name: self.configs[col.decks.get(did)["conf"]]["name"] for name, did in self.normal.items()
        }
        self.today = col.sched.today
        self.cutoff = col.sched.day_cutoff
        self.new = set()
        self.rename_paths = None
        self.skipped = Counter()
        self.conflicts = []
        self.siblings = set()
        self.media = {}
        require(not self.scope or self.scope in self.normal, "Expected a normal configured deck.")

    def validate_path(self, name):
        parts = name.split("::")
        require(
            inside(name, self.scope)
            and 0 < len(name) <= 500
            and len(parts) <= 30
            and all(p and p.strip() == p and not re.search(r'[:<>"\x00-\x1f]', p) for p in parts)
            and unicodedata.normalize("NFC", name) == name,
            "Invalid or out-of-scope destination.",
        )
        return parts

    def destination(self, name, create):
        parts = self.validate_path(name)
        for i in range(1, len(parts) + 1):
            path = "::".join(parts[:i])
            if not inside(path, self.scope):
                continue
            if path not in self.normal:
                require(
                    create
                    and not self.col.decks.by_name(path)
                    and not any(p != path and p.casefold() == path.casefold() for p in self.new),
                    "Unknown, differently capitalized or filtered deck: " + path,
                )
                self.new.add(path)
        return name

    def preset(self, name):
        return self.presets.get(name, self.configs[1]["name"])

    def inspect(self):
        t = self.t
        names = sorted(n for n in self.normal if inside(n, t["deck"]))
        rows, nxt = page(names, t)
        models = []
        for m in self.col.models.all():
            if t["model"] and m["name"] != t["model"]:
                continue
            info = dict(
                model=m["name"],
                cloze=bool(m["type"]),
                fields=[f["name"] for f in m["flds"]],
                templates=[x["name"] for x in m["tmpls"]],
                requirements=m.get("req"),
            )
            if t["model"]:
                info["templates"] = [{k: x[k] for k in ("name", "qfmt", "afmt")} for x in m["tmpls"]]
            models.append(info)
        return dict(
            models=models,
            presets=[
                dict(
                    name=x["name"],
                    desired_retention=x.get("desiredRetention"),
                    leech_threshold=x["lapse"]["leechFails"],
                )
                for x in self.configs.values()
            ],
            decks=[dict(deck=n, preset=self.preset(n)) for n in rows],
            total=len(names),
            next_offset=nxt,
        )

    def select(self):
        t, col = self.t, self.col
        f = t["criteria"]
        for key, values in f.items():
            if isinstance(values, (list, dict, str)):
                require(
                    values
                    and (not isinstance(values, list) or all(values))
                    and (not isinstance(values, str) or values.strip())
                    and (not isinstance(values, dict) or all(x.strip() for x in values.values())),
                    "Empty filter: " + key,
                )
        sets = {k: set(v) for k, v in f.items() if isinstance(v, list)}
        for key in ("tags", "require_tags", "exclude_tags"):
            sets[key] = {x.casefold() for x in valid_tags(sets.get(key, []))}
        for key in ("decks", "exclude_decks"):
            require(not sets.get(key, set()).difference(self.decks.values()), "Unknown deck filter.")
        allow = set(t["ids"]) if t["ids"] is not None else None
        if "card_ids" in sets:
            allow = sets["card_ids"] if allow is None else allow & sets["card_ids"]
        if "browser" in f:
            found = set(col.find_cards(f["browser"]))
            allow = found if allow is None else allow & found
        if "exclude_browser" in f:
            sets.setdefault("exclude_cards", set()).update(col.find_cards(f["exclude_browser"]))
        if "missed_within_days" in f:
            import time

            since = int((time.time() - 86400 * f["missed_within_days"]) * 1000)
            missed = set(
                col.db.list(
                    "select distinct cid from revlog where id>=? and ease=1 and type in (0,1,2,3)", since
                )
            )
            allow = missed if allow is None else allow & missed
        clauses = []
        if allow is not None:
            clauses.append("c.id in (" + ",".join(str(int(i)) for i in allow) + ")")
        if "note_ids" in sets:
            clauses.append("c.nid in (" + ",".join(str(int(i)) for i in sets["note_ids"]) + ")")
        sql = (
            "select c.id,c.nid,c.did,c.ord,c.type,c.queue,c.ivl,c.lapses,c.due,c.odid,n.guid,"
            + ("n.tags" if any(sets[k] for k in ("tags", "require_tags", "exclude_tags")) else "''")
            + " from cards c join notes n on n.id=c.nid "
            + ("where " + " and ".join(clauses) if clauses else "")
            + " order by c.id"
        )
        ids, cards = [], []
        for cid, nid, did, ordinal, kind, queue, ivl, lapses, due, odid, guid, tags in col.db.all(sql):
            deck = self.decks.get(did)
            if not deck or (odid and odid not in self.decks):
                continue
            if any(
                key in sets and val not in sets[key]
                for key, val in (("guids", guid), ("ordinals", ordinal + 1), ("phases", phase(kind, ivl)))
            ):
                continue
            if any(
                val in sets.get(key, ())
                for key, val in (("exclude_cards", cid), ("exclude_notes", nid), ("exclude_guids", guid))
            ):
                continue
            if (
                "decks" in sets
                and not any(inside(deck, d) for d in sets["decks"])
                or any(inside(deck, d) for d in sets.get("exclude_decks", ()))
            ):
                continue
            if tags or sets["tags"] or sets["require_tags"]:
                paths = levels(tags.split())
                if (
                    (sets["tags"] and not paths & sets["tags"])
                    or paths & sets["exclude_tags"]
                    or not sets["require_tags"] <= paths
                ):
                    continue
            if (
                "suspended" in f
                and (queue == -1) != f["suspended"]
                or not f.get("min_lapses", 0) <= lapses <= f.get("max_lapses", 10**12)
            ):
                continue
            delta = self.due(queue, due, odid)
            if ("due_from_days" in f or "due_through_days" in f) and (
                delta is None
                or not f.get("due_from_days", -(10**9)) <= delta <= f.get("due_through_days", 10**9)
            ):
                continue
            if "fields" in f:
                note = col.get_note(nid)
                if not all(k in note and v.casefold() in note[k].casefold() for k, v in f["fields"].items()):
                    continue
            if "recall_below" in f:
                recall = state(col, cid)["retrievability"]
                if recall is None or recall >= f["recall_below"]:
                    continue
            ids.append(cid)
            if not t["offset"] < len(ids) <= t["offset"] + t["limit"]:
                continue
            row = dict(card_id=cid, note_id=nid, guid=guid, ordinal=ordinal + 1)
            if not t["ids_only"]:
                row.update(
                    deck=deck,
                    phase=phase(kind, ivl),
                    queue=queue,
                    suspended=queue == -1,
                    filtered=bool(odid),
                    interval_days=ivl,
                    lapses=lapses,
                    due_in_days=delta,
                )
            if t["fields"]:
                note = col.get_note(nid)
                row["fields"] = {k: note[k] for k in t["fields"] if k in note}
            if t["render"]:
                card = col.get_card(cid)
                row.update(question_html=card.question(), answer_html=card.answer(), fsrs=state(col, cid))
            cards.append(row)
        _, nxt = page(ids, t)
        return dict(
            _ids=ids,
            cards=cards,
            next_offset=nxt,
            page_cid_query=query("cid", [x["card_id"] for x in cards]),
            page_nid_query=query("nid", dict.fromkeys(x["note_id"] for x in cards)),
            unmatched_card_ids=sorted(sets.get("card_ids", set()).difference(ids))[:100],
        )

    def due(self, queue, due, odid):
        if not odid and queue in (2, 3):
            return due - self.today
        if not odid and queue == 1:
            return (due - self.cutoff) // 86400 + 1
        return None

    def check_card(self, c):
        require(not c.odid and self.decks.get(c.did) in self.normal, "Filtered or out-of-scope card.")

    def card_snapshot(self, c):
        self.check_card(c)
        return dict(
            deck=self.decks[c.did],
            nid=c.nid,
            ordinal=c.ord + 1,
            suspended=c.queue == -1,
            flag=c.user_flag(),
            guid=c.note().guid,
        )

    def note_snapshot(self, note):
        for c in note.cards():
            self.check_card(c)
        return dict(guid=note.guid, fields=dict(note.items()), tags=sorted(note.tags))

    def edit(self):
        ops = self.t["changes"]
        require(not (ops["destination"] is not None and ops["rules"]), "Choose a destination or rules.")
        require(ops["destination"] != "", "Empty destination.")
        rules = [(levels_required(r), r["destination"]) for r in ops["rules"]]
        include = ops["include_suspended"] or ops["suspend"] is False
        ids = set(self.t["ids"])
        overrides = dict(ops["overrides"])
        cards, notes = {}, {}
        add, remove = [valid_tags(ops[k]) for k in ("add_tags", "remove_tags")]
        require(not {x.casefold() for x in add} & {x.casefold() for x in remove}, "Contradictory tags.")
        require(not ops["set_fields"].keys() & ops["append_fields"].keys(), "Choose set or append per field.")
        note_ops = add or remove or ops["set_fields"] or ops["append_fields"]
        eligible = set()
        for cid in sorted(ids):
            c = self.col.get_card(cid)
            if c.odid or self.decks.get(c.did) not in self.normal:
                self.skipped["filtered"] += 1
                continue
            if c.queue == -1 and not include:
                self.skipped["suspended"] += 1
                continue
            before = self.card_snapshot(c)
            after = before.copy()
            target = ops["destination"]
            if rules:
                paths = levels(c.note().tags)
                options = list(dict.fromkeys(dst for required, dst in rules if required <= paths))
                if not options:
                    self.skipped["unmatched"] += 1
                    continue
                if str(cid) in overrides:
                    target = overrides.pop(str(cid))
                    require(target in options, "Override must choose a matching rule.")
                elif len(options) > 1 and ops["precedence"] == "skip":
                    self.conflicts.append(dict(card_id=cid, choices=options))
                    continue
                else:
                    target = options[0]
            eligible.add(cid)
            if target is not None:
                after["deck"] = self.destination(target, ops["create_missing_decks"])
                if before["deck"] == target:
                    self.skipped["already_in_place"] += 1
            if ops["flag"] is not None:
                after["flag"] = ops["flag"]
            if ops["suspend"] is not None:
                require(c.queue >= -1, "Unbury buried cards in Anki first.")
                after["suspended"] = ops["suspend"]
            if before != after:
                cards[str(cid)] = [before, after]
            if note_ops and str(c.nid) not in notes:
                n = c.note()
                old = self.note_snapshot(n)
                for tag in remove:
                    n.tags = [x for x in n.tags if x.casefold() != tag.casefold()]
                for tag in add:
                    if tag.casefold() not in {x.casefold() for x in n.tags}:
                        n.tags.append(tag)
                for k, v in ops["set_fields"].items():
                    n[k] = v
                for k, v in ops["append_fields"].items():
                    n[k] += v
                new = self.note_snapshot(n)
                if old != new:
                    notes[str(c.nid)] = [old, new]
        require(not overrides, "Unused override: check selected cards and rules.")
        for nid in notes:
            self.siblings.update(set(self.col.get_note(int(nid)).card_ids()) - eligible)
        require(
            not self.siblings or ops["allow_siblings"],
            f"NOTE_SCOPE: {len(self.siblings)} additional siblings affected. Inspect and set allow_siblings=true.",
        )
        return dict(cards=cards, notes=notes)

    def rename_plan(self, items):
        """Resolve original paths to final paths before touching any deck."""
        targets = {}
        for op in items:
            require(op["action"] == "rename", "Submit renames separately from creates and presets.")
            name, value = op["deck"], op["value"]
            require(name in self.normal and name != self.scope, "Select a normal deck below the configured root.")
            require(name not in targets, "Duplicate rename source: " + name)
            self.validate_path(value)
            require(name != value, "Deck already has that name: " + name)
            if self.t["action"] != "reverse":
                require(not value.casefold().startswith(name.casefold() + "::"), "Cannot nest a deck inside itself.")
            targets[name] = value

        # An explicit child rename overrides the inherited prefix. Each deck
        # belongs to exactly one edit, even when a parent is also renamed.
        children = defaultdict(list)
        final = {}
        for did, name in self.decks.items():
            root = name
            while root and root not in targets:
                root = root.rpartition("::")[0]
            if not root:
                final[did] = name
                continue
            require(name in self.normal, "Cannot rename a subtree containing filtered decks.")
            final[did] = targets[root] + name[len(root):]
            self.validate_path(final[did])
            if root != name:
                children[root].append(name)

        occupied = {name.casefold() for did, name in self.decks.items() if final[did] == name}
        for did, path in final.items():
            if path == self.decks[did]:
                continue
            require(path.casefold() not in occupied, "Duplicate or occupied rename destination: " + path)
            occupied.add(path.casefold())
        parents = {final[did] for did in self.normal.values()}
        for value in targets.values():
            parent = value.rpartition("::")[0]
            require(not parent or parent in parents, "Missing or filtered destination parent: " + parent)

        self.rename_paths = final
        edits = []
        for name, value in targets.items():
            descendants = sorted(children[name])
            edit = dict(action="rename", deck=name, before=name, after=value, children=descendants)
            # Keep single-rename previews compatible with earlier Live add-ons.
            if len(items) > 1:
                edit["deck_ids"] = [self.normal[n] for n in [name, *descendants]]
            edits.append(edit)
        return dict(decks=edits)

    def deck_plan(self):
        if any(op["action"] == "rename" for op in self.t["items"]):
            return self.rename_plan(self.t["items"])
        edits = []
        names = set()
        for op in self.t["items"]:
            name, value = op["deck"], op["value"]
            if op["action"] == "create":
                self.destination(name, True)
                continue
            require(name in self.normal, "Select a normal existing deck.")
            require(
                value in self.presets.values() or any(x["name"] == value for x in self.configs.values()),
                "Unknown preset. Use inspect_collection.",
            )
            for path in sorted(self.normal):
                if path == name or op["recursive"] and inside(path, name):
                    require(path not in names, "Overlapping preset requests.")
                    names.add(path)
                    if self.preset(path) != value:
                        edits.append(
                            dict(action="preset", deck=path, before=self.preset(path), after=value)
                        )
                    else:
                        self.skipped["already_in_place"] += 1
        return dict(decks=edits)


def levels_required(rule):
    return {x.casefold() for x in valid_tags([rule["tag_prefix"], *rule["require_prefixes"]])}


def validate_fields(note, expected=None):
    native_material.validate_note(note, expected, existing=True)


def plan_changes(s):
    op, col = s.t["action"], s.col
    if op == "edit":
        plan = s.edit()
    elif op == "decks":
        plan = s.deck_plan()
    elif op == "author":
        plan = native_material.author(s)
    else:
        require(op == "reverse", "Unknown edit.")
        plan = s.t["plan"]
        # A deck may have been moved away and replaced at the same path,
        # especially when a move left the original source empty.
        for name, did in s.t.get("deck_guard", {}).items():
            require(s.normal.get(name) == did, "Deck identity changed. Cannot reverse.")
        decks = plan.get("decks", [])
        if any(d["action"] == "rename" for d in decks):
            reverse = s.rename_plan([dict(d, value=d["after"]) for d in decks])["decks"]
            for expected, current in zip(decks, reverse):
                # Older journals tracked subtree names but did not store IDs.
                if "deck_ids" not in expected:
                    current.pop("deck_ids", None)
                require(expected == current, "Deck subtree changed. Cannot reverse.")
        else:
            for d in decks:
                require(
                    s.presets.get(d["deck"]) == d["before"]
                    and d["after"] in [x["name"] for x in s.configs.values()],
                    "Preset changed.",
                )
        for old, new in plan.get("cards", {}).values():
            s.destination(new["deck"], False)
    cards, notes = plan.get("cards", {}), plan.get("notes", {})
    ids = set(map(int, cards))
    changed_notes = set(map(int, notes))
    for key, (old, new) in cards.items():
        c = col.get_card(int(key))
        require(s.card_snapshot(c) == old, "Card changed since the operation.")
        changed_notes.add(c.nid)
    siblings = {}
    for key, (old, new) in notes.items():
        n = col.get_note(int(key))
        require(s.note_snapshot(n) == old, "Note changed since the operation.")
        siblings[key] = sorted(n.card_ids())
        ids.update(siblings[key])
        if old["fields"] != new["fields"]:
            for name, value in new["fields"].items():
                n[name] = value
            if op == "edit":
                native_material.safe_change(s, old["fields"], new["fields"])
            validate_fields(n, len(siblings[key]))
    deck_ids = set()
    for d in plan.get("decks", []):
        deck_ids.update(s.normal[path] for path in [d["deck"], *d.get("children", [])])
    for part in chunks(deck_ids):
        ids.update(col.db.list("select id from cards where did in (" + part + ")"))
    if s.rename_paths is not None:
        s.rename_state = rename_state(col, deck_ids)
    before = schedule(col, ids)
    if op == "reverse":
        require(s.t["guard"] == digest(before), "Scheduling or reviews changed. Undo refused.")
    details = [dict(action="create", deck=d, preset=s.preset(d)) for d in sorted(s.new)]
    details.extend(plan.get("decks", []))
    differences = Counter()
    for cid, (a, b) in cards.items():
        p, q = s.preset(a["deck"]), s.preset(b["deck"])
        if p != q:
            differences[p + " → " + q] += 1
        details.append(dict(card_id=int(cid), before=a, after=b, presets=[p, q]))
    details.extend(
        dict(note_id=int(k), before=a, after=b, affects_cards=siblings[k]) for k, (a, b) in notes.items()
    )
    details.extend(plan.get("add", []))
    counts = dict(
        cards=len(ids) + sum(x["expected_cards"] for x in plan.get("add", [])),
        notes=len(notes) + len(plan.get("add", [])),
        decks=len(s.new) + len(plan.get("decks", [])),
        media=len(s.media),
    )
    summary = dict(
        destinations=dict(Counter(b["deck"] for a, b in cards.values() if a["deck"] != b["deck"])),
        affected_presets=dict(Counter(d["after"] for d in plan.get("decks", []) if d["action"] == "preset")),
        skipped=dict(s.skipped),
        conflicts=len(s.conflicts),
        conflict_examples=s.conflicts[:5],
        preset_differences=dict(differences),
        extra_siblings=len(s.siblings),
        sibling_examples=sorted(s.siblings)[:10],
        new_decks=sorted(s.new),
        existing_notes_affected=len(changed_notes),
        media_files=sorted(s.media),
        undo_limit="New notes, media and decks are retained. Presets affect future scheduling.",
    )
    result = dict(
        counts=counts,
        details=details,
        summary=summary,
        conflicts=s.conflicts,
        digest=digest([details, counts, summary, before, s.conflicts]),
    )
    return plan, result, before, siblings


def rename_state(col, deck_ids):
    """A rename must leave presets, card placement and flags unchanged."""
    presets = {did: col.decks.get(did)["conf"] for did in deck_ids}
    cards = []
    for part in chunks(deck_ids):
        cards.extend(col.db.all("select id, did, flags from cards where did in (" + part + ") order by id"))
    return presets, digest(cards)


def run_renames(s, edits, checkpoint):
    # Swaps, chains and nested renames need the old paths freed first.
    # Detach children first and install final parents first, always by ID.
    existing = {name.casefold() for name in s.decks.values()}
    unchanged = {name for did, name in s.decks.items() if s.rename_paths[did] == name}
    unchanged.add("")
    dependent = any(
        d["after"].casefold() in existing
        or d["after"].rpartition("::")[0] not in unchanged
        or d["before"].rpartition("::")[0] not in unchanged
        for d in edits
    )
    if dependent:
        prefix = (s.scope + "::" if s.scope else "") + "AnkiAgent-" + secrets.token_hex(12)
        for i, d in enumerate(sorted(edits, key=lambda d: d["before"].count("::"), reverse=True)):
            temporary = f"{prefix}-{i}"
            require(not s.col.decks.by_name(temporary), "Temporary rename path is occupied.")
            s.col.decks.rename(s.normal[d["before"]], temporary)
            checkpoint()
    for d in sorted(edits, key=lambda d: d["after"].count("::")):
        s.col.decks.rename(s.normal[d["before"]], d["after"])
        checkpoint()


def run_edits(s, plan, checkpoint):
    col = s.col
    for name in sorted(s.new):
        did = col.decks.add_normal_deck_with_name(name).id
        checkpoint()
        require(col.decks.get(did)["name"] == name, "Anki normalized a deck name.")
        s.decks[did] = name
        s.normal[name] = did
        config = col.decks.config_dict_for_deck_id(did)
        require(config["name"] == s.preset(name), "New deck inherited a different preset.")
    decks = plan.get("decks", [])
    if s.rename_paths is not None:
        run_renames(s, decks, checkpoint)
    else:
        for d in decks:
            deck = col.decks.by_name(d["deck"])
            deck["conf"] = next(k for k, v in s.configs.items() if v["name"] == d["after"])
            col.decks.update_dict(deck)
            checkpoint()
    s.fsrs_resets = set()
    groups = defaultdict(list)
    for cid, (a, b) in plan.get("cards", {}).items():
        for field in ("deck", "flag", "suspended"):
            if a[field] != b[field]:
                groups[field, b[field]].append(int(cid))
    for (attr, value), batch in groups.items():
        if attr == "deck":
            s.fsrs_resets.update(move_cards(col, batch, s.normal[value], checkpoint))
            continue
        if attr == "flag":
            col.set_user_flag_for_cards(value, batch)
        elif value:
            col.sched.suspend_cards(batch)
        else:
            col.sched.unsuspend_cards(batch)
        checkpoint()
    updates = []
    for nid, (_, target) in plan.get("notes", {}).items():
        note = col.get_note(int(nid))
        for k, v in target["fields"].items():
            note[k] = v
        note.tags = target["tags"]
        updates.append(note)
    if updates:
        col.update_notes(updates)
        checkpoint()
    for item in plan.get("add", []):
        note = col.new_note(col.models.by_name(item["model"]))
        note.guid = item["guid"]
        note.tags = item["tags"]
        for k, v in item["fields"].items():
            note[k] = v
        col.add_note(note, s.normal[item["deck"]])
        checkpoint()
        stored = col.get_note(note.id)
        require(
            stored.guid == item["guid"]
            and dict(stored.items()) == item["fields"]
            and sorted(stored.tags) == item["tags"],
            "Authored note verification failed.",
        )
        require(
            len(note.card_ids()) == item["expected_cards"]
            and all(c.did == s.normal[item["deck"]] for c in note.cards()),
            "Unexpected card count or template deck override.",
        )
        native_material.check_render(note)
        s.added.append(note.id)


def verify(s, plan, before, siblings, after):
    side, col = int(after), s.col
    for name in s.new:
        require(bool(col.decks.by_name(name)) == after, "Deck creation mismatch.")
    if s.rename_paths is not None:
        expected = s.rename_paths if after else s.decks
        actual = {d.id: d.name for d in col.decks.all_names_and_ids() if inside(d.name, s.scope)}
        require(expected == actual, "Rename mismatch.")
        require(rename_state(col, s.rename_state[0]) == s.rename_state, "Rename changed preset or card placement.")
    else:
        for d in plan.get("decks", []):
            val = d["after"] if after else d["before"]
            require(col.decks.config_dict_for_deck_id(s.normal[d["deck"]])["name"] == val, "Preset mismatch.")
    cards = plan.get("cards", {})
    for cid, pair in cards.items():
        require(s.card_snapshot(col.get_card(int(cid))) == pair[side], "Card state mismatch.")
    for nid, pair in plan.get("notes", {}).items():
        n = col.get_note(int(nid))
        require(
            s.note_snapshot(n) == pair[side] and sorted(n.card_ids()) == siblings[nid],
            "Field, tag, or sibling card change detected.",
        )
        if after and pair[0]["fields"] != pair[1]["fields"]:
            native_material.check_render(n)
    if not after:
        for item in plan.get("add", []):
            require(not col.db.scalar("select 1 from notes where guid=?", item["guid"]), "New note remains.")
        return verify_schedule(col, before)
    toggled = {int(cid) for cid, (a, b) in cards.items() if a["suspended"] != b["suspended"]}
    return verify_schedule(col, before, s.fsrs_resets, toggled)


def inverse(s, plan, guard):
    edits = {}
    paths = {state["deck"] for pair in plan.get("cards", {}).values() for state in pair}
    for key in ("cards", "notes"):
        if plan.get(key):
            edits[key] = {k: [b, a] for k, (a, b) in plan[key].items()}
    for d in plan.get("decks", []):
        paths.add(d["deck"])
        paths.update(d.get("children", []))
        rev = dict(d, before=d["after"], after=d["before"])
        if d["action"] == "rename":
            rev.update(deck=d["after"], children=[d["after"] + n[len(d["deck"]) :] for n in d["children"]])
        edits.setdefault("decks", []).append(rev)
    if not edits:
        return None
    # Store the final path with the original ID, without changing preview
    # details or the digest expected by earlier versions of the Live add-on.
    final = s.rename_paths or s.decks
    deck_guard = {final[s.normal[name]]: s.normal[name] for name in paths}
    return dict(action="reverse", plan=edits, guard=guard, deck_guard=deck_guard)


def mutate(s, path=None, record=None):
    col = s.col
    s.added = []
    plan, result, before, siblings = plan_changes(s)
    if record is not None:
        require(
            result["digest"] == record["expected"] and result["counts"] == record["counts"],
            "Changed selection, content, media or destination. Preview again.",
        )
        backup = verified_backup(col, path.parent)
        with backup.open("rb") as stream:
            record["backup_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        save(path, record, "in_progress")
    anchor = col.add_custom_undo_entry("AnkiAgent batch")
    try:
        require(not Path(col.media.dir()).is_symlink() or not s.media, "Refusing linked media directory.")
        for name, data in s.media.items():
            dest = Path(col.media.dir()) / name
            require(
                not dest.is_symlink() and (not dest.exists() or dest.read_bytes() == data),
                "Media name conflict.",
            )
            require(
                col.media.write_data(name, data) == name and dest.read_bytes() == data,
                "Media verification failed.",
            )
        run_edits(s, plan, lambda: col.merge_undo_entries(anchor))
        guard = verify(s, plan, before, siblings, True)
        if result["summary"]["destinations"]:
            result["summary"]["fsrs_recomputations"] = len(s.fsrs_resets)
        if record is not None:
            record["inverse"] = inverse(s, plan, guard)
            record["created_note_ids"] = s.added
    except Exception as exc:
        if record is not None:
            try:
                if col.undo_status().last_step != anchor:
                    col.merge_undo_entries(anchor)
                require(col.undo_status().last_step == anchor, "Undo marker changed.")
                col.undo()
                verify(s, plan, before, siblings, False)
            except Exception:
                save(
                    path,
                    record,
                    "uncertain",
                    "Rollback not verified. Inspect the backup before further edits.",
                )
            else:
                save(path, record, "rolled_back", f"Original records verified. Added media may remain. {exc}")
        raise
    return result


def write(path):
    record = json.loads(path.read_text())
    require(record["status"] == "pending", "Already processed.")
    try:
        check_source(record)
        col = Collection(record["collection"])
        try:
            task = dict(record["task"], scope=record["scope"], inbox=record["inbox"], media=col.media.dir())
            mutate(Session(col, task), path, record)
        finally:
            col.close()
        source = Path(record["collection"])
        st = source.stat()
        signature = {"database": [st.st_mtime_ns, st.st_size]}
        wal = Path(str(source) + "-wal")
        if wal.exists() and wal.stat().st_size:
            signature["-wal"] = [wal.stat().st_mtime_ns, wal.stat().st_size]
        record["after_identity"] = [st.st_dev, st.st_ino, signature]
        save(path, record, "applied")
    except Exception as exc:
        if record["status"] == "pending":
            save(path, record, "rejected", str(exc))
        elif record["status"] == "in_progress":
            save(path, record, "uncertain", "Check backup and collection before retrying.")
        return 1
    return 0


def read(path):
    task = json.loads(path.read_text())
    try:
        col = Collection(str(path.parent / "collection.anki2"))
        try:
            session = Session(col, task)
            op = task["action"]
            if op == "inspect":
                result = session.inspect()
            elif op == "select":
                result = session.select()
            elif op in ("report", "audit", "match"):
                from native_study import analyze

                result = analyze(session, state, phase, query, levels)
            elif op == "package":
                result = native_material.package(session, mutate)
            else:
                result = mutate(session)
        finally:
            col.close()
    except Exception as exc:
        result = {"error": f"INVALID_REQUEST: {str(exc)[:500]} Check inputs and retry the preview."}
    (path.parent / "result.json").write_text(json.dumps(result))


if __name__ == "__main__":
    request = Path(sys.argv[1]).resolve()
    if sys.argv[2:] == ["--apply"]:
        sys.exit(write(request))
    read(request)
