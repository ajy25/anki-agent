"""Optional, deck-scoped OpenRouter embeddings. No network access before opt-in."""
from __future__ import annotations

from array import array
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import heapq
import math
import logging
import os
import secrets
import sqlite3
import sys
import threading

import httpx

from .llm_client import OPENROUTER_BASE_URL

MODEL = "openai/text-embedding-3-small"
DIM = 1536
PRICE = 0.02 / 1_000_000
BATCH = 128
# A request can contain many short inputs. Even all-byte tokens fit per input.
INPUT_BYTES = 8000
FORMAT = f"plain-front-back-v1:{MODEL}:{DIM}"
_current = None
_lifecycle = threading.RLock()


def plain(*parts):
    return "\n".join(t for x in parts if (t := " ".join(x.split()))).encode()[:INPUT_BYTES].decode("utf8", "ignore")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def scope_id(collection, deck):
    return digest("\0".join((str(collection.resolve()), deck or "", FORMAT)))


def estimate(text):
    return (len(text.encode()) + 3) // 4


def _batches(items):
    batch, size = [], 0
    for item in items:
        length = len(item[2].encode())
        if len(batch) == BATCH or size + length > 120_000:
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += length
    if batch:
        yield batch


class IndexErrorMessage(Exception):
    """Only these errors may be displayed, never API response bodies."""


def embed(client, inputs, cancel, *, query=False):
    for attempt in range(3):
        if cancel.is_set():
            return None
        try:
            response = client.post(OPENROUTER_BASE_URL + "/embeddings",
                                   json={"model": MODEL, "input": inputs, "encoding_format": "float"},
                                   timeout=6 if query else 40)
            if response.status_code in (401, 403):
                raise IndexErrorMessage("Check your OpenRouter key and model permissions in Setup.")
            if response.status_code == 402:
                raise IndexErrorMessage("Add credits in OpenRouter, then resume.")
            if response.status_code == 429 or response.status_code >= 500:
                if not query and attempt < 2:
                    delay = response.headers.get("retry-after", "")
                    cancel.wait(min(int(delay), 30) if delay.isdigit() else 2 ** (attempt + 1))
                    continue
                raise IndexErrorMessage("OpenRouter is busy. Try again later.")
            response.raise_for_status()
            break
        except httpx.HTTPError:
            raise IndexErrorMessage("Could not get embeddings from OpenRouter. Check your connection and retry.") from None

    # Validate and reorder the whole batch before committing anything.
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise IndexErrorMessage("OpenRouter returned no vectors. Check model access and retry.")
    rows = sorted(payload["data"], key=lambda item: item["index"])
    if [row["index"] for row in rows] != list(range(len(inputs))):
        raise IndexErrorMessage("OpenRouter returned an incomplete batch. Please retry.")
    vectors = []
    for row in rows:
        vector = row["embedding"]
        norm = math.hypot(*vector)
        if len(vector) != DIM or not math.isfinite(norm) or not norm:
            raise IndexErrorMessage("OpenRouter returned an invalid vector. Please retry.")
        vectors.append(array("f", (x / norm for x in vector)))
    usage = payload.get("usage") or {}
    tokens = usage.get("prompt_tokens", usage.get("total_tokens"))
    if type(tokens) != int or tokens < 0:
        tokens = sum(estimate(text) for text in inputs)
    cost = usage.get("cost")
    if type(cost) not in (float, int) or not math.isfinite(cost) or cost < 0:
        cost = tokens * PRICE
    return vectors, cost, tokens


def _scores(matrix, vector):
    """Exact cosine search. Use the Mac's built-in BLAS without bundling NumPy."""
    n = len(matrix) // DIM
    if sys.platform == "darwin" and n:
        import ctypes as c
        try:
            lib = c.CDLL("/System/Library/Frameworks/Accelerate.framework/Accelerate")
            multiply = lib.cblas_sgemv
            multiply.restype = None
            multiply.argtypes = [c.c_int] * 4 + [c.c_float, c.c_void_p, c.c_int, c.c_void_p,
                                                 c.c_int, c.c_float, c.c_void_p, c.c_int]
            output = array("f", [0]) * n
            # CblasRowMajor, CblasNoTrans. The arrays stay alive for this call.
            multiply(101, 111, n, DIM, 1, matrix.buffer_info()[0], DIM, vector.buffer_info()[0],
                     1, 0, output.buffer_info()[0], 1)
            return output
        except (AttributeError, OSError):
            pass
    import operator
    dot = getattr(math, "sumprod", lambda x, y: sum(map(operator.mul, x, y)))
    view = memoryview(matrix)
    return [dot(view[i:i + DIM], vector) for i in range(0, len(matrix), DIM)]


class SemanticIndex:
    """One immutable source snapshot. Commit complete batches and resume by text hash."""

    def __init__(self, source, folder, scope, deck, key, *, readonly=False, autostart=True, load_vectors=True):
        self.readonly = readonly
        self.load_vectors = load_vectors
        self.worker = None
        self.scope = scope
        self.deck = deck or "All decks"
        self.key = key
        self.path = folder / (scope + ".sqlite3")
        self.token = secrets.token_urlsafe(20)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.closed = self.running = self.enabled = False
        self.automatic = True
        self.updated = self.error = ""
        self.cost = 0.
        self.matrix = array("f")
        self.rows = {}
        self.queries = {}
        self.score_cache = {}
        self.notes = {}
        self.pending = {}
        self.skipped = 0
        self.shortened = 0
        for guid, front, back in source.execute("SELECT guid,front,back FROM notes"):
            text = plain(front, back)
            if text:
                self.notes[guid] = (digest(text), text)
                self.shortened += len(text.encode()) >= INPUT_BYTES - 3
            else:
                self.skipped += 1
        self.pending = self.notes.copy()
        self.full_tokens = self.tokens = sum(estimate(x[1]) for x in self.notes.values())
        if self.path.exists():
            with closing(self._db()) as db:
                self.enabled, self.automatic, self.cost, self.updated = db.execute(
                    "SELECT enabled,automatic,cost,updated FROM settings").fetchone()
                self._load(db)
                if autostart and not readonly and self.enabled and self.key:
                    if self.automatic:
                        self._queue(db)
                    self._start(db)

    def _db(self):
        if self.readonly:
            return sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY, enabled INTEGER, automatic INTEGER, cost REAL, updated TEXT);
            INSERT OR IGNORE INTO settings VALUES (1,0,1,0,'');
            CREATE TABLE IF NOT EXISTS vectors (guid TEXT PRIMARY KEY, hash TEXT, data BLOB);
            CREATE TABLE IF NOT EXISTS queued (guid TEXT PRIMARY KEY, hash TEXT);
        """)
        return db

    def _load(self, db):
        matrix, rows = array("f"), {}
        pending = self.notes.copy()
        stale = []
        if self.enabled and self.load_vectors:
            for guid, fingerprint, data in db.execute("SELECT guid,hash,data FROM vectors"):
                if (guid not in pending or pending[guid][0] != fingerprint or len(data) != DIM * 4):
                    stale.append((guid,))
                    continue
                rows[guid] = len(rows)
                matrix.frombytes(data)
                del pending[guid]
        else:
            # Status checks and MCP builds need hashes, never an in-memory matrix.
            for guid, fingerprint, size in db.execute("SELECT guid,hash,length(data) FROM vectors"):
                if guid in pending and pending[guid][0] == fingerprint and size == DIM * 4:
                    del pending[guid]
                else:
                    stale.append((guid,))
        if not self.readonly:
            with db:
                db.executemany("DELETE FROM vectors WHERE guid=?", stale)
        self.matrix, self.rows = matrix, rows
        self.score_cache.clear()
        self.pending = pending
        self.tokens = sum(estimate(x[1]) for x in pending.values())

    def _queue(self, db):
        with db:
            db.execute("DELETE FROM queued")
            db.executemany("INSERT INTO queued VALUES (?,?)",
                           ((g, h) for g, (h, _) in self.pending.items()))

    def _start(self, db):
        # If automatic updates are off, resume only the exact texts already approved.
        items = [(g, h, self.pending[g][1]) for g, h in db.execute("SELECT guid,hash FROM queued")
                 if g in self.pending and self.pending[g][0] == h]
        if not items:
            return
        self.cancel = threading.Event()
        self.running = True
        self.worker = threading.Thread(target=self._build, args=(items,), name="semantic-index", daemon=True)
        self.worker.start()

    def _client(self):
        return httpx.Client(headers={"Authorization": "Bearer " + self.key})

    def _build(self, items):
        iterator = _batches(items)
        def worker():
            try:
                with self._client() as client:
                    while not self.cancel.is_set():
                        with self.lock:
                            batch = next(iterator, None)
                        if not batch:
                            break
                        result = embed(client, [x[2] for x in batch], self.cancel)
                        if result is None:
                            break
                        vectors, cost, _ = result
                        with self.lock:
                            if not self.enabled:  # Explicit disable still discards late results.
                                return
                            with closing(self._db()) as db, db:
                                db.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?,?)",
                                               ((g, h, v.tobytes()) for (g, h, _), v in zip(batch, vectors)))
                                db.executemany("DELETE FROM queued WHERE guid=?", ((g,) for g, _, _ in batch))
                                db.execute("UPDATE settings SET cost=cost+?", (cost,))
                            self.cost += cost
                            for g, _, text in batch:
                                del self.pending[g]
                                self.tokens -= estimate(text)
            except Exception as exc:
                with self.lock:
                    self.error = str(exc) if isinstance(exc, IndexErrorMessage) else "Could not save this batch. Check disk space and retry."
                    self.cancel.set()

        try:
            # Both threads are daemons. Quitting during a slow network call
            # leaves the last committed batch intact without blocking app exit.
            other = threading.Thread(target=worker, name="embedding-batches", daemon=True)
            other.start()
            worker()
            other.join()
            with self.lock:
                if not self.closed and self.enabled:
                    with closing(self._db()) as db:
                        self._load(db)
                        if not self.error:
                            self.updated = datetime.now(timezone.utc).isoformat()
                            with db:
                                db.execute("UPDATE settings SET updated=?", (self.updated,))
        except Exception:
            self.error = "Could not open the local index. Check available disk space."
        finally:
            with self.lock:
                self.running = False

    def status(self):
        with self.lock:
            return dict(token=self.token, deck=self.deck, model=MODEL, total=len(self.notes),
                        skipped=self.skipped, shortened=self.shortened, remaining=len(self.pending),
                        enabled=bool(self.enabled), automatic=bool(self.automatic), running=self.running,
                        available=bool(self.rows and self.enabled), updated=self.updated, error=self.error,
                        tokens=self.tokens, estimate=self.tokens * PRICE, full_cost=self.full_tokens * PRICE,
                        cost=self.cost, batches=math.ceil(len(self.pending) / BATCH),
                        size=self.path.stat().st_size if self.path.exists() else 0)

    def change(self, action, automatic, token, *, approved_pending=None):
        if self.readonly:
            raise ValueError("This index is open for search only.")
        with self.lock:
            if self.closed or token != self.token:
                raise ValueError("The selected deck changed. Reopen Semantic search to review the estimate.")
            if action not in ("update", "rebuild", "delete", "disable", "automatic"):
                raise ValueError("Unknown index action.")
            if self.running and action != "disable":
                raise ValueError("Please wait for the current operation or turn off semantic search.")
            if action == "delete":
                self.path.unlink(missing_ok=True)
                self.enabled, self.automatic = False, True
                self.updated = self.error = ""
                self.cost = 0.
                self._clear()
                self.token = secrets.token_urlsafe(20)
                return self.status()
            if action == "disable":
                with closing(self._db()) as db, db:
                    db.execute("UPDATE settings SET enabled=0")
                    db.execute("DELETE FROM queued")
                self.cancel.set()
                self.enabled = False
                self.error = ""
                self.rows, self.matrix, self.queries = {}, array("f"), {}
                self.score_cache.clear()
                return self.status()
            if type(automatic) is not bool or (action == "automatic" and not self.enabled):
                raise ValueError("Choose whether to update automatically.")
            if not self.key:
                raise ValueError("Add an OpenRouter key in Setup.")
            self.automatic = automatic
            self.error = ""
            with closing(self._db()) as db:
                with db:
                    db.execute("UPDATE settings SET enabled=1, automatic=?", (automatic,))
                    if action == "rebuild":
                        db.execute("DELETE FROM vectors")
                        db.execute("UPDATE settings SET updated=''")
                        self.updated = ""
                        self._clear()
                if not self.enabled or approved_pending is not None:
                    self.enabled = True
                    self._load(db)
                if approved_pending is not None and not self.pending.keys() <= approved_pending.keys():
                    raise ValueError("The vector cache changed. Repeat --index preview before indexing.")
                if action != "automatic" or automatic:
                    self._queue(db)
                    self._start(db)
                else:
                    with db:
                        db.execute("DELETE FROM queued")
            return self.status()

    def _clear(self):
        self.rows, self.matrix, self.queries = {}, array("f"), {}
        self.score_cache.clear()
        self.pending = self.notes.copy()
        self.tokens = self.full_tokens

    def close(self):
        # Stop taking new batches. Let requests already sent commit their results
        # and cost before another snapshot reads the same queue. Never join under
        # the index lock, which the workers need in order to finish.
        with self.lock:
            self.closed = True
            self.cancel.set()
            worker = self.worker
        if worker:
            worker.join()
        with self.lock:
            self.score_cache.clear()
            self.enabled = False
            self.rows, self.matrix, self.queries = {}, array("f"), {}

    def nearest(self, *, query="", guid="", allowed=None, limit=40, usage=None):
        with self.lock:
            if not self.enabled or not self.rows:
                return []
            rows, matrix = self.rows, self.matrix
            if allowed is not None and not allowed:
                return []
            if guid:
                if guid not in rows:
                    return []
                start = rows[guid] * DIM
                vector = matrix[start:start + DIM]
            else:
                query = plain(query)
                if not query:
                    return []
                vector = self.queries.get(query)
        if vector is None:
            if not self.key:
                raise IndexErrorMessage("An OpenRouter key is required to embed the query.")
            with self._client() as client:
                result = embed(client, [query], threading.Event(), query=True)
            vectors, cost, tokens = result
            vector = vectors[0]
            if usage:
                usage.report(tokens, 0, {"prompt_tokens": tokens, "completion_tokens": 0, "cost": cost}, final=True)
            with self.lock:
                if not self.enabled or self.rows is not rows:
                    return []
                if not self.readonly:
                    with closing(self._db()) as db, db:
                        db.execute("UPDATE settings SET cost=cost+?", (cost,))
                self.cost += cost
                if len(self.queries) >= 64:
                    expired = next(iter(self.queries))
                    self.queries.pop(expired)
                    self.score_cache.pop(expired, None)
                self.queries[query] = vector
        # Consecutive result pages and filter changes share one cosine pass.
        # Never reuse a score after the vector matrix has been replaced.
        with self.lock:
            if not self.enabled or self.rows is not rows:
                return []
            scores = self.score_cache.get(query) if not guid else None
        if scores is None:
            scores = _scores(matrix, vector)
            if not guid:
                with self.lock:
                    if self.rows is not rows:
                        return []
                    if len(self.score_cache) >= 8:
                        self.score_cache.pop(next(iter(self.score_cache)))
                    self.score_cache[query] = scores
        if allowed is not None and len(allowed) < len(rows) // 2:
            candidates = ((scores[rows[g]], g) for g in allowed if g in rows)
        else:
            candidates = ((score, g) for g, score in zip(rows, scores) if allowed is None or g in allowed)
        top = heapq.nlargest(limit, ((score, g) for score, g in candidates if g != guid and score >= 0.30))
        if not top:
            return []
        cutoff = max(0.30, top[0][0] - 0.12)
        if not self.enabled or self.rows is not rows:
            return []
        return [g for score, g in top if score >= cutoff]


def detach():
    global _current
    with _lifecycle:
        if _current:
            _current.close()
        _current = None


def attach(*, preview=False):
    try:
        _attach(preview=preview)
    except (OSError, sqlite3.Error, ValueError):
        # A missing or damaged optional cache must never block ordinary startup.
        logging.getLogger(__name__).warning("Semantic index unavailable for this snapshot.")


def _attach(*, preview):
    """A new snapshot invalidates old workers, cached queries and vectors for edited notes."""
    global _current
    from . import ingest
    with _lifecycle:
        detach()
        if not ingest.DB_PATH.is_file() or not ingest.DB_PATH.stat().st_size:
            return
        with closing(sqlite3.connect(ingest.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            meta = dict(db.execute("SELECT key,value FROM meta"))
            deck = ingest.DECK_NAME or ""
            if meta.get("deck_path") != str(ingest.DECK_PATH) or meta.get("deck_name", "") != deck:
                return
            scope = scope_id(ingest.DECK_PATH, deck)
            folder = ingest.DB_PATH.parent / "semantic"
            if not preview:
                # An opt-out must not scan, normalize and retain the entire collection.
                path = folder / (scope + ".sqlite3")
                if not path.is_file():
                    return
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as cache:
                    row = cache.execute("SELECT enabled FROM settings WHERE id=1").fetchone()
                    if not row or not row[0]:
                        return
            _current = SemanticIndex(db, folder, scope, deck, os.environ.get("OPENROUTER_API_KEY", ""))


def current(*, preview=False):
    if preview and _current is None:
        with _lifecycle:
            if _current is None:
                attach(preview=True)
    return _current
