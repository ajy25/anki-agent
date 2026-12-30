"""Runs inside Anki. Live is opt-in per local profile."""
from __future__ import annotations

from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time

from . import live

LIVE_ENABLED = "ankiagent_live_enabled"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inside(deck, scope):
    return not scope or deck == scope or deck.startswith(scope + "::")


def scoped(col, card, scope):
    return inside(col.decks.name(card.did), scope) and (
        not card.odid or inside(col.decks.name(card.odid), scope))


def snapshot(col, name):
    require(re.fullmatch(r"snapshot-[a-z0-9_]{8}", name), "Invalid snapshot name.")
    folder = live.directory() / name
    live.private_dir(folder)
    dest = folder / "collection.anki2"
    require(not dest.exists() and not dest.is_symlink(), "Snapshot already exists.")
    col.db.execute("VACUUM INTO ?", str(dest))
    return {"ready": True}


def apply_batch(col, scope, path, sha256):
    """Use the same one-use journals and verification code as the closed-app workers."""
    from . import native_moves as moves
    from . import native_workspace as ws
    from anki.collection import OpChanges

    path = Path(path)
    kind = path.parent.parent.name
    require(path.is_absolute() and path == path.resolve() and path.name == "record.json"
            and kind in ("workspace-changes", "deck-changes", "desktop-changes"),
            "Invalid change journal.")
    live.private_dir(path.parent)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == sha256, "Journal changed.")
    record = json.loads(raw)
    require(record["status"] == "pending" and record["scope"] == scope
            and Path(record["collection"]).resolve() == Path(col.path).resolve(),
            "Wrong collection, scope or previously processed change.")
    try:
        moves.check_source(record)
        if kind == "workspace-changes":
            task = dict(record["task"], scope=scope, inbox=record["inbox"], media=col.media.dir())
            ws.mutate(ws.Session(col, task), path, record)
        else:
            moves.apply(col, path, record)
        moves.save(path, record, "applied")
    except Exception as exc:
        if record["status"] == "pending":
            moves.save(path, record, "rejected", str(exc))
        elif record["status"] == "in_progress":
            moves.save(path, record, "uncertain", "Check collection and backup before retrying.")
        raise
    # Include every affected view, even for multi-operation batches.
    return OpChanges(card=True, note=True, deck=True, tag=True, deck_config=True,
                     browser_table=True, browser_sidebar=True, note_text=True, study_queues=True)


class Live:
    def __init__(self, mw, hooks, server_type):
        self.mw, self.server_type = mw, server_type
        self.server = self.token = self.collection = None
        self.pending = set()
        self.history = deque(maxlen=500)
        self.visit = None
        self.menu = mw.form.menuTools.addAction("Anki Agent Live")
        self.menu.setCheckable(True)
        self.menu.triggered.connect(self.toggle)
        hooks.profile_did_open.append(self.restore)
        hooks.profile_will_close.append(self.close)
        hooks.state_did_undo.append(self.on_undo)

    def restore(self):
        # Only the preference persists. Each open creates fresh credentials.
        if self.mw.pm.profile.get(LIVE_ENABLED) is True:
            self.enable()

    def enable(self):
        if self.token:
            return
        try:
            self.open()
        except Exception as exc:
            from aqt.utils import showWarning
            self.close()
            showWarning(f"Could not enable Anki Agent Live. {exc}")

    def toggle(self, enabled):
        if enabled:
            self.enable()
            if not self.token:
                return
        else:
            self.close()
        # Anki's local profile preferences are separate from the synced collection.
        pm = self.mw.pm
        pm.profile[LIVE_ENABLED] = bool(enabled)
        try:
            pm.save()
        except Exception as exc:
            from aqt.utils import showWarning
            showWarning(f"Could not save the Anki Agent Live preference. Check it again after restarting Anki. {exc}")

    def open(self):
        from aqt.qt import QTimer
        require(self.mw.col is not None, "Open a profile first.")
        root = live.directory()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        live.private_dir(root)
        self.collection = Path(self.mw.col.path).resolve()
        address, key = live.endpoints(self.collection)
        self.server = self.server_type()
        self.server.setSocketOptions(self.server_type.SocketOption.UserAccessOption)
        if address.is_socket():
            self.server_type.removeServer(str(address))
        require(self.server.listen(str(address)), self.server.errorString())
        self.token = secrets.token_hex(32)
        key.unlink(missing_ok=True)
        with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(self.token)
        self.server.newConnection.connect(self.accept)
        self.menu.setChecked(True)
        self.visit = secrets.token_hex(16)
        self.timer = QTimer

    def close(self, *_):
        self.menu.setChecked(False)
        if self.server:
            self.server.close()
            self.server.deleteLater()
        for client in tuple(self.pending):
            client.abort()
        collection = self.collection
        self.server = self.collection = self.token = self.visit = None
        self.history.clear()
        if collection:
            live.endpoints(collection)[1].unlink(missing_ok=True)

    def shown(self, card, phase):
        if self.token:
            # Invalidate commands even on a redraw of the same card.
            self.visit = secrets.token_hex(16) if card else None

    def graded(self, card, grade):
        if not self.token:
            return
        self.visit = None
        col = self.mw.col
        item = dict(card_id=card.id, note_id=card.nid, deck=col.decks.name(card.did),
                    grade=grade, at=time.time(), review_id=secrets.token_hex(16), undone=False)
        status = col.undo_status()
        step = status.last_step if status.undo == col.tr.actions_answer_card() else None
        self.history.append((item, step))

    def on_undo(self, result):
        # Anki's own Undo can go back through edits and several previous grades.
        for item, step in reversed(self.history):
            if result.counter == step:
                item["undone"] = True
                break

    def accept(self):
        while self.server and self.server.hasPendingConnections():
            client = self.server.nextPendingConnection()
            if len(self.pending) >= 16:
                client.abort()
                client.deleteLater()
                continue
            self.pending.add(client)
            client.setReadBufferSize(live.MAX_REQUEST + 1)
            client.disconnected.connect(lambda c=client: self.pending.discard(c))
            client.disconnected.connect(client.deleteLater)
            client.readyRead.connect(lambda c=client: self.receive(c))
            self.timer.singleShot(5000, lambda c=client: c in self.pending and not c.property("used") and c.abort())
            self.receive(client)

    def receive(self, client):
        if client.property("used"):
            return
        if client.bytesAvailable() > live.MAX_REQUEST:
            client.abort()
            return
        if not client.canReadLine():
            return
        client.setProperty("used", True)

        def reply(result=None, error=None):
            if client not in self.pending:
                return
            data = json.dumps({"error": str(error)} if error else {"result": result}).encode()
            if len(data) >= live.MAX_REPLY:
                data = b'{"error":"Response too large. Request fewer cards."}'
            client.write(data + b"\n")
            client.disconnectFromServer()

        try:
            request = json.loads(bytes(client.readLine()))
            require(self.token and secrets.compare_digest(request["token"], self.token)
                    and request["collection"] == str(self.collection), "Denied.")
            self.dispatch(request["action"], request["scope"], request["args"], reply)
        except Exception as exc:
            reply(error=exc)

    def current(self, scope):
        mw = self.mw
        # Anki defers redraws after edits and undo while another window has
        # focus. Resolve them before reading the card or checking its visit.
        if mw.state == "review":
            mw.reviewer.refresh_if_needed()
        if mw.state != "review" or mw.reviewer.state not in ("question", "answer"):
            return None
        card = mw.reviewer.card
        require(card and self.visit and scoped(mw.col, card, scope), "No active card in scope.")
        return card

    def dispatch(self, action, scope, args, reply):
        from aqt import dialogs, gui_hooks
        from aqt.operations import CollectionOp, QueryOp
        mw, token = self.mw, self.token
        col = mw.col
        require(token and col and Path(col.path).resolve() == self.collection, "Profile changed.")
        require(not getattr(mw, "_background_op_count", 0) and not mw.progress.busy(),
                "Anki is busy. Wait for the operation to finish.")
        require(action in live.READS + live.CONTROLS + ("snapshot", "apply"), "Unsupported command.")

        def active(c):
            require(token == self.token and c is col, "Profile or live session changed.")
            return c

        def failed(exc):
            reply(error=exc)

        if action == "snapshot":
            QueryOp(parent=mw, op=lambda c: snapshot(active(c), **args),
                    success=reply).failure(failed).run_in_background()
            return
        if action == "apply":
            require(not any(dialogs._dialogs.get(d, (None, None))[1] for d in ("EditCurrent", "AddCards", "Browser")),
                    "Close Browser and note editors before applying a batch.")
            CollectionOp(mw, lambda c: apply_batch(active(c), scope, **args)).success(
                lambda _: reply({"applied": True})).failure(failed).run_in_background()
            return
        if action == "get_session_history":
            limit = args.get("limit", 50)
            require(type(limit) is int and 1 <= limit <= 500, "Limit must be 1–500.")
            allowed = self.allowed([i["card_id"] for i, _ in self.history], scope)
            items = [i for i, _ in self.history if inside(i["deck"], scope) and i["card_id"] in allowed]
            reply({"reviews": items[-limit:], "capacity": self.history.maxlen})
            return
        if action == "get_browser_selection":
            browser = dialogs._dialogs["Browser"][1]
            ids = list(browser.selected_cards()) if browser else []
            require(len(ids) <= 5000, "Select at most 5000 cards.")
            allowed = self.allowed(ids, scope)
            reply({"open": bool(browser), "card_ids": [i for i in ids if i in allowed]})
            return
        if action == "open_in_browser":
            ids = args["card_ids"]
            require(isinstance(ids, list) and 0 < len(ids) <= 500 and all(
                type(i) is int and i > 0 for i in ids) and self.allowed(ids, scope) == set(ids),
                "Expected 1–500 in-scope cards.")
            # Browser's normal search flow saves pending editor changes first.
            dialogs.open("Browser", mw, search=("cid:" + ",".join(map(str, ids)),))
            reply({"opened": len(ids)})
            return
        if action == "start_review":
            name = args["deck"]
            require(mw.state in ("deckBrowser", "overview") and name and inside(name, scope),
                    "Start from the deck list or overview and select an in-scope deck.")
            deck = col.decks.by_name(name)
            require(deck and not deck["dyn"] and deck["name"] == name, "Expected an existing normal deck.")
            col.decks.select(deck["id"])
            col.startTimebox()
            mw.moveToState("review")
            reply({"requested": name, "state": mw.state})
            return
        if action == "undo_review":
            require(self.history, "No reversible review.")
            item, step = self.history[-1]
            require(step is not None and not item["undone"], "No reversible review.")
            require(item["review_id"] == args["review_id"] and inside(item["deck"], scope)
                    and self.allowed([item["card_id"]], scope), "Review changed or outside scope.")

            def undo(c):
                status = active(c).undo_status()
                require(status.undo == c.tr.actions_answer_card() and status.last_step == step, "Another operation occurred. Undo refused.")
                return c.undo()

            def undone(result):
                gui_hooks.state_did_undo(result)
                reply({"undone": item["review_id"]})

            CollectionOp(mw, undo).success(undone).failure(failed).run_in_background()
            return
        card = self.current(scope)
        if action in ("get_reviewer_state", "get_current_card"):
            state = dict(connected=True, phase=mw.reviewer.state if card else "idle")
            if card:
                state.update(card_id=card.id, note_id=card.nid, deck=col.decks.name(card.did),
                             ordinal=card.ord + 1, flag=card.user_flag(), visit=self.visit)
                if action == "get_current_card":
                    from anki.utils import strip_html
                    state["question"] = strip_html(card.question())
                    if state["phase"] == "answer":
                        state["answer"] = strip_html(card.answer())
            reply(state)
            return
        require(card and self.visit == args["visit"], "Stale review. Read the current card again.")
        if action == "show_answer":
            require(mw.reviewer.state == "question", "Answer already visible.")
            mw.reviewer._showAnswer()
            reply({"phase": mw.reviewer.state, "visit": self.visit})
        elif action == "answer_card":
            grade = args["grade"]
            require(mw.reviewer.state == "answer" and type(grade) is int and 1 <= grade <= 4,
                    "Reveal the answer and choose grade 1–4.")
            mw.reviewer._answerCard(grade)
            require(mw.reviewer.state != "answer" or self.visit != args["visit"], "Anki declined the grade.")
            reply({"submitted": grade, "verify_with": "get_session_history"})
        elif action == "flag_card":
            flag = args["flag"]
            require(type(flag) is int and 0 <= flag <= 7, "Choose flag 0–7.")
            def flag_current(c):
                require(self.visit == args["visit"] and scoped(active(c), c.get_card(card.id), scope),
                        "Card changed before flagging.")
                return c.set_user_flag_for_cards(flag, [card.id])
            CollectionOp(mw, flag_current).success(lambda _: reply({"flag": flag})).failure(failed).run_in_background()

    def allowed(self, ids, scope):
        if not ids:
            return set()
        col = self.mw.col
        decks = {d.id for d in col.decks.all_names_and_ids() if inside(d.name, scope)}
        result = set()
        for offset in range(0, len(ids), 500):
            part = ids[offset:offset+500]
            sql = "select id,did,odid from cards where id in (" + ",".join("?" for _ in part) + ")"
            result.update(cid for cid, did, odid in col.db.all(sql, *part)
                          if did in decks and (not odid or odid in decks))
        return result
