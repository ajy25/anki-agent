"""Benchmark only synthetic cards. Run with .venv-mcp/bin/python benchmarks/mcp_workspace.py."""

import json
import struct
import zlib
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

os.environ.update(DECK_PATH="/unused/collection.anki2", DECK_NAME="")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ankiagent.mcp_server import native_runtime
from ankiagent.mcp_workspace import Criteria, Workspace, Objective, Material
from ankiagent.retrieval import RetrievalService

GENERATE = """
from anki.collection import Collection, AddNoteRequest
import sys
c=Collection(sys.argv[1])
try:
    model=c.models.by_name('Cloze')
    did=c.decks.add_normal_deck_with_name('Bench').id
    for start in range(0,50000,500):
        batch=[]
        for i in range(start,start+500):
            note=c.new_note(model)
            note['Text']='Case '+str(i)+': {{c1::unit '+str(i%100)+'}} {{c2::target '+str(i%157)+'}}'
            note.tags=['Shelf::'+str(i%10)]
            batch.append(AddNoteRequest(note=note,deck_id=did))
        c.add_notes(batch)
    assert c.card_count()==100000
finally:
    c.close()
"""


def measure(name, fn):
    start = perf_counter()
    result = fn()
    elapsed = perf_counter() - start
    print(
        json.dumps(
            dict(
                operation=name,
                wall_seconds=round(elapsed, 3),
                result_bytes=len(json.dumps(result)),
                count=result.get("total", result.get("measured", {}).get("cards")),
            )
        )
    )
    return result


def pixel(i):
    """Distinct, tiny, synthetic RGB PNGs with valid chunk checksums."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0" + i.to_bytes(3, "big")))
        + chunk(b"IEND", b"")
    )


def package_test(workspace):
    workspace.inbox.mkdir(parents=True)
    for i in range(300):
        (workspace.inbox / f"{i}.png").write_bytes(pixel(i))
    items = [
        Material(
            external_id=f"fixture:{i}",
            deck=f"Bench::Lecture {i//20}",
            fields={
                "Front": f"Slide {i} {{{{image:{i}.png}}}}",
                "Back": "Source — synthetic" + (f" {{{{image:{200+i}.png}}}}" if i < 100 else ""),
            },
            tags=["Yield::Core" if i % 2 else "Yield::Extra"],
        )
        for i in range(200)
    ]
    result = workspace.build_deck_package(items)
    assert result["counts"]["cards"] == 200 and result["counts"]["media"] == 300
    assert result["isolated_imports"] == 2
    return dict(total=200, images=300, imports=2)


if __name__ == "__main__":
    python = native_runtime(os.getenv("ANKI_TEST_PYTHON"))
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        path = root / "collection.anki2"
        subprocess.run([python, "-I", "-c", GENERATE, str(path)], check=True)
        workspace = Workspace(
            RetrievalService(root / "cache" / "index.db", path, deck_scope="Bench"), reader=python
        )
        all_cards = measure("select_all", lambda: workspace.select_cards(ids_only=True))
        assert all_cards["total"] == 100000
        subset = measure(
            "select_tag_cloze", lambda: workspace.select_cards(Criteria(tags=["Shelf::1"], ordinals=[2]))
        )
        assert subset["total"] == 5000
        measure("study_report", lambda: workspace.study_report(all_cards["selection_id"], limit=20))
        measure(
            "objectives",
            lambda: workspace.match_objectives([Objective(label="target 17"), Objective(label="unit 72")]),
        )
        measure("apkg_200_cards_300_images_two_imports", lambda: package_test(workspace))
