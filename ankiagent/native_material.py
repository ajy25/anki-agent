"""Authoring and isolated package verification in the native Anki interpreter."""

from __future__ import annotations

import copy
import hashlib
import html
from html.parser import HTMLParser
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote

from anki.collection import (
    Collection,
    ExportAnkiPackageOptions,
    ImportAnkiPackageOptions,
    ImportAnkiPackageRequest,
    NoteIdsLimit,
)

IMAGE = re.compile(r"\{\{image:([^{}]+)\}\}")
EXT = {
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".webp": b"RIFF",
}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


class Markup(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.images = []
        self.errors = set()
        self.stack = []
        self.feed(text)
        self.close()
        if self.stack:
            self.errors.add("broken_html")

    def handle_starttag(self, tag, attrs):
        if (
            tag
            not in "div span p br hr b i u em strong small sub sup strike s ol li ul img table tbody tr td th thead blockquote pre code h1 h2 h3 h4 h5 h6".split()
        ):
            self.errors.add("unsupported_html")
        if any(
            k not in {"class", "alt", "title", "width", "height", "colspan", "rowspan"}
            and (k != "src" or tag != "img")
            for k, v in attrs
        ):
            self.errors.add("unsupported_attribute")
        if tag == "img":
            self.images.append(unquote(dict(attrs).get("src") or ""))
        if tag not in ("br", "hr", "img"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag not in ("br", "hr", "img") and (not self.stack or self.stack.pop() != tag):
            self.errors.add("broken_html")


def plain(value):
    return html.unescape(re.sub(r"<[^>]+>", " ", value)).replace("\xa0", " ").strip()


def content(text):
    return bool(plain(text) or re.search(r"<img\s|<svg\b|\[sound:", text, re.I))


def malformed(text):
    depth = 0
    for token in re.findall(r"\{\{[cC][^{}]*|}}", text):
        if token == "}}":
            depth -= 1
        elif not re.match(r"^\{\{c[1-9]\d*::", token):
            return True
        else:
            depth += 1
        if depth < 0:
            return True
    return depth != 0 or any(
        not content(x.split("::")[0]) for x in re.findall(r"\{\{c\d+::(.*?)}}", text, re.S)
    )


def validate_note(n, expected, existing=False):
    check(content(n.fields[0]), "Empty first field.")
    if n.note_type()["type"]:
        check(not malformed(" ".join(n.fields)), "Malformed cloze syntax.")
        nums = set(n.cloze_numbers_in_fields())
        check(nums and len(nums) == expected, "Unexpected cloze count.")
        if existing:
            check(nums == {c.ord + 1 for c in n.cards()}, "Cannot change cloze ordinals of existing cards.")
    if n.note_type()["name"] == "Basic":
        check(content(n["Back"]), "Empty Back field.")
    check(n.duplicate_or_empty() == 0, "Duplicate, empty, or invalid first field.")


def check_render(note):
    for card in note.cards():
        q, a = [
            re.sub(r"<style.*?</style>", "", s, flags=re.S | re.I) for s in (card.question(), card.answer())
        ]
        check(
            content(q) and content(a) and "Front template has a problem" not in q,
            "Empty or invalid rendering.",
        )


def load_image(s, match):
    name = match.group(1)
    root = Path(s.t["inbox"])
    path = root / name
    ext = path.suffix.lower()
    check(
        name
        and name == Path(name).name
        and "\\" not in name
        and ext in EXT
        and not root.is_symlink()
        and not path.is_symlink()
        and path.is_file()
        and path.stat().st_size <= 5 * 1024**2,
        "Missing, unsafe or oversized image in the media inbox.",
    )
    data = path.read_bytes()
    check(data.startswith(EXT[ext]) and (ext != ".webp" or data[8:12] == b"WEBP"), "Wrong image format.")
    target = "aa_" + hashlib.sha256(data).hexdigest() + ext
    s.media[target] = data
    check(sum(map(len, s.media.values())) <= 256 * 1024**2, "Split image batches larger than 256 MiB.")
    return f'<img src="{target}">'


def safe_change(s, old, new, authored=False):
    for k, v in new.items():
        if old.get(k) == v:
            continue
        doc = Markup(v)
        check(
            not doc.errors and not re.search(r"\[(?:sound|latex|anki:tts)|\x1f|\x00", v, re.I),
            "Unsupported HTML or unsafe field. Use simple formatting and local images.",
        )
        for name in doc.images:
            if name in s.media:
                continue
            source = Path(s.t["media"]) / name
            check(
                not authored
                and name in Markup(old.get(k, "")).images
                and name == Path(name).name
                and not source.is_symlink()
                and source.is_file(),
                "Missing or unapproved image.",
            )


def author(s):
    col = s.col
    seen, fronts, notes, add = set(), set(), {}, []
    for row in s.t["items"]:
        external = row["external_id"]
        guid = "aa" + hashlib.sha256(external.encode()).hexdigest()[:18]
        check(guid not in seen and external.strip(), "Duplicate or blank external ID.")
        seen.add(guid)
        s.destination(row["deck"], True)
        model = col.models.by_name(row["model"])
        check(model is not None, "Unknown model. Check inspect_collection.")
        check(not any(x.get("did") for x in model["tmpls"]), "Template deck overrides are unsupported.")
        matches = col.db.list("select id from notes where guid=?", guid)
        check(len(matches) <= 1, "Ambiguous external ID.")
        if matches:
            check(row["update_existing"], "External ID exists. Review and opt in to update_existing.")
            n = col.get_note(matches[0])
            check(
                n.mid == model["id"]
                and n.card_ids()
                and all(c.did == s.normal.get(row["deck"]) for c in n.cards()),
                "Existing note model/deck differs. Use a separate move preview.",
            )
            old = s.note_snapshot(n)
        else:
            n = col.new_note(model)
            n.guid = guid
            old = {"fields": {}}
        for name, value in row["fields"].items():
            check(name in n and len(value) <= 200000, "Unknown or oversized field: " + name)
            n[name] = IMAGE.sub(lambda m: load_image(s, m), value)
            check("{{image:" not in n[name], "Broken image placeholder.")
        for tag in row["tags"]:
            check(tag and all(tag.split("::")) and not re.search(r'[\s\x00-\x1f<>"*]', tag), "Invalid tag.")
            if tag.casefold() not in {x.casefold() for x in n.tags}:
                n.tags.append(tag)
        safe_change(s, old["fields"], dict(n.items()), authored=True)
        validate_note(n, row["expected_cards"], bool(matches))
        key = (model["id"], re.sub(r"\s+", " ", n.fields[0]).strip().casefold())
        check(key not in fronts, "Duplicate first field in batch.")
        fronts.add(key)
        if matches:
            check(len(n.card_ids()) == row["expected_cards"], "Existing card count differs.")
            target = s.note_snapshot(n)
            if old != target:
                notes[str(n.id)] = [old, target]
            else:
                s.skipped["unchanged"] += 1
        else:
            add.append(dict(row, guid=guid, fields=dict(n.items()), tags=sorted(n.tags)))
    return dict(add=add, notes=notes)


def package(s, mutate):
    """Only export explicitly authored notes. Check initial import and a second import."""
    path = Path(s.col.path).resolve().parent / "study.apkg"
    models = {x["model"]: s.col.models.by_name(x["model"]) for x in s.t["items"]}
    with tempfile.TemporaryDirectory() as tmp:
        source = Collection(str(Path(tmp) / "source.anki2"))
        try:
            for name, model in models.items():
                check(model, "Unknown model.")
                if not source.models.by_name(name):
                    model = copy.deepcopy(model)
                    model["id"] = 0
                    source.models.add(model)
                else:
                    other = source.models.by_name(name)
                    check(
                        [f["name"] for f in model["flds"]] == [f["name"] for f in other["flds"]]
                        and [(t["qfmt"], t["afmt"]) for t in model["tmpls"]]
                        == [(t["qfmt"], t["afmt"]) for t in other["tmpls"]],
                        "Modified built-in model. Use a uniquely named custom model.",
                    )
            scratch = type(s)(source, dict(s.t, action="author", scope=""))
            result = mutate(scratch)
            source.export_anki_package(
                out_path=str(path),
                options=ExportAnkiPackageOptions(with_media=True),
                limit=NoteIdsLimit(scratch.added),
            )
            expected = {source.get_note(nid).guid for nid in scratch.added}
        finally:
            source.close()
        verify = Collection(str(Path(tmp) / "verify.anki2"))
        try:
            for attempt in range(2):
                verify.import_anki_package(
                    ImportAnkiPackageRequest(
                        package_path=str(path),
                        options=ImportAnkiPackageOptions(with_scheduling=False, with_deck_configs=False),
                    )
                )
                check(
                    set(verify.db.list("select guid from notes")) == expected
                    and verify.card_count() == result["counts"]["cards"]
                    and verify.note_count() == len(expected),
                    "Isolated import or reimport mismatch.",
                )
                for name, data in scratch.media.items():
                    check((Path(verify.media.dir()) / name).read_bytes() == data, "Missing embedded image.")
                if attempt == 0:
                    # Simulate a review in the disposable importer before testing reimport.
                    card = verify.get_card(verify.db.scalar("select min(id) from cards"))
                    card.start_timer()
                    verify.sched.answerCard(card, 3)
                    scheduling = verify.db.all(
                        "select id,nid,ord,type,queue,due,ivl,factor,reps,lapses,data from cards order by id"
                    )
                    reviews = verify.db.all("select * from revlog order by id")
                    check(reviews, "Could not record a test answer.")
                else:
                    check(
                        scheduling
                        == verify.db.all(
                            "select id,nid,ord,type,queue,due,ivl,factor,reps,lapses,data from cards order by id"
                        )
                        and reviews == verify.db.all("select * from revlog order by id"),
                        "Reimport changed scheduling or review history.",
                    )
        finally:
            verify.close()
    return dict(
        package=True,
        counts=result["counts"],
        isolated_imports=2,
        reimport_preserved_review=True,
        scheduling_exported=False,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
