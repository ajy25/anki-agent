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

from ankiagent.mcp_server import add_source_options, native_runtime, resolve_source

ROOT = Path(__file__).resolve().parents[1]


def parse_args():
    parser = argparse.ArgumentParser(description="Install and check AnkiAgent MCP. Prints local client JSON by default.")
    add_source_options(parser)
    parser.add_argument("--codex", action="store_true", help="Register with the Codex CLI after verification.")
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
    if getattr(args, "enable_edits", False):
        flags.extend(["--enable-edits", "--anki-python", native_runtime(args.anki_python)])
    elif getattr(args, "anki_python", None):
        flags.extend(["--anki-python", native_runtime(args.anki_python)])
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
            if "--enable-edits" in config["args"]:
                required.update({"apply_deck_moves", "preview_undo_deck_moves", "deck_change_history",
                                 "apply_changes", "preview_undo", "change_history"})
            if not required <= tools:
                raise ValueError("Required study tools are missing. Check the server version.")
            result = await client.call_tool("collection_status", {})
            if result.isError:
                raise ValueError(result.content[0].text)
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
    if args.enable_edits:
        print("Card, deck and note editing enabled. Review each preview before approving. Quit Anki before applying.", file=sys.stderr)
    if args.codex:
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
    except (ImportError, ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"AnkiAgent setup: {error}")
