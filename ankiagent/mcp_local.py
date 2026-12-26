"""CPU embeddings for MCP. Only an explicit installer run can fetch model files."""
from __future__ import annotations

from array import array
from contextlib import closing
from datetime import datetime, timezone
import heapq
from importlib.util import find_spec
from pathlib import Path
import math
import sqlite3

from . import semantic

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
DIM = 384


def model_available():
    """Check the pinned files offline without importing torch or loading weights."""
    try:
        if find_spec("sentence_transformers") is None:
            return False
        from huggingface_hub import snapshot_download
        root = Path(snapshot_download(MODEL, revision=REVISION, local_files_only=True))
        return all((root / name).is_file() for name in (
            "config.json", "model.safetensors", "tokenizer.json", "modules.json", "1_Pooling/config.json"))
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def load_encoder(*, download=False):
    try:
        from huggingface_hub import snapshot_download
        from sentence_transformers import SentenceTransformer

        # Resolve a pinned snapshot, then load strictly from its directory. The server
        # never consults the hub for updates or downloads missing files.
        path = snapshot_download(MODEL, revision=REVISION, local_files_only=not download,
                                 allow_patterns=["*.json", "vocab.txt", "model.safetensors"])
        return SentenceTransformer(path, device="cpu", trust_remote_code=False, local_files_only=True,
                                   model_kwargs={"use_safetensors": True})
    except Exception as exc:
        # Never echo a hub error URL or fall back to a cloud embedding service.
        message = ("Could not prepare MiniLM. Check the model download and available disk space."
                   if download else "The local embedding model is unavailable.")
        raise semantic.IndexErrorMessage(message) from exc


class LocalIndex:
    """One local SQLite cache per model, collection and deck. Store hashes and vectors only."""

    cost = 0.0

    def __init__(self, con, path, deck, *, load_vectors=True):
        self.load_vectors = load_vectors
        self.failed = False
        self.path = path
        self.deck = deck or "All decks"
        self.encoder = None
        self.rows = {}
        self.matrix = array("f")
        self.pending = {}
        self.skipped = 0
        self.updated = ""
        for guid, front, back in con.execute("SELECT guid,front,back FROM notes"):
            text = semantic.plain(front, back)
            if text:
                self.pending[guid] = (semantic.digest(text), text)
            else:
                self.skipped += 1
        self.total = len(self.pending)
        self.stale = []
        if path.is_file():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                column = "data" if load_vectors else "length(data)"
                for guid, digest, data, updated in db.execute(f"SELECT guid,hash,{column},updated FROM vectors"):
                    item = self.pending.get(guid)
                    if not item or item[0] != digest or (len(data) if load_vectors else data) != DIM * 4:
                        self.stale.append((guid,))
                        continue
                    self.updated = max(self.updated, updated)
                    self.rows[guid] = len(self.rows)
                    if load_vectors:
                        self.matrix.frombytes(data)
                    del self.pending[guid]

    def status(self):
        return dict(deck=self.deck, model=MODEL, total=self.total, remaining=len(self.pending),
                    skipped=self.skipped, updated=self.updated, cost=0., estimate=0., tokens=None)

    def _encode(self, texts):
        try:
            if self.encoder is None:
                self.encoder = load_encoder()
            encoded = self.encoder.encode(texts, batch_size=32, normalize_embeddings=True,
                                          convert_to_numpy=True, show_progress_bar=False)
            vectors = [array("f", vector) for vector in encoded]
            if len(vectors) != len(texts) or any(len(v) != DIM or not 0 < math.hypot(*v) < math.inf
                                                for v in vectors):
                raise ValueError
            self.failed = False
            return vectors
        except Exception as exc:
            self.failed = True
            raise semantic.IndexErrorMessage("MiniLM could not encode this batch.") from exc

    def build(self, progress):
        # Verify the encoder is installed even if the vector cache is already complete.
        try:
            self.encoder = load_encoder()
        except semantic.IndexErrorMessage:
            self.encoder = load_encoder(download=True)
        if not self.pending and not self.stale:
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS vectors "
                           "(guid TEXT PRIMARY KEY, hash TEXT, data BLOB, updated TEXT)")
                db.executemany("DELETE FROM vectors WHERE guid=?", self.stale)
            guids = list(self.pending)
            for offset in range(0, len(guids), 128):
                batch = guids[offset:offset + 128]
                vectors = self._encode([self.pending[g][1] for g in batch])
                self.updated = datetime.now(timezone.utc).isoformat()
                with db:
                    db.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?,?,?)",
                                   ((g, self.pending[g][0], v.tobytes(), self.updated)
                                    for g, v in zip(batch, vectors)))
                for guid, vector in zip(batch, vectors):
                    self.rows[guid] = len(self.rows)
                    if self.load_vectors:
                        self.matrix.extend(vector)
                    del self.pending[guid]
                if progress:
                    progress(len(self.rows), self.total)

    def nearest(self, *, query="", guid="", allowed=None, limit=40):
        if allowed is not None and not allowed:
            return []
        if guid:
            start = self.rows[guid] * DIM
            vector = self.matrix[start:start + DIM]
        else:
            vector = self._encode([query])[0]
        try:
            import numpy as np
            scores = np.frombuffer(self.matrix, dtype=np.float32).reshape(-1, DIM) @ vector
        except ImportError:
            # Seed lookup also works if the optional ML runtime has been removed.
            view = memoryview(self.matrix)
            scores = (math.sumprod(view[i:i + DIM], vector) for i in range(0, len(view), DIM))
        top = heapq.nlargest(limit, ((float(s), g) for g, s in zip(self.rows, scores)
                                     if g != guid and s >= .30 and (allowed is None or g in allowed)))
        return [g for s, g in top if s >= top[0][0] - .12]
