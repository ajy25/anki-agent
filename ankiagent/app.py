"""Flask app for the Anki Agent interface.

Routes
------
GET  /                  HTML shell
GET  /api/search        q=, limit=, tags=  (BM25 deck search)
POST /api/search_assist  plain-English -> tag/keyword search plan
POST /api/deep_search   pooled candidates -> per-card screening (human-in-loop)
GET  /api/note/<guid>   full note by GUID
GET  /api/tags          top tags (count-desc)
GET  /api/decks         deck/subdeck hierarchy with note counts
GET  /api/stats         index stats
GET  /media            filename=  (images from Anki's media folder)
POST /api/tutor         multi-turn deck-grounded tutor (agentic, cited); read-only

Moving cards (writes to Anki via native Anki, see organize.py)
GET  /api/anki/decks        live deck names for the move picker
POST /api/move/preview      nids + target -> what would move (read-only)
POST /api/move              nids + target -> move cards (user-confirmed)
GET  /api/moves             recent moves (undo history)
POST /api/moves/<id>/undo   reverse a move or suspend batch
"""

from __future__ import annotations

import os
import json
import queue
import sqlite3
import threading
from pathlib import Path

import bleach
from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, render_template, request, send_file

from .ingest import DECK_PATH, ensure_built
from .media import IMAGE_TYPES, is_media_filename, resolve_media_dir, rewrite_image_sources
from .parse import DISPLAY_ALLOWED_ATTRS, DISPLAY_ALLOWED_TAGS
from . import ambient, ingest, search, semantic, study
from .llm_client import available_models, effort_levels, get_effort, get_model, model_groups

load_dotenv()

app = Flask(
    __name__,
    static_folder="static",
    template_folder="templates",
)
app.config["MEDIA_DIR"] = resolve_media_dir(DECK_PATH)

# DesktopManager owns startup and profile changes. Only the browser entry point
# initializes here, so an Anki write during a Desktop build cannot trigger a second one.
if "ANKIAGENT_PROVIDERS" not in os.environ:
    _stats = ensure_built()
    semantic.attach()
    if _stats:
        app.logger.info(
            "Built index: %d notes, %d tags in %.1fs",
            _stats["notes"], _stats["tags"], _stats["seconds"],
        )


def _sanitize(html_str: str) -> str:
    if not html_str:
        return ""
    cleaned = bleach.clean(
        html_str,
        tags=DISPLAY_ALLOWED_TAGS,
        attributes=DISPLAY_ALLOWED_ATTRS,
        protocols=["http", "https", "mailto"],
        strip=True,
    )
    return rewrite_image_sources(cleaned)


def _present(note: dict) -> dict:
    """Apply bleach to HTML fields before sending to the client."""
    out = dict(note)
    out["front_html"] = _sanitize(note.get("front_html", ""))
    out["back_html"] = _sanitize(note.get("back_html", ""))
    out["extras_html"] = [_sanitize(x) for x in note.get("extras_html", [])]
    return out


@app.route("/")
def index():
    return render_template("index.html", models=available_models(), default_model=get_model(),
                           model_groups=model_groups(), effort_levels=effort_levels, get_effort=get_effort)


@app.route("/media")
def media_image():
    """Serve only image files inside the configured Anki media directory."""
    filename = request.args.get("filename", "")
    if not is_media_filename(filename):
        abort(404)
    mimetype = IMAGE_TYPES.get(Path(filename).suffix.lower())
    if not mimetype:
        abort(404)
    root = Path(app.config["MEDIA_DIR"]).resolve()
    image = (root / filename).resolve()
    if not image.is_relative_to(root) or not image.is_file():
        abort(404)
    response = send_file(image, mimetype=mimetype, conditional=True)
    response.headers["X-Content-Type-Options"] = "nosniff"
    # SVGs may contain active content; allow their embedded images and styles,
    # while preventing scripts even if a file is opened directly in a tab.
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
    )
    return response


@app.route("/api/stats")
def api_stats():
    stats = search.stats()
    meta = dict(search.get_conn().execute("SELECT key,value FROM meta"))
    info = ingest.source_signature(ingest.DECK_PATH) if ingest.DECK_PATH.is_file() else None
    index = semantic.current()
    return jsonify({
        "semantic": index.status() if index else None,
        **stats, "snapshot_at": meta.get("snapshot_at"),
        "states_available": meta.get("card_states_available") == "1",
        "changed": info != json.loads(meta.get("source_signature", "{}")) if info else None,
    })


@app.post("/api/refresh")
def api_refresh():
    from .organize import refresh_index
    try:
        refresh_index()
    except (ValueError, OSError, RuntimeError) as error:
        return jsonify(error=str(error)), 409
    return api_stats()


@app.route("/api/semantic", methods=["GET", "POST"])
def api_semantic():
    index = semantic.current(preview=request.method == "GET")
    if not index:
        return jsonify(error="Semantic search is unavailable. Refresh your deck and try again."), 409
    if request.method == "GET":
        return jsonify(index.status()), 200, {"Cache-Control": "no-store"}
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a search settings object."), 400
    try:
        return jsonify(index.change(data.get("action"), data.get("automatic"), data.get("token")))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except (OSError, sqlite3.Error):
        return jsonify(error="Could not update the local index. Check available disk space."), 409


@app.get("/api/id-branches")
def api_id_branches():
    return jsonify(study.branches(search.get_conn()))


@app.route("/api/tags")
def api_tags():
    limit = int(request.args.get("limit", 200))
    limit = max(1, min(limit, 1000))
    return jsonify([{"tag": t, "count": c} for t, c in search.top_tags(limit)])


@app.route("/api/decks")
def api_decks():
    """Deck/subdeck hierarchy (nested, with inclusive note counts)."""
    return jsonify(search.deck_tree())


@app.route("/api/sidebar_tags")
def api_sidebar_tags():
    """Most-used deck tags for the sidebar quick-filter list."""
    limit = int(request.args.get("limit", 40))
    limit = max(1, min(limit, 200))
    return jsonify(search.sidebar_tags(limit))


@app.route("/api/note/<guid>")
def api_note(guid: str):
    note = search.get_note(guid)
    if not note:
        return jsonify({"error": "not_found"}), 404
    return jsonify(_present(note))


def _sidebar_tags(data) -> list[str]:
    """Preserve full tag paths, including commas, and support older CSV clients."""
    if not hasattr(data, "get"):
        raise ValueError("Expected a search object.")
    raw = data.getlist("tag") if hasattr(data, "getlist") and "tag" in data else data.get("tags", [])
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise ValueError("Expected a list of tag paths.")
    return list(dict.fromkeys(t.strip() for t in raw if t.strip()))


@app.get("/api/search")
@app.post("/api/question-ids")
@app.post("/api/hybrid-search")
def api_search():
    by_id = request.path == "/api/question-ids"
    hybrid = request.path == "/api/hybrid-search"
    data = (request.get_json(silent=True) or {}) if request.method == "POST" else request.args
    if not hasattr(data, "get"):
        return jsonify(error="Expected a search object."), 400
    q = "" if by_id else str(data.get("q", "")).strip()
    deck = str(data.get("deck", "")).strip()
    state = str(data.get("state", ""))
    block = None
    question_tags = None
    try:
        tags = _sidebar_tags(data)
        limit = max(1, min(int(data.get("limit", 30)), 100))
        offset = max(0, min(int(data.get("offset", 0)), 10**9))
        if by_id:
            con = search.get_conn()
            mapping = study.id_tags(con, data.get("ids"), data.get("tag_prefix"))
            question_tags = [t for group in mapping.values() for t in group]
            block = study.block(con, mapping, deck, state, tags)
        page = search.search_page(q, limit=limit, offset=offset, count=True, deck=deck,
                                  exact_tags=tags, state=state, question_tags=question_tags,
                                  semantic_query=q if hybrid else "")
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400
    search.add_badges(page["results"], deck)
    return jsonify({**page, "mode": "ids" if by_id else "fast", "query": q, "tags": tags,
                    "deck": deck, "block": block, "offset": offset, "limit": limit, "debug": {},
                    "results": [_present(r) for r in page["results"]]})


@app.route("/api/search_assist", methods=["POST"])
def api_search_assist():
    """AI-assisted search: plain-English request -> tag/keyword plan.

    Body: {"q": "<plain english>", "limit": <int>}
    Returns {query, plan, results, guids, debug}. `guids` is every
    matching note id, in result order, for the bulk Anki-search button.
    """
    data = request.get_json(silent=True) or {}
    try:
        tags = _sidebar_tags(data)
        model = get_model(data.get("model"))
        effort = get_effort(model, data.get("effort"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    q = str(data.get("q", "")).strip()
    deck = str(data.get("deck", "")).strip()
    # AI-assisted search is uncapped: return every matching card. The ceiling
    # is a safety bound far above any real deck size, not a result limit.
    limit = int(data.get("limit", 100000))
    limit = max(1, min(limit, 100000))
    if not q:
        return jsonify({"query": q, "plan": {}, "results": [],
                        "guids": [], "debug": {"error": "empty"}})
    if data.get("stream") is True:
        def run(emit, cancelled):
            from .llm import assisted_search
            results, plan, debug = assisted_search(q, limit=limit, deck=deck, exact_tags=tags, model=model, effort=effort,
                on_event=emit, cancelled=cancelled)
            search.add_badges(results, deck)
            return {"query": q, "plan": plan, "results": [_present(r) for r in results],
                "guids": [r.get("guid") for r in results if r.get("guid")],
                "ids": [r.get("nid") for r in results if r.get("nid")], "debug": debug}
        return _stream_response(run, "AI search failed. Please try again.")
    try:
        from .llm import assisted_search
        results, plan, debug = assisted_search(q, limit=limit, deck=deck, exact_tags=tags, model=model, effort=effort)
    except Exception as e:
        app.logger.warning("assisted_search failed: %s", e)
        return jsonify({"query": q, "plan": {}, "results": [],
                        "guids": [], "debug": {"error": str(e)}}), 500
    search.add_badges(results, deck)
    presented = [_present(r) for r in results]
    return jsonify({
        "query": q,
        "plan": plan,
        "results": presented,
        "guids": [r.get("guid") for r in results if r.get("guid")],
        "ids": [r.get("nid") for r in results if r.get("nid")],
        "debug": debug,
    })


@app.route("/api/deep_search", methods=["POST"])
def api_deep_search():
    """Deep AI search: pool candidates, optionally ask the user to narrow,
    then screen each card for a precise include/exclude.

    Body: {"q": "<plain english>", "refinements": ["..."], "confirm": <bool>}
    Returns either:
      {status:"clarify", message, candidate_count, facets, plan, debug}
    or
      {status:"results", results, guids, candidate_count, plan, debug}
    """
    data = request.get_json(silent=True) or {}
    try:
        tags = _sidebar_tags(data)
        model = get_model(data.get("model"))
        effort = get_effort(model, data.get("effort"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    q = str(data.get("q", "")).strip()
    raw_refs = data.get("refinements") or []
    refinements = [
        str(r).strip() for r in raw_refs
        if isinstance(r, str) and str(r).strip()
    ]
    confirm = bool(data.get("confirm"))
    deck = str(data.get("deck", "")).strip()
    if not q:
        return jsonify({"status": "results", "query": q, "results": [],
                        "guids": [], "plan": {}, "debug": {"error": "empty"}})
    if data.get("stream") is True:
        def run(emit, cancelled):
            from .llm import deep_search
            out = deep_search(q, refinements=refinements, confirm=confirm, deck=deck, exact_tags=tags, model=model, effort=effort,
                on_event=emit, cancelled=cancelled)
            results = out.get("results") or []
            search.add_badges(results, deck)
            return {**out, "query": q,
                "results": [{**_present(r), "deep_why": r.get("deep_why", "")} for r in results],
                "guids": [r.get("guid") for r in results if r.get("guid")],
                "ids": [r.get("nid") for r in results if r.get("nid")]}
        return _stream_response(run, "Deep search failed. Please try again.")
    try:
        from .llm import deep_search
        out = deep_search(q, refinements=refinements, confirm=confirm, deck=deck, exact_tags=tags, model=model, effort=effort)
    except Exception as e:
        app.logger.warning("deep_search failed: %s", e)
        return jsonify({"status": "error", "query": q, "results": [],
                        "guids": [], "plan": {}, "debug": {"error": str(e)}}), 500

    if out.get("status") == "clarify":
        return jsonify({
            "status": "clarify",
            "query": q,
            "message": out.get("message", ""),
            "candidate_count": out.get("candidate_count"),
            "facets": out.get("facets", []),
            "plan": out.get("plan", {}),
            "debug": out.get("debug", {}),
        })

    results = out.get("results") or []
    search.add_badges(results, deck)
    presented = [{**_present(r), "deep_why": r.get("deep_why", "")} for r in results]
    return jsonify({
        "status": "results",
        "query": q,
        "plan": out.get("plan", {}),
        "results": presented,
        "guids": [r.get("guid") for r in results if r.get("guid")],
        "ids": [r.get("nid") for r in results if r.get("nid")],
        "candidate_count": out.get("candidate_count"),
        "debug": out.get("debug", {}),
    })


# ---------------------------------------------------------------------------
# Moving cards between decks (native Anki writes)
# ---------------------------------------------------------------------------

_WRITE_PATHS = ("/api/semantic", "/api/hybrid-search", "/api/move", "/api/moves", "/api/tutor/settings", "/api/refresh")


@app.before_request
def _guard_writes():
    """Only the app's own page may trigger writes.

    Requiring a JSON body forces a CORS preflight for any cross-site request
    (which this server never approves), and a present Origin must match us.
    """
    if request.method != "POST" or not request.path.startswith(_WRITE_PATHS):
        return None
    origin = request.headers.get("Origin")
    if origin and origin.split("://", 1)[-1] != request.host:
        return jsonify({"error": "Cross-site request refused."}), 403
    if not request.is_json:
        return jsonify({"error": "Expected a JSON request."}), 415
    return None


@app.route("/api/tutor/settings", methods=["GET", "POST"])
def api_tutor_settings():
    from .tutor_settings import default_prompts, read_prompts, save_prompts
    mode = request.args.get("mode", "tutor")
    if mode not in ("tutor", "ambient"):
        return jsonify(error="Choose Tutor or Ambient Tutor."), 400
    is_ambient = mode == "ambient"
    try:
        if request.method == "POST":
            settings = save_prompts(request.get_json(silent=True), ambient=is_ambient)
        else:
            settings = read_prompts(ambient=is_ambient)
        response = jsonify({"settings": settings, "defaults": default_prompts(ambient=is_ambient)})
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    except OSError:
        response = jsonify(error="Couldn't save Tutor settings. Please try again.")
        response.status_code = 500
    response.headers["Cache-Control"] = "no-store"
    return response


def _anki_error(e: Exception):
    from .desktop_collection import CollectionError
    from .organize import StalePreview
    if isinstance(e, StalePreview):
        return jsonify({"error": str(e), "preview_required": True}), 409
    if isinstance(e, ValueError):
        return jsonify({"error": str(e)}), 400
    if isinstance(e, CollectionError):
        return jsonify({"error": str(e), "anki_unavailable": True}), 503
    app.logger.warning("Anki change failed: %s", e)
    return jsonify({"error": "Something went wrong talking to Anki. Check Recent changes before trying again."}), 500


@app.route("/api/anki/status")
def api_anki_status():
    """Read-only runtime check for manual moves."""
    from . import desktop_collection
    try:
        from .live import call
        if call(ingest.DECK_PATH, ingest.DECK_NAME, "get_reviewer_state", optional=True):
            response = jsonify({"connected": True, "backend": "live"})
        else:
            desktop_collection.snapshot(ingest.DECK_PATH)
            desktop_collection.runtime()
            response = jsonify({"connected": True, "backend": "native"})
    except Exception as e:
        response = app.make_response(_anki_error(e))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/anki/decks")
def api_anki_decks():
    """Every deck in the live Anki collection, for the picker."""
    from . import desktop_collection
    try:
        view = desktop_collection.snapshot(ingest.DECK_PATH)
        return jsonify({"decks": sorted(view.decks, key=str.casefold)})
    except Exception as e:
        return _anki_error(e)


@app.route("/api/move/preview", methods=["POST"])
def api_move_preview():
    """Body: {"nids": [...], "target": "GI"} -> what a move would do. Read-only."""
    from . import organize
    data = request.get_json(silent=True) or {}
    try:
        nids = organize.clean_nids(data.get("nids"))
        return jsonify(organize.preview_move(nids, data.get("target"), str(data.get("source") or "")))
    except Exception as e:
        return _anki_error(e)


@app.route("/api/move", methods=["POST"])
def api_move():
    """Body: {"nids": [...], "target": "GI", "label": "..."} -> move the cards.

    Only ever called from the user's Confirm click in the move dialog.
    """
    from . import organize
    data = request.get_json(silent=True) or {}
    try:
        nids = organize.clean_nids(data.get("nids"))
        return jsonify(organize.move_notes(nids, data.get("target"), preview_id=data.get("preview_id"),
                                          label=str(data.get("label") or ""), source=str(data.get("source") or "")))
    except Exception as e:
        return _anki_error(e)


NOTES_PAGE_MAX = 100


@app.route("/api/notes", methods=["POST"])
def api_notes():
    """Body: {"nids": [...]} (up to 100) -> full notes for a change preview,
    in the requested order. Read-only. Notes missing from this app's index are
    listed in `missing` so the UI can say why they can't be shown."""
    data = request.get_json(silent=True) or {}
    raw = data.get("nids")
    if not isinstance(raw, list) or len(raw) > NOTES_PAGE_MAX:
        return jsonify({"error": f"Send a list of up to {NOTES_PAGE_MAX} note ids."}), 400
    try:
        nids = [int(n) for n in raw]
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid note id."}), 400
    found = search.notes_by_nids(nids)
    return jsonify({
        "notes": [_present(found[n]) for n in nids if n in found],
        "missing": [n for n in nids if n not in found],
    })


@app.route("/api/moves")
def api_moves():
    from . import organize
    return jsonify({"moves": organize.list_moves()})


@app.route("/api/moves/<move_id>/undo", methods=["POST"])
def api_move_undo(move_id: str):
    from . import organize
    try:
        return jsonify(organize.undo_move(move_id))
    except Exception as e:
        return _anki_error(e)


def _stream_response(run, failure_message: str) -> Response:
    """Bridge synchronous inference to SSE with backpressure and cancellation."""
    from .llm import TutorCancelled
    events = queue.Queue(maxsize=64)
    cancelled = threading.Event()

    def emit(event):
        while not cancelled.is_set():
            try:
                events.put(event, timeout=0.25)
                return
            except queue.Full:
                continue
        raise TutorCancelled()

    def work():
        try:
            payload = run(emit, cancelled)
            debug = payload.get("debug") or {}
            if debug.get("error") or debug.get("finalize_error"):
                emit({**payload, "event": "error", "error": debug.get("user_error") or failure_message})
            else:
                emit({**payload, "event": "done"})
        except TutorCancelled:
            pass
        except Exception as error:
            app.logger.warning("Streaming request failed: %s", error)
            if not cancelled.is_set():
                try:
                    emit({"event": "error", "error": failure_message})
                except TutorCancelled:
                    pass

    def generate():
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        try:
            yield 'event: start\ndata: {}\n\n'
            while not cancelled.is_set():
                try:
                    event = events.get(timeout=10)
                except queue.Empty:
                    yield ': keepalive\n\n'
                    continue
                yield f"event: {event['event']}\ndata: {json.dumps(event)}\n\n"
                if event["event"] in ("done", "error"):
                    return
        finally:
            cancelled.set()

    response = Response(generate(), mimetype="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
    })
    response.call_on_close(cancelled.set)
    return response


@app.get("/api/ambient/addon")
def ambient_addon():
    return Response(ambient.addon_package(), mimetype="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{ambient.ADDON_NAME}"'})


@app.get("/api/ambient/status")
def ambient_status():
    origin = request.headers.get("Origin")
    if origin and origin != request.host_url.rstrip("/"):
        abort(403)
    return jsonify(status=ambient.setup_status()), {"Cache-Control": "no-store"}


@app.get("/api/ambient/events")
def ambient_events():
    origin = request.headers.get("Origin")
    if origin and origin != request.host_url.rstrip("/"):
        abort(403)
    stream = ambient.review_stream(request.args.get("deck", ""), request.environ.get("ankiagent.ready"),
                                   lookahead=request.args.get("lookahead") == "1")
    return Response(stream, mimetype="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.route("/api/tutor", methods=["POST"])
def api_tutor():
    """Answer the current user message with read-only deck search and citations."""
    from .llm import tutor_chat

    failure = "The tutor couldn't produce an answer after multiple attempts. Please try again shortly."
    data = request.get_json(silent=True) or {}
    try:
        model = get_model(data.get("model"))
        effort = get_effort(model, data.get("effort"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    raw = data.get("messages") or []
    # Validate the actual current turn before cleaning history. Skipping an
    # empty/malformed last turn must not silently replay an earlier question.
    if (
        not isinstance(raw, list) or not raw or not isinstance(raw[-1], dict)
        or raw[-1].get("role") != "user"
        or not isinstance(raw[-1].get("content"), str)
        or not raw[-1]["content"].strip()
    ):
        return jsonify({"error": "need_user_message"}), 400
    cleaned: list[dict] = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content", "")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        cleaned.append({"role": role, "content": content})
    if not cleaned or cleaned[-1]["role"] != "user":
        return jsonify({"error": "need_user_message"}), 400
    deck = str(data.get("deck", "")).strip()
    options = {}
    if "ambient_card_id" in data:
        note = ambient.review_note(data["ambient_card_id"], deck, cleaned[-1]["content"])
        if not note or len(cleaned) != 1:
            return jsonify(error="The indexed card changed. Refresh your deck."), 409
        options["review_note"] = note
    elif data.get("ambient") is True:
        options["ambient"] = True
    if options and data.get("ambient_style") == "preceptor":
        options["preceptor"] = True

    def payload(answer, sources, debug):
        search.add_badges(sources, deck)
        out = {"answer": answer, "sources": [
            {**_present(s), "ref": s.get("ref"), "cited": s.get("cited", False)} for s in sources
        ]}
        out["debug"] = debug
        return out

    if data.get("stream") is True:
        def run(emit, cancelled):
            return payload(*tutor_chat(cleaned, deck=deck, model=model, effort=effort, on_event=emit, cancelled=cancelled, **options))
        return _stream_response(run, failure)
    try:
        answer, sources, debug = tutor_chat(cleaned, deck=deck, model=model, effort=effort, **options)
    except Exception as e:
        app.logger.warning("tutor_chat failed: %s", e)
        return jsonify({"error": str(e)}), 500
    if debug.get("error") or debug.get("finalize_error"):
        app.logger.warning(
            "The tutor failed after retries: model=%s retries=%d error=%s",
            model, debug.get("response_retries", 0),
            debug.get("error") or debug.get("finalize_error"),
        )
        return jsonify({"error": debug.get("user_error") or failure, "sources": [], "debug": debug}), 502
    return jsonify(payload(answer, sources, debug))


def main() -> None:
    """Run the dev server (browser workflow). See run.py / launcher.py."""
    port = int(os.environ.get("PORT", "5050"))
    app.run(host="127.0.0.1", port=port, debug=True)


if __name__ == "__main__":
    main()
