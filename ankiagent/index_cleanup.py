"""Keep a failed search rebuild separate from the last working index."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time


_SIDECARS = ("-wal", "-shm", "-journal")
_TEMP = re.compile(r"(anki-index-[a-z0-9_]{8}\.db)(?:-wal|-shm|-journal)?")
_GRACE_SECONDS = 30 * 60


@contextmanager
def staged_index(destination: Path):
    """Publish only after SQLite has checkpointed and closed successfully."""
    fd, name = tempfile.mkstemp(prefix="anki-index-", suffix=".db", dir=destination.parent)
    os.close(fd)
    try:
        yield Path(name)
        os.replace(name, destination)
    finally:
        for suffix in ("", *_SIDECARS):
            Path(name + suffix).unlink(missing_ok=True)


def _snapshot(database: Path):
    state = {}
    for suffix in ("", *_SIDECARS):
        path = database.with_name(database.name + suffix)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            return {}
        state[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return state


def clean_stale_indexes(cache: Path, *, dry_run=False) -> list[Path]:
    """Desktop only. Skip a whole SQLite group if any file is recent, open or uncertain."""
    cleared = []
    try:
        if cache.is_symlink() or not cache.is_dir():
            return cleared
        names = {match[1] for p in cache.iterdir() if (match := _TEMP.fullmatch(p.name))}
    except OSError:
        return cleared

    cutoff = time.time_ns() - _GRACE_SECONDS * 1_000_000_000
    for name in sorted(names):
        database = cache / name
        try:
            state = _snapshot(database)
            if not state or any(mtime >= cutoff for _, _, _, mtime, _ in state.values()):
                continue
            # A slow or paused build can be older than the grace period.
            check = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", "--", *map(str, state)],
                                   capture_output=True, timeout=5)
            if check.returncode != 1 or check.stdout or check.stderr or state != _snapshot(database):
                continue
            for path in state:
                if not dry_run:
                    path.unlink()
                cleared.append(path)
        except (OSError, subprocess.TimeoutExpired):
            # Startup can retry next time. Never block the deck on cache maintenance.
            continue
    return cleared
