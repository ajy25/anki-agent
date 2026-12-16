"""Locate a separate native Anki interpreter for the local clients."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

WORKER = Path(__file__).with_name("native_moves.py")


def native_runtime(python: str | None) -> str:
    explicit = python or os.environ.get("ANKIAGENT_ANKI_PYTHON")
    if explicit:
        options = [Path(explicit).expanduser().absolute()]
    else:
        options = [Path.home() / "Library/Application Support/AnkiProgramFiles/.venv/bin/python",
                   Path.home() / ".local/share/AnkiProgramFiles/.venv/bin/python"]
        if os.environ.get("LOCALAPPDATA"):
            options.append(Path(os.environ["LOCALAPPDATA"]) / "AnkiProgramFiles/.venv/Scripts/python.exe")
        if not getattr(sys, "frozen", False):
            options.append(Path(sys.executable))
    for exe in options:
        if not exe.is_file() or (getattr(sys, "frozen", False) and exe.samefile(sys.executable)):
            continue
        try:
            check = subprocess.run([str(exe), "-I", str(WORKER), "--check"],
                                   capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if check.returncode == 0:
            return str(exe)
    raise ValueError("Anki's Python runtime was not found. Launch Anki once to finish installation, "
                     "then quit it. For a custom installation set ANKIAGENT_ANKI_PYTHON to the "
                     "Python executable with a compatible anki package.")
