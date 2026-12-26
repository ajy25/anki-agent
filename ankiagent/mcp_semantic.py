"""Optional vector retrieval for local MCP clients. Only the CLI may embed a deck."""
from __future__ import annotations

from contextlib import closing
import json
import os
import sqlite3
import threading
import time
from typing import Any

from . import mcp_local, search, semantic
from .retrieval import _summary, bounded, strings
from .settings import EnvCredentials, data_dir


def _key():
    return (os.getenv("OPENROUTER_API_KEY", "").strip() or EnvCredentials(data_dir() / "mcp").get()
            or EnvCredentials(data_dir()).get())


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


class VectorSearch:
    """Read a matching Desktop index or a standalone MCP index without starting workers."""

    def __init__(self, service, *, local=False):
        self.service = service
        self.scope = semantic.scope_id(service.collection_path, service.deck_scope)
        self.local = local
        if local:
            self.scope = semantic.digest("\0".join((self.scope, mcp_local.MODEL, mcp_local.REVISION)))
        self.folder = service.db_path.parent / ("semantic-local" if local else "semantic")
        self.desktop = data_dir() / "cache" / "semantic"
        self._lock = threading.Lock()
        self._version = self._index = None
        self._origin = None

    def _load(self, con):
        name = self.scope + ".sqlite3"
        paths = [self.folder / name] if self.local else [self.folder / name, self.desktop / name]
        snapshot = con.execute("SELECT value FROM meta WHERE key='snapshot_at'").fetchone()
        version = (snapshot[0] if snapshot else None, _stamp(self.service.db_path), *map(_stamp, paths))
        if version != self._version:
            self._origin = self._index = None
            for origin, path in zip(("mcp", "desktop"), paths):
                if not path.is_file():
                    continue
                if self.local:
                    self._index = mcp_local.LocalIndex(con, path, self.service.deck_scope)
                    self._origin = origin
                    break
                index = semantic.SemanticIndex(con, path.parent, self.scope, self.service.deck_scope,
                                               _key(), readonly=True)
                if index.enabled:
                    self._origin, self._index = origin, index
                    if origin == "mcp":
                        # Fill gaps at runtime without writing either cache or loading a second matrix.
                        for guid, _, data in self._desktop_rows(index.pending, copy=True):
                            self._origin = "mcp+desktop"
                            index.rows[guid] = len(index.rows)
                            index.matrix.frombytes(data)
                            index.tokens -= semantic.estimate(index.pending.pop(guid)[1])
                    break
            self._version = version
        return self._index

    def status(self, con):
        with self._lock:
            try:
                index = self._load(con)
            except (sqlite3.Error, OSError, RuntimeError, ValueError):
                return {"available": False, "error": "Cannot read vector cache. Check the index and key settings."}
            available = bool(index and index.rows)
            if self.local:
                text_queries = bool(available and not index.failed and
                                    (index.encoder is not None or mcp_local.model_available()))
                hint = ("GUIDs and text queries stay local." if text_queries else
                        "Local text model unavailable. Use indexed GUIDs or rerun setup with --index local.")
            else:
                text_queries = bool(available and index.key)
                hint = "GUIDs stay local. Text queries use OpenRouter credits."
            return {"available": available, "origin": self._origin,
                    "provider": "local" if self.local else "openrouter",
                    "model": mcp_local.MODEL if self.local else semantic.MODEL,
                    "indexed": len(index.rows) if index else 0,
                    "pending": len(index.pending) if index else None,
                    "text_queries": text_queries, "hint": hint}

    def _desktop_rows(self, pending, *, copy=False):
        """Stream only matching Desktop rows, even when a partial MCP cache exists."""
        path = self.desktop / (self.scope + ".sqlite3")
        if not pending or not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute("SELECT enabled FROM settings WHERE id=1").fetchone()[0]:
                return
            column = "data" if copy else "length(data)"
            for guid, digest, data in db.execute(f"SELECT guid,hash,{column} FROM vectors"):
                item = pending.get(guid)
                if item and item[0] == digest and (len(data) if copy else data) == semantic.DIM * 4:
                    yield guid, digest, data

    def _cloud_build(self, index, reusable, progress):
        index.key = _key()
        if not index.key:
            raise ValueError("OpenRouter needs a key. Run python3 install_mcp.py --save-openrouter-key "
                             "in your own terminal or set OPENROUTER_API_KEY and retry. Never paste keys in chat.")
        if not index.pending:
            if self._origin == "desktop" or (index.enabled and not reusable):
                return
        if self.folder.resolve() == self.desktop.resolve():
            raise ValueError("Use a separate --cache-dir for MCP.")
        # The preview opened this cache read-only. Only the approved setup step writes.
        index.readonly = False
        if reusable:
            with closing(index._db()) as db, db:
                db.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?,?)",
                               self._desktop_rows(reusable, copy=True))
        self._origin = "mcp"
        index.change("update", False, index.token, approved_pending=index.pending)
        while (state := index.status())["running"]:
            if progress:
                progress(state["total"] - state["remaining"], state["total"])
            time.sleep(0.2)
        if index.error:
            raise ValueError(index.error)

    def prepare(self, build=False, progress=None, plan=None):
        """Preview with hashes only. Bind an approved build to the exact scope and pending text."""
        with self.service.connect() as con, self._lock:
            self._version = self._index = None
            path = self.folder / (self.scope + ".sqlite3")
            self._origin = "mcp" if path.is_file() else None
            reusable = {}
            if self.local:
                index = mcp_local.LocalIndex(con, path, self.service.deck_scope, load_vectors=False)
            else:
                index = semantic.SemanticIndex(con, self.folder, self.scope, self.service.deck_scope,
                                               "", readonly=True, load_vectors=False)
                for guid, _, _ in self._desktop_rows(index.pending):
                    reusable[guid] = index.pending.pop(guid)
                if reusable:
                    self._origin = self._origin or "desktop"
                    index.tokens = sum(semantic.estimate(x[1]) for x in index.pending.values())
            result = index.status()
            identifier = semantic.digest(json.dumps([
                self.scope, str(path.resolve()), result["model"], result["total"],
                sorted((g, h) for g, (h, _) in index.pending.items())]))
            if build:
                if plan is not None and plan != identifier:
                    raise ValueError("The profile, deck or pending notes changed. Repeat --index preview.")
                if not result["total"]:
                    raise ValueError("No note text found. Check the profile and deck before indexing.")
                if self.local:
                    try:
                        index.build(progress)
                    except semantic.IndexErrorMessage as exc:
                        raise ValueError(str(exc)) from None
                    self._origin = "mcp"
                else:
                    self._cloud_build(index, reusable, progress)
                result = index.status()
            needs_merge = bool(reusable and self._origin == "mcp" and not build)
            action = ("empty" if not result["total"] else "update" if needs_merge else
                      "reuse" if not result["remaining"] else "update" if self._origin else "create")
            return {**{k: result[k] for k in ("deck", "model", "total", "remaining", "skipped",
                                              "tokens", "estimate", "cost", "updated")},
                    "origin": self._origin or "mcp", "indexed": result["total"] - result["remaining"],
                    "plan": identifier, "reusable": len(reusable),
                    "estimate_unit": "USD for pending notes", "action": action,
                    "details": ("Download MiniLM and its Python dependencies. Embeddings stay on this computer."
                                if self.local else "Plain fronts, backs and future text queries go to OpenRouter "
                                "and can cost credits. A key is required.")}

    def search_similar_notes(self, query: str = "", guid: str = "", deck: str = "",
                             exact_tags: list[str] | None = None, limit: int = 10,
                             hybrid: bool = True) -> dict[str, Any]:
        """Find related notes by a local seed GUID OR a plain-language query. Check collection_status
        for the query provider. Leave hybrid on to combine keyword and vector ranks.
        Use search_notes for exact phrases and operators. Results are a bounded shortlist.
        """
        bounded(limit, 1, 50, "limit")
        query, guid = query.strip(), guid.strip()
        if bool(query) == bool(guid) or len(query) > 2000 or len(guid) > 200:
            raise ValueError("Supply one plain query (up to 2000 characters) or one note GUID.")
        if query and not search.plain_semantic_query(query):
            raise ValueError("Use search_notes for quoted phrases, identifiers and field operators.")
        tags = strings(exact_tags, "exact_tags", 20) if exact_tags else []
        with self.service.connect() as con, self._lock:
            index = self._load(con)
            if not index or not index.rows:
                raise ValueError("No matching vectors. Check collection_status or use search_notes.")
            clauses, args = search._conditions(search.parse_query(""), deck, "", (), tags, (), None)
            filters = " AND ".join(clauses) or "1"
            allowed = None
            if clauses:
                allowed = {r[0] for r in con.execute(f"SELECT n.guid FROM notes n WHERE {filters}", args)}
            if guid and (guid not in index.rows or (allowed is not None and guid not in allowed)):
                raise ValueError("Seed note is outside the selected scope or has no current vector.")
            keywords = []
            parsed = search.parse_query(query)
            if hybrid and query and parsed.fts:
                keywords = [r[0] for r in con.execute(
                    f"SELECT n.guid FROM notes n JOIN notes_fts f ON f.guid=n.guid WHERE {filters} "
                    f"AND notes_fts MATCH ? ORDER BY {search.BM25}, n.guid LIMIT 100", [*args, parsed.fts])]
            before = index.cost
            warning = None
            try:
                related = index.nearest(query=query, guid=guid, allowed=allowed, limit=100)
            except (semantic.IndexErrorMessage, KeyError, TypeError, ValueError, OverflowError):
                warning = ("Local model unavailable. Use search_notes." if self.local else
                           "Embedding unavailable. Check your OpenRouter key and credits or use search_notes.")
                if not keywords:
                    raise ValueError(warning) from None
                related = []
            ranked = search.fuse_ranks(keywords, related)[:limit]
            notes = search._hydrate(con, ranked)
            matches = [{**_summary(notes[g]),
                        "match_type": "keyword_and_vector" if g in keywords and g in related
                        else "keyword" if g in keywords else "vector"} for g in ranked]
            return {"unit": "note", "notes": matches, "returned": len(matches), "origin": self._origin,
                    "query_cost_usd": index.cost - before, "warning": warning,
                    "ranking": "Bounded reciprocal rank fusion" if keywords else "Cosine similarity"}
