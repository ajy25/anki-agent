"""Verify the exact local MCP command before offering it to a client."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from ankiagent.mcp_server import add_source_options, edit_runtime, edits_requested, native_runtime, resolve_source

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
    args = parser.parse_args()
    if args.replace_codex and not args.codex:
        parser.error("--replace-codex requires --codex.")
    return args


def client_config(args):
    path, deck, cache = resolve_source(args)
    if not path.is_file():
        raise ValueError(f"Collection unavailable at {path}. Check --profile or --collection.")
    if not args.cache_dir and not os.getenv("ANKIAGENT_MCP_CACHE_DIR"):
        # Keep concurrent installations for different profiles and scopes independent.
        cache /= hashlib.sha256(f"{path}\0{deck}".encode()).hexdigest()[:16]
    print(f"Selected {path}", file=sys.stderr)
    flags = [str(ROOT / "run_mcp.py"), "--collection", str(path), "--deck", deck, "--cache-dir", str(cache)]
    runtime = getattr(args, "anki_python", None)
    if edits_requested(args, path):
        flags.extend(["--enable-edits", "--anki-python", edit_runtime(runtime)])
    else:
        flags.append("--read-only")
        if runtime:
            flags.extend(["--anki-python", native_runtime(runtime)])
    return {"command": sys.executable, "args": flags}


async def verify(config):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async with stdio_client(StdioServerParameters(**config)) as (read, write):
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
            if editing:
                required.update(change_tools)
            elif tools & change_tools:
                raise ValueError("Unexpected editing tools on a read-only connection.")
            if not required <= tools:
                raise ValueError("Required study tools are missing. Check the server version.")
            result = await client.call_tool("collection_status", {})
            if result.isError:
                raise ValueError(result.content[0].text)
            if result.structuredContent.get("collection_writes") is not editing:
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


def main():
    args = parse_args()
    config = client_config(args)
    print("Checking AnkiAgent and preparing your local index…", file=sys.stderr)
    count, status = asyncio.run(asyncio.wait_for(verify(config), timeout=300))
    if not status["notes"]:
        raise ValueError("No notes found. Sync Anki, check your profile and deck, and retry.")
    unit = "note" if status["notes"] == 1 else "notes"
    print(f"Verified {count} tools and {status['notes']:,} {unit} in "
          f"{status['deck_scope'] or 'the whole collection'}.", file=sys.stderr)
    if status["collection_writes"]:
        print("Card, deck and note editing enabled. Review each preview before approving. Quit Anki before applying.", file=sys.stderr)
    else:
        print("Collection writes disabled.", file=sys.stderr)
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
    if status["card_states_available"]:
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
    except (ImportError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"AnkiAgent setup: {error}")
