"""Measured history, lexical objective matching and mechanical note-quality checks."""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
import hashlib
import json
from math import ceil, hypot, isfinite
from pathlib import Path
import re
from statistics import median

from native_material import Markup, malformed, plain, content


def percent(p, n):
    return round(100 * p / n, 2) if n else None


def metrics(logs):
    answers, first, elapsed = Counter(), {}, []
    for day, cid, ease, kind, ms, prev in logs:
        answers[ease] += 1
        elapsed.append(ms)
        if kind == 1 and prev > 0:
            first.setdefault((day, cid), (prev, ease))

    def retention(lo, hi):
        eligible = [e for p, e in first.values() if lo <= p < hi]
        passed = sum(e > 1 for e in eligible)
        return dict(attempts=len(eligible), passed=passed, percent=percent(passed, len(eligible)))

    n = len(logs)
    return dict(
        answers=n,
        again=answers[1],
        hard=answers[2],
        good=answers[3],
        easy=answers[4],
        recorded_minutes=round(sum(elapsed) / 60000, 2),
        mean_seconds=round(sum(elapsed) / n / 1000, 2) if n else None,
        median_seconds=median(elapsed) / 1000 if n else None,
        all_answer_pass_percent=percent(n - answers[1], n),
        first_attempt=retention(1, 10**9),
        young=retention(1, 21),
        mature=retention(21, 10**9),
    )


def history(s, ids, days):
    today = date.today()
    start = today - timedelta(days=days - 1)
    since = int(datetime.combine(start, time.min).timestamp() * 1000)
    until = int(datetime.now().timestamp() * 1000)
    sql = (
        "select id,cid,ease,type,time,lastIvl from revlog where id between ? and ? "
        "and ease between 1 and 4 and type in (0,1,2,3) order by id"
    )
    logs = [
        (datetime.fromtimestamp(ts / 1000).date(), cid, e, k, ms, p)
        for ts, cid, e, k, ms, p in s.col.db.all(sql, since, until)
        if cid in ids
    ]
    return logs, start


def report(s, rows, state):
    t = s.t
    selected = {x[0] for x in rows}
    logs, start = history(s, selected, t["days"])

    def key(day):
        if t["period"] == "month":
            return str(day)[:7]
        if t["period"] == "week":
            day -= timedelta(days=day.weekday())
        return str(day)

    by_time = {key(start + timedelta(days=i)): [] for i in range(t["days"])}
    firsts, misses, lapses_by_card = Counter(), Counter(), Counter()
    by_group, membership = defaultdict(list), {}
    due, available, leeches, missing = Counter(), 0, [], 0
    offset, limit = t["offset"], t["limit"]
    cards = []
    decks = {did: s.col.decks.get(did) for did in s.normal.values()}
    for i, (cid, nid, did, queue, kind, ivl, lapses, d, odid, tags) in enumerate(rows):
        deck = s.decks[odid or did]
        settings = decks.get(odid or did, {})
        conf = s.configs[settings.get("conf", 1)]
        threshold = conf["lapse"].get("leechFails", 0)
        if threshold and lapses >= max(1, threshold - 2):
            leeches.append(dict(card_id=cid, lapses=lapses, threshold=threshold))
        delta = s.due(queue, d, odid)
        if delta is not None:
            due[delta] += 1
        elif queue == 0 and not odid:
            available += 1
        else:
            missing += 1
        if offset <= i < offset + limit:
            fsrs = state(s.col, cid)
            cards.append(
                dict(
                    card_id=cid,
                    note_id=nid,
                    deck=deck,
                    preset=conf["name"],
                    desired_retention_setting=settings.get("desiredRetention")
                    or conf.get("desiredRetention"),
                    due_in_days=delta,
                    **fsrs
                )
            )
        if t["group_by"] != "none":
            labels = [deck] if t["group_by"] == "deck" else tags.split() or ["(untagged)"]
            membership[cid] = {"::".join(label.split("::")[: t["depth"]]) for label in labels}
            for label in membership[cid]:
                by_group[label]
    for row in logs:
        day, cid, ease, kind, ms, p = row
        by_time[key(day)].append(row)
        if ease == 1:
            misses[cid] += 1
            if kind == 1:
                lapses_by_card[cid] += 1
        for label in membership.get(cid, ()):
            by_group[label].append(row)
    for cid, ts in s.col.db.all(
        "select cid,min(id) from revlog where type=0 and ease between 1 and 4 group by cid"
    ):
        if cid in selected:
            day = datetime.fromtimestamp(ts / 1000).date()
            if start <= day <= date.today():
                firsts[key(day)] += 1
    groups = sorted(by_group)
    h = t["horizon"]
    overdue = sum(n for d, n in due.items() if d < 0)
    scheduled = overdue + sum(due[i] for i in range(h))
    return dict(
        measured=dict(
            cards=len(rows),
            new_available=available,
            due_today=due[0],
            overdue=overdue,
            excluded_from_forecast=missing,
            due_by_day=[due[i] for i in range(h)],
            **metrics(logs),
            introductions=sum(firsts.values()),
            periods=[dict(period=k, introductions=firsts[k], **metrics(v)) for k, v in by_time.items()],
            groups=[dict(group=k, **metrics(by_group[k])) for k in groups[offset : offset + limit]],
            total_groups=len(groups),
            memory=cards,
            total_missed=len(misses),
            recent_misses=[
                dict(card_id=k, again=v, review_lapses=lapses_by_card[k])
                for k, v in misses.most_common()[offset : offset + limit]
            ],
            near_or_above_leech=leeches[offset : offset + limit],
            total_near_or_above_leech=len(leeches)
        ),
        next_offset=offset + limit if offset + limit < max(len(groups), len(rows)) else None,
        estimates=dict(
            horizon_days=h,
            daily_new_to_introduce_all=ceil(available / h),
            scenarios=[
                dict(
                    new_per_day=x,
                    additional_introductions=min(available, x * h),
                    minimum_study_events=scheduled + min(available, x * h),
                )
                for x in t["targets"]
            ],
        ),
        definitions=[
            "Current decks/tags. Groups can overlap. Local calendar day, Monday weeks. "
            "Introductions are first recorded learning answers, not mastery. Deleted and manual records excluded.",
            "First attempt = first ordinary review per card per day with prior interval >0. Mature >=21 days "
            "before the answer. Hard/Good/Easy pass. All answers also includes learning and filtered study.",
            "Anki rollover for due dates, today at index 0. Excludes suspended, buried and filtered cards. "
            "Minimum workload assumes clearing backlog, no limits, repeats, new learning steps or future rescheduling.",
            "Native FSRS values may be null. Preset target is a configuration, not measured recall.",
        ],
    )


def tokens(text):
    return re.findall(r"\w+", text.casefold())


def normalized(values):
    if (
        not isinstance(values, list)
        or not 2 <= len(values) <= 4096
        or not all(type(x) in (float, int) and isfinite(x) for x in values)
    ):
        raise ValueError("Invalid embedding.")
    norm = hypot(*values)
    if not norm or not isfinite(norm):
        raise ValueError("Invalid embedding norm.")
    return [x / norm for x in values]


def semantic_scores(s, notes):
    """Optional offline cosine retrieval. Only accept vectors tied to current note text."""
    queries = [
        (i, normalized(obj["embedding"]), obj["min_cosine"])
        for i, obj in enumerate(s.t["objectives"])
        if obj.get("embedding")
    ]
    scores = {}
    if not queries:
        return scores
    path = Path(s.t["vectors"])
    if not path.is_file() or path.is_symlink():
        raise ValueError("Supply local embeddings.jsonl in the configured cache, or omit embedding.")
    hashes = {
        guid: hashlib.sha256(flds.encode()).hexdigest()
        for nid, guid, flds in s.col.db.all("select id,guid,flds from notes")
        if nid in notes
    }
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            guid = row["guid"]
            if guid not in hashes or row["sha256"] != hashes[guid]:
                continue
            vector = normalized(row["vector"])
            for i, q, minimum in queries:
                if len(q) != len(vector):
                    raise ValueError("Use matching dimensions and the same local embedding model.")
                score = sum(x * y for x, y in zip(q, vector))
                if score >= minimum:
                    scores.setdefault(guid, {})[i] = round(score, 6)
    return scores


def match(s, rows, levels, phase, query):
    t = s.t
    specs, index, exact_index = [], defaultdict(set), defaultdict(set)
    for i, obj in enumerate(t["objectives"]):
        terms = [x.casefold().strip() for x in obj["phrases"] or [obj["label"]] if x.strip()]
        if not terms or not obj["label"].strip():
            raise ValueError("Provide a label and non-empty phrases.")
        for word in tokens(" ".join(terms)):
            index[word].add(i)
        for tag in obj["question_tags"]:
            exact_index[tag.casefold()].add(i)
        specs.append([(x, set(tokens(x))) for x in terms])
    prefer = {x.casefold() for x in t["prefer"]}
    notes = defaultdict(list)
    for cid, nid, did, q, k, ivl, lapses, _, odid, tags in rows:
        notes[nid].append((cid, q, k, ivl, lapses))
    misses = Counter(r[1] for r in history(s, set(x[0] for x in rows), 30)[0] if r[2] == 1)
    fields = {m["id"]: [x["name"] for x in m["flds"]] for m in s.col.models.all()}
    scores = semantic_scores(s, notes)
    candidates = [defaultdict(list) for _ in specs]
    for nid, mid, guid, flds, tags in s.col.db.all("select id,mid,guid,flds,tags from notes"):
        if nid not in notes:
            continue
        exact = set()
        for tag in tags.casefold().split():
            exact.update(exact_index.get(tag, ()))
        texts = [plain(x).casefold() for x in flds.split("\x1f")]
        words = set(tokens(" ".join(texts)))
        similarities = scores.get(guid, {})
        hits = exact.union(similarities)
        for word in words:
            hits.update(index.get(word, ()))
        if not hits:
            continue
        bonus = int(bool(prefer & levels(tags.split())))
        for i in hits:
            matches = [p for p, wordset in specs[i] if wordset and wordset <= words]
            if not matches and i not in exact and i not in similarities:
                continue
            literal = any(p in text for p in matches for text in texts)
            score = bonus * 2 + 2 * int(literal) + len(matches) + similarities.get(i, 0)
            matched = sorted(
                {
                    name
                    for name, text in zip(fields[mid], texts)
                    if set(tokens(text)) & set(tokens(" ".join(matches)))
                }
            )
            kind = "exact" if i in exact else "conceptual"
            candidates[i][kind].append((score, nid, guid, matched, matches, bonus, texts[0]))
    mapping, objects, selected = {}, [], []
    for i, groups in enumerate(candidates):
        obj = dict(label=t["objectives"][i]["label"])
        for kind in ("exact", "conceptual"):
            ranked = sorted(groups[kind], key=lambda x: (-x[0], x[1]))
            obj[kind + "_total"] = len(ranked)
            obj[kind] = []
            seen = set()
            for score, nid, guid, matched, terms, bonus, front in ranked:
                key = " ".join(tokens(front))
                if t["deduplicate"] and kind != "exact" and key and key in seen:
                    continue
                seen.add(key)
                if nid not in mapping:
                    entries = [
                        dict(card_id=c, phase=phase(k, v), suspended=q == -1, lapses=l, again_30d=misses[c])
                        for c, q, k, v, l in notes[nid]
                    ]
                    mapping[nid] = dict(note_id=nid, guid=guid, cards=entries, objectives=[])
                    if not t["compact"]:
                        mapping[nid]["front"] = front[:350]
                    selected.extend(x["card_id"] for x in entries)
                obj[kind].append(nid)
                mapping[nid]["objectives"].append(
                    dict(
                        index=i,
                        kind=kind,
                        matched_fields=matched,
                        terms=terms,
                        preferred_tag=bool(bonus),
                        score=score,
                        cosine=scores.get(guid, {}).get(i),
                    )
                )
                if len(obj[kind]) >= t["limit"]:
                    break
        n = len(set(obj["exact"] + obj["conceptual"]))
        obj["coverage"] = "unmatched" if not n else "limited" if n < 3 else "candidates"
        objects.append(obj)
    return dict(
        _ids=selected,
        notes=list(mapping.values()),
        objectives=objects,
        overlap=[nid for nid, r in mapping.items() if len(r["objectives"]) > 1],
        cid_query=query("cid", selected) if len(selected) <= 500 else None,
        method="Full literal tags, all words of any phrase, or optional local cosine similarity. Prefer supplied tags and adjacent words. "
        "These are candidates, not proof of coverage. Use select_cards for pagination.",
    )


def audit(s, rows):
    t = s.t
    notes = defaultdict(list)
    for cid, nid, did, q, k, ivl, lapses, d, odid, tags in rows:
        notes[nid].append((cid, lapses))
    fields = {m["id"]: [x["name"] for x in m["flds"]] for m in s.col.models.all()}
    cloze = {m["id"] for m in s.col.models.all() if m["type"]}
    root = Path(t["media"])
    seen, buckets, problems, ids, counts = {}, defaultdict(list), [], [], Counter()
    for nid, mid, flds in s.col.db.all("select id,mid,flds from notes order by id"):
        if nid not in notes:
            continue
        values = flds.split("\x1f")
        full = " ".join(values)
        front = values[0]
        words = tokens(plain(front))
        key = " ".join(words)
        issues = set()
        related = None
        if not content(front) or any(k == "Back" and not content(v) for k, v in zip(fields[mid], values)):
            issues.add("empty")
        if key and key in seen:
            related = seen[key]
            issues.add("duplicate_front")
        elif len(words) >= 5:
            bucket = buckets[tuple(words[:2])]
            for prev, other in bucket[-12:]:
                if SequenceMatcher(None, key[:500], other, autojunk=True).ratio() >= 0.9:
                    related = prev
                    issues.add("near_duplicate")
                    break
            bucket.append((nid, key[:500]))
        if key:
            seen.setdefault(key, nid)
        if mid in cloze:
            nums = set(re.findall(r"\{\{c(\d+)::", full))
            if not nums or malformed(full):
                issues.add("malformed_cloze")
            if len(nums) > t["max_clozes"]:
                issues.add("many_clozes")
            answers = [plain(x).casefold() for x in re.findall(r"\{\{c\d+::(.*?)}}", full, re.S)]
            if len(set(answers)) < len(answers):
                issues.add("repeated_cloze_answer")
        if len(plain(front)) > t["max_length"]:
            issues.add("long_front")
        if not any(k in t["source_fields"] and content(v) for k, v in zip(fields[mid], values)):
            issues.add("no_source")
        if any(n >= t["min_lapses"] for cid, n in notes[nid]):
            issues.add("frequent_lapses")
        for value in values:
            doc = Markup(value)
            if "broken_html" in doc.errors:
                issues.add("broken_html")
            for name in doc.images:
                if (
                    not name
                    or name != Path(name).name
                    or "\x00" in name
                    or (root / name).is_symlink()
                    or not (root / name).is_file()
                ):
                    issues.add("missing_media")
        if issues:
            counts.update(issues)
            ids.extend(cid for cid, _ in notes[nid])
            problems.append(dict(note_id=nid, issues=sorted(issues), similar_to=related))
    end = t["offset"] + t["limit"]
    return dict(
        _ids=ids,
        notes_checked=len(notes),
        total_flagged_notes=len(problems),
        counts=dict(counts),
        notes=problems[t["offset"] : end],
        next_offset=end if end < len(problems) else None,
    )


def analyze(s, state, phase, query, levels):
    allow = set(s.t["ids"]) if s.t["ids"] is not None else None
    sql = (
        "select c.id,c.nid,c.did,c.queue,c.type,c.ivl,c.lapses,c.due,c.odid,n.tags "
        "from cards c join notes n on n.id=c.nid order by c.id"
    )
    rows = [
        r
        for r in s.col.db.all(sql)
        if r[2] in s.decks and (not r[8] or r[8] in s.decks) and (allow is None or r[0] in allow)
    ]
    if s.t["action"] == "report":
        return report(s, rows, state)
    if s.t["action"] == "match":
        return match(s, rows, levels, phase, query)
    return audit(s, rows)
