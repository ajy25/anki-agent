# Use AnkiAgent from an MCP assistant

AnkiAgent's MCP server lets the assistant in your conversation search your own
collection, inspect notes, and find cards linked to UWorld questions. The
assistant interprets your question and decides which notes are useful. The
server makes no generative-model calls and needs no Groq or OpenRouter key.

Search results are **notes**. A cloze note may generate several individual cards;
card state comes from the same indexed snapshot as the notes. Anki can be closed;
no add-on is required. Every tool reads local files. No tool opens Anki, edits the
collection, or changes scheduling.

## Install the optional runtime

You need Git, Python 3.12 or newer, a local Anki collection, and an assistant
that supports local MCP servers. Install the source runtime separately from the
desktop app. Anki and the AnkiAgent desktop window can both remain closed.

For a new installation:

```sh
git clone https://github.com/ajy25/anki-agent.git
cd anki-agent
python3.12 -m venv .venv-mcp
.venv-mcp/bin/python -m pip install -r requirements-mcp.txt
```

If you already cloned the repository, start from its root and skip `git clone`
and `cd`. If your Python executable has a different name, substitute it after
checking that its version is at least 3.12 with `--version`.

Verify the installation and create the index. On macOS, replace `User 1` with
your Anki profile name:

```sh
.venv-mcp/bin/python run_mcp.py --status \
  --collection "$HOME/Library/Application Support/Anki2/User 1/collection.anki2"
```

On other platforms, use the absolute path to your profile's `collection.anki2`.
Use the collection file that Anki maintains on disk; import `.apkg` files into
Anki before using them here. To restrict indexing to a deck and its subdecks,
append `--deck "My Deck"`. With saved desktop settings, you can omit
`--collection` to reuse the selected collection and deck. The status response
should show `schema_current: true` and the expected note count and deck scope.

This runtime is independent of the desktop GUI and its model-provider packages.
The adapter pins the supported MCP Python SDK 1.x API; upgrading to SDK 2.x
requires an adapter migration.

The server reads your collection/deck selection from AnkiAgent Setup. Explicit
`--collection` and `--deck` arguments override saved settings. `DECK_PATH` and
`DECK_NAME` environment variables also take precedence over saved settings. A
repository `.env` supplies a fallback. An empty `--deck ""` indexes the whole
collection. Supported TSV exports also work, but cannot supply numeric note IDs
or scheduling data.

The initial launch builds a separate MCP search cache. On later launches,
changes to the source, WAL, schema, collection, or deck trigger a rebuild. The
collection is read through SQLite's backup API; rebuilding writes only a search
cache and publishes it after the build succeeds.

After syncing or editing Anki while the server is running, check
`collection_status` and restart with `--rebuild`. Tools report cached data until
restart. An existing compatible cache can be searched when its source is
unavailable; status reports that limitation. Card state remains available from
that cache, with its snapshot timestamp. It does not update during a study session
until you rebuild. Card-state results include only cards in the indexed deck scope.

## Connect a local MCP client

Use your client's local MCP server configuration. Replace all three absolute
paths with your Python executable, this checkout's launcher, and your collection:

```json
{
  "mcpServers": {
    "AnkiAgent": {
      "command": "/absolute/path/AnkiAgent/.venv-mcp/bin/python",
      "args": [
        "/absolute/path/AnkiAgent/run_mcp.py",
        "--collection", "/absolute/path/to/Anki2/User 1/collection.anki2",
        "--deck", ""
      ]
    }
  }
}
```

The absolute script path works regardless of the client's working directory.
The empty deck argument selects the whole collection; replace it to index a
specific deck subtree. Use the same scope you verified with `--status`.
Save the configuration and reconnect or restart the client so it discovers the
eight tools. Test with “Show my Anki collection status” and “How many mature
cards do I have, excluding suspended cards?”
STDIO is the default; the client starts and stops the process. Only MCP messages
go to stdout. Startup diagnostics go to stderr.

Clients that require local HTTP can use:

```sh
.venv-mcp/bin/python run_mcp.py --transport streamable-http --port 8766
```

The endpoint is `http://127.0.0.1:8766/mcp`. It binds only to loopback and has
the SDK's local Host/Origin checks. This is a local endpoint without remote
authentication; do not publish or tunnel it without adding authentication.
Connecting through ChatGPT Desktop depends on the local MCP/plugin setup
available in your account. Starting the server does not register it in ChatGPT
automatically. Web/mobile access is a separate deployment task.

## Update and troubleshoot

From the checkout root, update the source and dependencies, then restart the MCP
client process. `git pull --ff-only` stops if your checkout has diverged:

```sh
git pull --ff-only
.venv-mcp/bin/python -m pip install -r requirements-mcp.txt
```

To refresh the snapshot after studying or syncing, stop the MCP process and run
the same `--status --collection ... --deck ...` command with `--rebuild`, then
reconnect. Preserve your chosen collection/deck arguments when rebuilding.

| Symptom | Check |
| --- | --- |
| `python3.12` is not found | Install Python 3.12 or newer, or use the name/path of an existing compatible interpreter. |
| `No module named mcp` or `dotenv` | Install `requirements-mcp.txt` using the same Python executable configured in your MCP client. |
| No collection is configured | Supply `--collection` in the client configuration, or choose one in AnkiAgent Setup. |
| Collection file is missing | Check the profile name and use an absolute path to `collection.anki2`. Quote paths containing spaces in your terminal. |
| Deck is missing or counts differ | Match Anki's exact deck name, including `::` for subdecks; check the indexed scope. |
| Source has changed | Rebuild and reconnect to update notes, card state, and statistics together. |
| Card statistics are unavailable | Use a collection file rather than a TSV export, which lacks scheduling data. |
| Tools do not appear | Check the client's server log, absolute launcher/interpreter paths, and local MCP support. Saving a JSON file alone does not register it automatically. |

## Available tools

| Tool | Behavior |
| --- | --- |
| `collection_status` | Note count, deck scope, source availability/freshness, and limitations. |
| `collection_stats` | Individual-card counts for mature, young, new, learning and relearning cards, plus availability and stored repetition/lapse counters. Filter by deck subtree and/or whole-level tag prefixes. Includes suspended and buried cards by default; use `include_suspended=false` or `include_buried=false` to exclude them. |
| `lookup_question_ids` | Up to 100 numeric-string UWorld IDs, with explicit `exam` (`step1`, `step2`, `step3`) and `bank` (`step`, `comlex`). Per-question matches, exact tag provenance, unresolved IDs, counts, and pagination. UWSA tags are excluded. |
| `search_notes` | Up to 8 independent short queries. Searches front, back, supplementary fields, and tags; supports deck-subtree and exact-tag filters. |
| `browse_tags` | Find actual full tag paths by `contains`, or immediate child branches by `prefix` (empty string for roots). Optional deck filter. |
| `get_notes` | Full text and named fields for up to 20 note GUIDs, full tags, and image filenames. `include_html=true` retains original cloze numbers. |
| `get_note_image` | One note-referenced local PNG/JPEG/GIF/WebP, at most 5 MiB. No remote fetching, OCR, arbitrary file access, or SVG rendering. |
| `get_card_states` | Snapshot card IDs, ordinals, queues, and new/suspended/review state for up to 100 note GUIDs. Reports snapshot time and deck scope; unavailable for TSV sources. |

The MCP server has no AnkiConnect integration or dependency. Results include
`nid:` queries you can paste into Anki's browser yourself.

Mature means a review-phase card with a scheduled interval of **at least 21
days** ([Anki's definition](https://docs.ankiweb.net/stats.html)). Young review
cards have shorter intervals. Learning and relearning are separate phases;
availability (suspended/buried) overlaps those phases. These are card counts,
so a note with three clozes can contribute three cards. Deck filters use each
individual card's deck. Multiple `tag_prefixes` are ORed and deduplicated.
The result reports the scope, snapshot time, definitions, and unknown intervals.
Interval maturity is separate from FSRS stability or estimated recall.

For example, ask: “How many mature renal cards do I have, excluding suspended
cards?” The assistant can discover your renal tag and call `collection_stats`
with that prefix and `include_suspended=false`.

Stored repetition/lapse counters describe existing selected cards. They cannot
answer “how many reviews did I do today?” Daily reviews, streaks, retention,
study time, and historical maturity changes require review-log indexing, which
is not included in this version.

Search uses AND between keywords and quoted phrases. It never silently
broadens an empty query to OR. Use separate queries for synonyms or alternative
concepts. Field prefixes include `front:`, `back:`, and `extras:`. `tag:` is a
substring filter; `exact_tags` accepts complete paths discovered by browsing.
This is AnkiAgent's search syntax, not the full native Anki query language.

Both search and QID lookup return `total` and `next_offset`; pass that offset to
continue the same request. Limits apply independently to each query/question.
Results retain local note IDs, GUIDs, and `nid:` queries. BM25 scores are ranking
signals, not confidence or medical relevance probabilities.

## Example conversation

> Find relevant notes for these UWorld Step 1 IDs: 123, 456, 789. Show the exact
> tagged matches and tell me which IDs are unresolved.

> Here's the question, answer explanation, and why I missed it. Find a focused
> set of notes teaching that distinction. Explain why each belongs and show
> additional useful notes beyond the QID tags.

The assistant should inspect full notes before making a final recommendation,
preserve question-to-note links, and deduplicate the final study set. A question
ID alone cannot reveal question text. No matching tag means **unresolved**, not
that the collection lacks the concept. Tags may be incomplete or outdated.

Semantic embeddings are not enabled in this first version. The assistant can
iterate through keywords, synonyms, and tag discovery. Images are inspected on
demand; their contents do not appear in text search. The selected assistant
receives the note text/images returned by its tool calls.

## Verify changes

```sh
.venv-mcp/bin/python -m unittest discover -s tests -p test_mcp.py -v
```

These checks cover exact QID matching, bank/exam separation, supplementary text,
pagination, offline snapshot card states, image containment, failed-build recovery,
coherent WAL snapshots, real SDK tool discovery/calls, and a real STDIO subprocess.
