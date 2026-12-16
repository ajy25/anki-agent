"""Bootstrap the optional server with a stock Python 3 interpreter."""
from pathlib import Path
import os
import shutil
import subprocess
import sys

if __name__ == "__main__" and not all((Path(__file__).resolve().parent / name).is_file() for name in (
    "run_mcp.py", "requirements-mcp.txt", "ankiagent/mcp_setup.py", "ankiagent/mcp_server.py",
    "ankiagent/anki_runtime.py", "ankiagent/native_moves.py", "ankiagent/native_workspace.py",
    "ankiagent/mcp_workspace.py", "ankiagent/collection_source.py", "ankiagent/retrieval.py",
)):
    sys.exit("Incomplete checkout. Clone https://github.com/ajy25/anki-agent.git or extract its full source ZIP. "
             "Run install_mcp.py from the repository. Do not download individual Python files.")

from ankiagent.mcp_setup import parse_args

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv-mcp"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*command):
    subprocess.run(command, check=True, stdout=sys.stderr)


def install():
    uv = shutil.which("uv")
    if not PYTHON.is_file():
        if ENV.exists():
            raise ValueError(f"Existing incomplete environment at {ENV}. Rename it and retry.")
        if uv:
            run(uv, "venv", "--quiet", "--python", "3.12", ENV)
        else:
            python = sys.executable if sys.version_info >= (3, 12) else next(
                (p for v in ("3.12", "3.13", "3.14") if (p := shutil.which("python" + v))), None)
            if not python:
                raise ValueError("Install Python 3.12+ from python.org or uv from docs.astral.sh/uv, then retry.")
            run(python, "-m", "venv", ENV)
    if not (ENV / "pyvenv.cfg").is_file() or subprocess.call([
        PYTHON, "-c", "import sys; sys.exit(sys.prefix == sys.base_prefix or sys.version_info < (3, 12))"
    ]):
        raise ValueError(f"Rename {ENV} and rerun setup to create an isolated Python 3.12+ environment.")
    requirements = ROOT / "requirements-mcp.txt"
    if uv:
        run(uv, "pip", "install", "--quiet", "--python", PYTHON, "-r", requirements)
    else:
        if not (PYTHON.parent / ("pip.exe" if os.name == "nt" else "pip")).exists():
            run(PYTHON, "-m", "ensurepip", "--upgrade")
        run(PYTHON, "-m", "pip", "install", "--quiet", "-r", requirements)


if __name__ == "__main__":
    args = parse_args()  # Handle --help and invalid arguments before installing anything.
    try:
        print("Preparing the AnkiAgent MCP environment…", file=sys.stderr)
        install()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"AnkiAgent setup failed. {error}")
    # Keep relative collection/cache arguments relative to the invoking directory.
    for option in ("collection", "cache_dir", "anki_python", "antigravity_config"):
        if getattr(args, option):
            path = Path(os.path.expandvars(getattr(args, option))).expanduser()
            # Preserve the venv interpreter link so Python finds pyvenv.cfg.
            setattr(args, option, str(path.absolute() if option in ("anki_python", "antigravity_config") else path.resolve()))
    command = [PYTHON, "-m", "ankiagent.mcp_setup"]
    for key, value in vars(args).items():
        flag = "--" + key.replace("_", "-")
        if value is True:
            command.append(flag)
        elif isinstance(value, str):
            command.extend([flag, value])
    sys.exit(subprocess.call(command, cwd=ROOT))
