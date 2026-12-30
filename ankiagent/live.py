"""Local client and framing shared by Desktop, STDIO and the optional add-on."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

MAX_REQUEST = 64 * 1024
MAX_REPLY = 2 * 1024 * 1024
READS = ("get_reviewer_state", "get_current_card", "get_session_history", "get_browser_selection")
CONTROLS = ("open_in_browser", "start_review", "show_answer", "answer_card", "undo_review", "flag_card")


def directory():
    return Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "ankiagent" / "live"


def endpoints(collection):
    key = hashlib.sha256(os.fsencode(Path(collection).resolve())).hexdigest()[:16]
    return directory() / (key + ".sock"), directory() / (key + ".key")


def private_dir(path):
    st = path.stat()
    if path.is_symlink() or not path.is_dir() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Expected a private Anki Agent directory.")


def credential(collection):
    if sys.platform not in ("darwin", "linux"):
        return None
    endpoint, key = endpoints(collection)
    if not key.is_file() or not endpoint.is_socket():
        return None
    private_dir(key.parent)
    if key.is_symlink() or key.stat().st_mode & 0o077 or key.stat().st_uid != os.getuid():
        raise ValueError("Invalid Anki Agent session permissions.")
    token = key.read_text()
    if len(token) != 64:
        raise ValueError("Invalid live session. Turn Anki Agent Live off and on again.")
    return token


class Rejected(ValueError):
    """The server explicitly returned an error."""


def call(collection, scope, action, *, optional=False, **args):
    """Only a failed connect can fall back. Never replay a dispatched command."""
    token = credential(collection)
    if token:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3)
            try:
                sock.connect(str(endpoints(collection)[0]))
            except (FileNotFoundError, ConnectionRefusedError):
                pass  # A stale socket after a crash is equivalent to Anki being closed.
            else:
                payload = dict(token=token, collection=str(Path(collection).resolve()),
                               scope=scope or "", action=action, args=args)
                wire = json.dumps(payload).encode() + b"\n"
                if len(wire) > MAX_REQUEST:
                    raise ValueError("Live request is too large. Split the selection.")
                sock.settimeout(300 if action in ("snapshot", "apply") else 20)
                try:
                    sock.sendall(wire)
                    with sock.makefile("rb") as stream:
                        line = stream.readline(MAX_REPLY+1)
                    if len(line) > MAX_REPLY or not line.endswith(b"\n"):
                        raise ValueError("Missing response")
                    reply = json.loads(line)
                    if not isinstance(reply, dict) or not ("error" in reply or isinstance(reply.get("result"), dict)):
                        raise ValueError("Invalid response")
                except (ValueError, OSError) as exc:
                    raise ValueError("UNCERTAIN: Live connection interrupted. Check Anki and history before retrying.") from exc
                if "error" in reply:
                    raise Rejected(reply["error"])
                return reply["result"]
    if optional:
        return None
    raise ValueError("Live access unavailable. Open the selected profile and enable Tools → Anki Agent Live in Anki.")


@contextmanager
def readable(path, enabled=True):
    """Anki can hold an exclusive lock. Ask it for a consistent, private SQLite snapshot."""
    if enabled and credential(path):
        with tempfile.TemporaryDirectory(dir=directory(), prefix="snapshot-") as folder:
            copy = Path(folder) / "collection.anki2"
            result = call(path, "", "snapshot", optional=True, name=copy.parent.name)
            if result is not None:
                if not copy.is_file() or copy.is_symlink():
                    raise ValueError("Anki could not provide the requested snapshot.")
                yield copy
                return
    yield path


def apply_record(path, record):
    """Send a reference to the one-use journal. Large batches stay off the GUI thread."""
    try:
        result = call(record["collection"], record["scope"], "apply", optional=True,
                      path=str(path.resolve()), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    except ValueError as exc:
        if isinstance(exc, Rejected) and json.loads(path.read_bytes()) == record and record["status"] == "pending":
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(dict(record, status="rejected", error=str(exc))), encoding="utf-8")
            temp.replace(path)
        # Keep the change identifier available if the client loses the reply.
        raise ValueError(f"{exc} Check change {path.parent.name} before retrying.") from exc
    return result is not None
