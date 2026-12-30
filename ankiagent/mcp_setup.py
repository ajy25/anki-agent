"""Verify the exact local MCP command before offering it to a client."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

from ankiagent.mcp_server import (
    add_source_options, configure, edit_runtime, edits_requested, native_runtime, resolve_source, scoped_cache,
)

ROOT = Path(__file__).resolve().parents[1]


def parse_args():
    parser = argparse.ArgumentParser(description="Install and check AnkiAgent MCP. Prints local client JSON by default.")
    add_source_options(parser)
    client = parser.add_mutually_exclusive_group()
    client.add_argument("--claude", action="store_true", help="Register with Claude Code at user scope.")
    client.add_argument("--antigravity", action="store_true", help="Merge into Antigravity's global MCP configuration.")
    client.add_argument("--antigravity-config", metavar="FILE", help="Merge into the selected Antigravity mcp_config.json.")
    client.add_argument("--codex", action="store_true", help="Register with the Codex CLI after verification.")
    parser.add_argument("--replace-codex", action="store_true",
                        help="Replace an existing local ankiagent registration after verification.")
    setup = parser.add_mutually_exclusive_group()
    setup.add_argument("--index", choices=("preview", "local", "openrouter", "skip"),
                       help="Optional semantic search. Preview offline, download MiniLM and index locally, "
                            "send note text to OpenRouter for paid indexing, or skip (default).")
    setup.add_argument("--save-openrouter-key", action="store_true",
                       help="Privately enter a key for MCP in your terminal, then exit without indexing.")
    parser.add_argument("--index-plan", help="Matching provider plan from --index preview.")
    args = parser.parse_args()
    if args.index == "openrouter" and not args.index_plan:
        parser.error("Run --index preview first, then pass --index-plan with the openrouter.plan value.")
    if args.index_plan and args.index not in ("local", "openrouter"):
        parser.error("--index-plan requires --index local or --index openrouter.")
    if args.index and (args.semantic_search or args.local_semantic_search):
        parser.error("--index selects its own search provider. Omit separate semantic search flags.")
    if args.replace_codex and not args.codex:
        parser.error("--replace-codex requires --codex.")
    if args.live and sys.platform not in ("darwin", "linux"):
        parser.error("Anki Agent Live requires macOS or Linux. Omit --live for standard MCP setup.")
    return args


def client_config(args, *, source=None):
    path, deck, cache = source or resolve_source(args)
    if not path.is_file():
        raise ValueError(f"Collection unavailable at {path}. Check --profile or --collection.")
    if not args.cache_dir and not os.getenv("ANKIAGENT_MCP_CACHE_DIR"):
        # Keep concurrent installations for different profiles and scopes independent.
        cache = scoped_cache(cache, path, deck)
    print(f"Selected {path}", file=sys.stderr)
    flags = [str(ROOT / "run_mcp.py"), "--collection", str(path), "--deck", deck, "--cache-dir", str(cache)]
    if getattr(args, "live", False):
        flags.append("--live")
    if getattr(args, "local_semantic_search", False):
        flags.append("--local-semantic-search")
    elif getattr(args, "semantic_search", False):
        flags.append("--semantic-search")
    runtime = getattr(args, "anki_python", None)
    if edits_requested(args, path):
        flags.extend(["--enable-edits", "--anki-python", edit_runtime(runtime)])
    else:
        flags.append("--read-only")
        if runtime:
            flags.extend(["--anki-python", native_runtime(runtime)])
    return {"command": sys.executable, "args": flags}


def verify_live_tools(tools, *, live, editing):
    """Reject a mismatched server before registering it with the client."""
    from .live import READS, CONTROLS

    expected = set(READS) if live else set()
    if live and editing:
        expected.update(CONTROLS)
    if tools.intersection(READS + CONTROLS) != expected:
        raise ValueError("Live tools differ from the requested access. Check the server version.")


async def verify(config):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # The SDK otherwise strips even explicit installer environment overrides.
    # Keep credentials out of the generated command and client JSON.
    names = ["ANKIAGENT_DATA_DIR"]
    if "--semantic-search" in config["args"]:
        names.append("OPENROUTER_API_KEY")
    env = {name: os.environ[name] for name in names if name in os.environ}
    async with stdio_client(StdioServerParameters(**config, env=env)) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            tools = {tool.name for tool in (await client.list_tools()).tools}
            required = {"collection_status", "collection_stats", "lookup_question_ids", "search_notes",
                        "get_notes", "get_card_states", "browse_tags", "get_note_image", "browse_decks",
                        "study_gaps", "question_block_stats", "find_leech_cards",
                        "review_history", "preview_deck_moves", "inspect_deck_moves",
                        "select_cards", "inspect_collection", "study_report", "match_objectives",
                        "audit_cards", "preview_changes", "inspect_changes", "get_note_images", "build_deck_package"}
            editing = "--enable-edits" in config["args"]
            change_tools = {"apply_deck_moves", "preview_undo_deck_moves", "deck_change_history",
                            "apply_changes", "preview_undo", "change_history"}
            live = "--live" in config["args"]
            verify_live_tools(tools, live=live, editing=editing)
            if editing:
                required.update(change_tools)
            elif tools & change_tools:
                raise ValueError("Unexpected editing tools on a read-only connection.")
            if {"--semantic-search", "--local-semantic-search"}.intersection(config["args"]):
                required.add("search_similar_notes")
            if not required <= tools:
                raise ValueError("Required study tools are missing. Check the server version.")
            result = await client.call_tool("collection_status", {})
            if result.isError:
                raise ValueError(result.content[0].text)
            if (result.structuredContent.get("collection_writes") is not editing
                    or result.structuredContent.get("live_enabled") is not live):
                raise ValueError("Server permissions differ from the requested access.")
            return len(tools), result.structuredContent


def register_codex(config, *, replace=False):
    codex = shutil.which("codex")
    if not codex:
        raise ValueError("Codex CLI not found. Install it or rerun without --codex for local client JSON.")
    servers = json.loads(subprocess.check_output([codex, "mcp", "list", "--json"], text=True))
    for server in servers:
        if server["name"].casefold() == "ankiagent":
            transport = server["transport"]
            if server["enabled"] and all(transport.get(k) == v for k, v in config.items()):
                print("This connection is already registered.", file=sys.stderr)
                return
            if replace and server["name"] == "ankiagent" and config["args"][0] in (transport.get("args") or []):
                break
            raise ValueError("AnkiAgent already exists in Codex with different settings or is disabled. "
                             "Kept it unchanged. Inspect it with codex mcp get " + server["name"] + ".")
    subprocess.run([codex, "mcp", "add", "ankiagent", "--", config["command"], *config["args"]], check=True)


def register_claude(config):
    exe = shutil.which("claude")
    if not exe:
        raise ValueError("Claude Code CLI missing. Run without --claude for manual JSON setup.")
    # Do not overwrite local, project or user registrations, even disabled ones.
    existing = subprocess.run([exe, "mcp", "get", "ankiagent"], capture_output=True, text=True, timeout=45)
    if existing.returncode == 0:
        raise ValueError("Existing Claude Code entry preserved. Inspect with claude mcp get ankiagent.")
    if "no mcp server named" not in (existing.stderr + existing.stdout).casefold():
        raise ValueError("Could not check Claude Code settings. Run claude mcp get ankiagent before retrying.")
    subprocess.run([exe, "mcp", "add-json", "ankiagent", json.dumps({"type": "stdio", **config}),
                    "--scope", "user"], check=True, timeout=45)
    print("Open Claude Code and check ankiagent with /mcp.", file=sys.stderr)


def _unique_keys(pairs):
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return document


def register_antigravity(config, filename=None):
    path = (Path(filename).expanduser() if filename else Path.home() / ".gemini/config/mcp_config.json")
    if path.name != "mcp_config.json" or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Select a regular Antigravity mcp_config.json file.")
    original = path.read_bytes() if path.exists() else None
    try:
        document = json.loads(original, object_pairs_hook=_unique_keys) if original is not None else {}
    except ValueError as error:
        raise ValueError("Invalid Antigravity JSON. Kept it unchanged. Use manual setup.") from error
    if not isinstance(document, dict) or not isinstance(document.setdefault("mcpServers", {}), dict):
        raise ValueError("Expected an mcpServers object. Kept the existing file unchanged.")
    servers = document["mcpServers"]
    for name, entry in servers.items():
        if name.casefold() == "ankiagent":
            if entry == config and name == "ankiagent":
                print("This connection is already registered.", file=sys.stderr)
                return
            raise ValueError("Existing Antigravity entry preserved. Inspect it in Manage MCP Servers.")
    servers["ankiagent"] = config
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if original is None:
            os.link(temp, path)
        elif path.is_symlink() or path.read_bytes() != original:
            raise ValueError("Antigravity settings changed during setup. Retry after checking them.")
        else:
            temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    print("Reload Antigravity and check ankiagent in MCP Servers.", file=sys.stderr)


WHY_INDEX = ("Optional semantic search can match concepts even when the words differ, such as "
             "‘heart attack’ and ‘myocardial infarction’. Keyword, tag and question ID searches work without it.")


def preview_index(service):
    from .mcp_semantic import VectorSearch, _key
    if not service.collection_path.is_file():
        raise ValueError("Collection unavailable. Check the selected profile or collection before indexing.")
    print(f"Selected {service.collection_path}", file=sys.stderr)
    return {"why": WHY_INDEX, "openrouter_key_configured": bool(_key()), "deck_scope": service.deck_scope,
            "local": VectorSearch(service, local=True).prepare(),
            "openrouter": VectorSearch(service).prepare(),
            "next": "Explain the counts, costs and data sharing. Ask the user to choose --index local, "
                    "--index openrouter or --index skip. Pass --index-plan with the selected plan for a build."}


def save_key():
    from getpass import getpass
    from .settings import EnvCredentials, data_dir
    if not sys.stdin.isatty():
        raise ValueError("Run --save-openrouter-key in your own terminal. Never send API keys in chat.")
    key = getpass("OpenRouter key for MCP (hidden, stored in a private plaintext file): ").strip()
    EnvCredentials(data_dir() / "mcp").set(key)
    print("Saved the MCP key. No index or client settings were changed.", file=sys.stderr)


def build_index(service, provider, plan):
    last = 0.

    def progress(done, total):
        nonlocal last
        now = time.monotonic()
        if now - last >= 5:
            print(f"Indexed {done:,} of {total:,} notes…", file=sys.stderr)
            last = now

    if provider == "local":
        print("Preparing MiniLM. Note text and query embeddings stay on this computer.", file=sys.stderr)
    else:
        print("Embedding pending note fronts and backs with OpenRouter. Charges may apply.", file=sys.stderr)
    result = service.vectors.prepare(build=True, progress=progress, plan=plan)
    print(f"Indexed {result['indexed']:,} notes. Skipped {result['skipped']:,} without text.", file=sys.stderr)


def prepare_live_addon():
    """Stage the shared add-on without installing it or changing Anki preferences."""
    from .addon_package import ADDON_NAME, addon_package

    package = addon_package()
    folder = ROOT / "build"
    folder.mkdir(exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="live-", dir=folder)) / ADDON_NAME
    with path.open("xb") as out:
        out.write(package)
    return path


def live_instructions(path):
    print(
        "\nFinish Anki Agent Live setup\n"
        "1. Open Anki. If Tools → Anki Agent Live is present, skip to step 2.\n"
        "   For a new install, use Tools → Add-ons → Get Add-ons and paste 1115347001.\n"
        "   https://ankiweb.net/shared/info/1115347001\n"
        "   If you already have the add-on, enable or update that copy.\n"
        "   For a file install instead, use Tools → Add-ons → Install from file and select\n"
        f"   {path}\n"
        "   Use one method only. Confirm and restart Anki after installation.\n"
        "2. Open the selected profile. Make sure Tools → Anki Agent Live is checked. "
        "Anki remembers this for the profile on this computer.\n"
        "3. Leave Anki open. Restart your MCP client. For ChatGPT Work, fully quit and reopen ChatGPT.\n"
        "4. In a new chat, ask “Check collection_status and get_reviewer_state without reading my cards. "
        "Are live_enabled and connected both true?” An idle reviewer is connected.",
        file=sys.stderr,
    )


def main():
    args = parse_args()
    if args.save_openrouter_key:
        save_key()
        return
    if args.index == "preview":
        args.semantic_preview = True
        service = configure(args)
        print(json.dumps(preview_index(service), indent=2, ensure_ascii=False))
        return
    if args.index == "local":
        args.local_semantic_search = True
    if args.index == "openrouter":
        args.semantic_search = True
    source = resolve_source(args)
    config = client_config(args, source=source)
    if args.index in ("local", "openrouter"):
        build_index(configure(args, source=source), args.index, args.index_plan)
    print("Checking AnkiAgent and preparing your local keyword index…", file=sys.stderr)
    count, status = asyncio.run(asyncio.wait_for(verify(config), timeout=300))
    if not status["notes"]:
        raise ValueError("No notes found. Sync Anki, check your profile and deck, and retry.")
    unit = "note" if status["notes"] == 1 else "notes"
    print(f"Verified {count} tools and {status['notes']:,} {unit} in "
          f"{status['deck_scope'] or 'the whole collection'}.", file=sys.stderr)
    vectors = status.get("vector_search", {})
    if args.index in ("local", "openrouter") and (
            not vectors.get("available") or vectors.get("provider") != args.index or not vectors.get("text_queries")):
        raise ValueError("The selected index or key is unavailable to the server. Check --index preview and retry.")
    if vectors:
        print(f"Vector search enabled. {vectors.get('indexed', 0)} matching notes. "
              f"Query provider is {vectors.get('provider')}. Verification did not send a query.", file=sys.stderr)
    elif args.index is None:
        print(WHY_INDEX, "Use --index preview during setup to compare local and OpenRouter options.",
              file=sys.stderr)
    if status["collection_writes"]:
        print("Card, deck and note editing enabled. Review each preview before approving. " +
              ("Pause reviews with Live enabled, or quit Anki." if args.live else "Quit Anki before applying."), file=sys.stderr)
    else:
        print("Collection writes disabled.", file=sys.stderr)
    addon = prepare_live_addon() if args.live else None
    if args.claude:
        register_claude(config)
    elif args.antigravity or args.antigravity_config:
        register_antigravity(config, args.antigravity_config)
    elif args.codex:
        register_codex(config, replace=args.replace_codex)
        print("Open a new Codex session.", file=sys.stderr)
    else:
        print("Merge this entry into your client's local MCP configuration and reconnect.", file=sys.stderr)
        print(json.dumps({"mcpServers": {"ankiagent": config}}, indent=2))
    if addon:
        live_instructions(addon)
    elif status["card_states_available"]:
        print('Try asking “How many mature Anki cards do I have, excluding suspended cards?”', file=sys.stderr)
    else:
        print('Search is ready. For card statistics, select a native collection.anki2.', file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except TimeoutError:
        sys.exit("Setup timed out. Check that Anki has finished syncing and try again.")
    except ExceptionGroup as errors:
        first = errors
        while isinstance(first, ExceptionGroup):
            first = first.exceptions[0]
        sys.exit(f"Could not verify AnkiAgent. {first}")
    except (ImportError, ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
        sys.exit(f"AnkiAgent setup: {error}")
