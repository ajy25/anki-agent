"""Bootstrap the optional server with a stock Python 3 interpreter."""
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys

if __name__ == "__main__" and not all((Path(__file__).resolve().parent / name).is_file() for name in (
    "ankiagent/mcp_local.py", "ankiagent/mcp_semantic.py", "ankiagent/semantic.py", "requirements-mcp-local.txt",
    "run_mcp.py", "requirements-mcp.txt", "ankiagent/mcp_setup.py", "ankiagent/mcp_server.py",
    "ankiagent/live.py", "ankiagent/mcp_live.py", "ankiagent/native_material.py",
    "ankiagent/addon_package.py", "ankiagent/ambient_addon.py", "ankiagent/live_addon.py",
    "ankiagent/mcp_collection.py", "ankiagent/mcp_organize.py", "ankiagent/mcp_refresh.py",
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


def install(*, local=False):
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
    requirements = ["-r", ROOT / "requirements-mcp.txt"]
    if local:
        print("Installing optional CPU embedding dependencies for MiniLM…", file=sys.stderr)
        requirements.extend(["-r", ROOT / "requirements-mcp-local.txt"])
    if uv:
        run(uv, "pip", "install", "--quiet", "--python", PYTHON, *requirements)
    else:
        if not (PYTHON.parent / ("pip.exe" if os.name == "nt" else "pip")).exists():
            run(PYTHON, "-m", "ensurepip", "--upgrade")
        run(PYTHON, "-m", "pip", "install", "--quiet", *requirements)


def choose_index(plan):
    """The interactive installer asks once. Scripts use --index or the lightweight default."""
    local, cloud = plan["local"], plan["openrouter"]
    print(f"\n{plan['why']}\nScope: {local['deck']} ({local['total']:,} notes with text).", file=sys.stderr)
    if not local["total"]:
        return "skip"
    print(f"  1. Local MiniLM — {local['action']}, {local['remaining']:,} pending. "
          "Downloads model (~90 MB) and larger runtime if needed. No embedding fees.\n"
          f"  2. OpenRouter — {cloud['action']}, {cloud['remaining']:,} pending "
          f"(estimated US${cloud['estimate']:.6f}). Sends plain fronts, backs including cloze answers, "
          "and future text queries to OpenRouter and its provider. Queries can also cost credits.\n"
          "  3. Skip semantic search.", file=sys.stderr)
    choices = {"1": "local", "2": "openrouter", "3": "skip",
               "local": "local", "openrouter": "openrouter", "skip": "skip", "": "skip"}
    while True:
        print("Choose 1, 2 or 3 [3] ", end="", file=sys.stderr, flush=True)
        answer = sys.stdin.readline().strip().casefold()
        if answer in choices:
            return choices[answer]


def interactive_setup(command):
    preview = subprocess.check_output([*command, "--index", "preview"], cwd=ROOT, text=True)
    plan = json.loads(preview)
    option = choose_index(plan)
    if option == "local":
        install(local=True)
    elif option == "openrouter" and not plan["openrouter_key_configured"]:
        print("Save a key for MCP in a private plaintext file? [y/N] ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().casefold() in ("y", "yes"):
            subprocess.run([PYTHON, "-m", "ankiagent.mcp_setup", "--save-openrouter-key"], cwd=ROOT, check=True)
        else:
            print("Skipping semantic search. You can set OPENROUTER_API_KEY and rerun setup later.", file=sys.stderr)
            option = "skip"
    command.extend(["--index", option])
    if option != "skip":
        command.extend(["--index-plan", plan[option]["plan"]])


if __name__ == "__main__":
    args = parse_args()  # Handle --help and invalid arguments before installing anything.
    try:
        print("Preparing the AnkiAgent MCP environment…", file=sys.stderr)
        install(local=args.index == "local")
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
    if (sys.stdin.isatty() and sys.stderr.isatty() and not args.index and not args.save_openrouter_key
            and not args.semantic_search and not args.local_semantic_search):
        try:
            interactive_setup(command)
        except (ValueError, OSError, subprocess.CalledProcessError):
            sys.exit("Could not prepare semantic search. Retry setup or use --index skip for standard search.")
    sys.exit(subprocess.call(command, cwd=ROOT))
