# Use AnkiAgent from your assistant

Ask about your own notes, find cards for a block of numeric IDs, or check
how many cards are mature. The default connection is read-only. You can
[preview tag-based deck moves](#organize-cards-by-tag) and opt into editing. It works with Anki closed, without AnkiConnect, a model API key, or the
Anki Agent desktop app. Your assistant receives the text and images it requests.

**Upgrading to 1.6.0** — Keep your current server entry and reconnect after updating the checkout. Existing edit-enabled registrations now also expose card, note and preset changes. See the [1.6 workflow guide](MCP_WORKFLOWS.md) for selection, approvals, authoring, FSRS reports and safe recovery.

**Numeric ID lookups since 1.5.0** — ID tools now use an exact `tag_prefix` from your collection in place of `exam` and `bank`. For example, a tag `Practice::SetA::123` matches `{"question_ids":["123"], "tag_prefix":"Practice::SetA"}`. Use `browse_tags(id_branches=true)` to find the available paths without listing individual IDs. The server ships without question content, decks or mapping tables. Only share content with a client or model when you have permission to do so.

## Quick start

Sync your profile in Anki on this computer at least once. You need a local MCP
client and Python 3.12 or newer. If you already have [uv](https://docs.astral.sh/uv/),
the installer can use it to get Python 3.12 when you start from Python 3.9+.
The first install needs internet access for dependencies.

**1. Get the code.** Skip this step if your terminal is already in the project
folder. Keep this folder in place after installation.

```sh
git clone https://github.com/ajy25/anki-agent.git
cd anki-agent
```

You can also [download the source ZIP](https://github.com/ajy25/anki-agent/archive/refs/heads/main.zip),
extract it, and open a terminal in the extracted folder.

**2. Choose one install command.** On Windows, substitute `py -3` for `python3`.

| Your client | Run | What happens |
| --- | --- | --- |
| [Codex CLI](https://developers.openai.com/codex/mcp/) | `python3 install_mcp.py --codex` | Registers the verified server as `ankiagent` using the local CLI. Existing entries with different settings are preserved. |
| Another local MCP client | `python3 install_mcp.py` | Prints JSON containing the absolute paths for this computer. Merge the `ankiagent` entry into the client's `mcpServers` object. If the client uses a form, select STDIO and copy `command` and each argument separately. |

Setup creates an isolated `.venv-mcp` in the project folder, installs the MCP
dependencies, and launches the actual server to verify tool discovery and index
your collection. The first index can take a while. **Look for “Verified 24 tools” (30 with editing)
and check the note count and deck scope.** Keep the generated JSON private
because it contains local paths. The client starts the server on demand, so you
can close Terminal.

**3. Reconnect the client or start a new Codex session.** Try these requests.

> Show my Anki collection status. Which deck is indexed, and is the snapshot current?

> How many mature cards do I have, excluding suspended cards?

> Find notes for these IDs under my Practice::SetA tag. Give me one search to paste into Anki's
> Browse window and flag any IDs without matches.

Local registration requires a client that can launch a process on this computer.
ChatGPT on the web does not load your local Codex settings.

### Setup instructions for an assistant

- Reuse an existing installation if possible. Check the client for an existing server before registering another one. Preserve other servers, profile settings and local paths. Ask about ambiguous profiles or decks.
- Follow the quick start above. For Claude Code, pass only the generated `mcpServers.ankiagent` object as JSON to `claude mcp add-json ankiagent` in the intended workspace. Keep collection access read-only for a new installation.
- Verify tool discovery, deck scope and note count. After reconnecting, call `collection_status` from the client. Report whether the connection works and any remaining manual steps without printing notes or private paths.

## Choose a profile or deck

Setup uses your existing Anki Agent selection when available. Otherwise it
looks for a single [local Anki profile](https://docs.ankiweb.net/files.html).
With several profiles and no saved selection, setup lists the names and asks
you to select one. Use the exact name displayed in Anki. For example, to index
the entire “User 1” profile in Codex, run

```sh
python3 install_mcp.py --codex --profile "User 1" --deck ""
```

To restrict access to one deck and its subdecks, replace `--deck ""` with
`--deck "My Deck"`. To generate JSON for another client, omit `--codex`.

For a custom Anki data folder, use the file path instead of the profile name.
A macOS example follows.

```sh
python3 install_mcp.py --collection "$HOME/Library/Application Support/Anki2/User 1/collection.anki2"
```

The installer saves the resolved profile, deck and cache paths in the client
command. Changing the desktop app's settings later won't switch the MCP's
profile. When choosing a source, explicit flags take priority over `DECK_PATH`
and `DECK_NAME`, saved settings, and a project `.env`. Deck settings saved for
a different collection are ignored. Import any `.apkg` into Anki first.
Supported 19-field TSV exports allow text search but lack native note IDs,
deck membership and card statistics.

## Organize cards by tag

Start in the default read-only mode. For example, ask

> Preview splitting my Study deck into Renal and Neuro using the corresponding
> First Aid tags. Protect Study::Keep, skip suspended cards and show me any
> overlaps. Give me a browser search for the first 25 proposed moves.

The assistant can use `browse_tags` and `browse_decks` to find the actual names
in your profile. Here is an example request to `preview_deck_moves`. Replace
the names with paths from your own collection.

```json
{
  "source_deck": "Study",
  "rules": [
    {"tag_prefix": "Topics::Renal", "destination": "Study::Systems::Renal"},
    {"tag_prefix": "Topics::Neuro", "destination": "Study::Systems::Neuro"}
  ],
  "exclude_decks": ["Study::Keep"],
  "exclude_tag_prefixes": ["Protected"],
  "create_missing_decks": true
}
```

- The source includes its subdecks. An empty source selects the entire indexed
  scope. All destinations must stay in that scope.
- A prefix matches the tag itself and its descendants, ignoring case.
  `Topics::Renal` matches `Topics::Renal::Drugs` but skips `Topics::RenalOther`.
  Add `"require_prefixes": ["HighYield"]` to a rule for an additional required tag.
- Tags select notes. The organizer checks each card separately, leaving siblings
  outside the source alone. Filtered cards are always skipped. Suspended cards
  are skipped unless you request `include_suspended=true`.
- A card matching two different destinations stays put. Multiple matches to
  the same destination count once. Only destinations with actual moves can
  create new decks. Check the destination deck presets for future reviews.

### Enable actual moves

Editing is optional and local STDIO only. The installer looks for the Anki
launcher’s Python on macOS. Elsewhere, supply `--anki-python` with the path to
a Python executable containing the native `anki` package compatible with your
desktop version. No AnkiConnect or additional Anki add-on is used.

For a new Codex setup, run the following command from the project folder.

```sh
python3 install_mcp.py --codex --enable-edits --profile "User 1" --deck ""
```

If you already registered this checkout in Codex, add `--replace-codex` to
replace that entry after verification. Preserve the desired profile, deck and
any custom `--cache-dir`. Replacement resets custom client settings for that
entry. To return to read-only mode, repeat with `--replace-codex` and omit
`--enable-edits`. You can keep `--anki-python` for native read tools. For JSON clients omit both Codex flags.
Reconnect and check that `collection_status` reports the intended scope and
`collection_writes` setting.

1. Finish syncing and **quit Anki before the final preview**. Leave it closed
   through verification. Review the proposed destinations, new decks, counts,
   exclusions and sample cards. You can page through every proposed move.
2. Approve that specific plan in chat. The assistant submits the single-use
   preview ID, approved card count and confirmation. The preview expires after
   ten minutes, a restart, or a collection change. Keep client approval prompts
   enabled for `apply_deck_moves`. The confirmation argument comes from the
   client and cannot independently prove human consent.
3. AnkiAgent uses Anki's [native collection API](https://docs.ankiweb.net/addons/the-anki-module)
   in a separate process. It checks the cards, creates a private full-collection
   `.colpkg` backup without media, moves and verifies cards, and refreshes the
   index. A backup includes decks outside the selected scope. Keep it private.
4. To undo, ask to preview reversing a batch from `deck_change_history` and approve
   that preview. Undo checks current placement, moves the same cards back and
   keeps newly created empty decks. It does not rewind subsequent reviews.

Backups and records stay under `deck-changes` in the selected MCP cache directory
until removed. Each batch consumes disk space. If a write times out or reports
a pending, in-progress or uncertain result, inspect the history, backup and card
locations before attempting another change. A failed batch attempts rollback.
Only verified successful batches support automatic undo.

## Refresh, update or remove

**After studying or syncing**, ask “Refresh my Anki snapshot and tell me how
many cards are mature now.” The assistant can call `collection_status` with
`refresh=true`. This checks the source and updates the local cache if needed
without restarting. The server also checks on the first tool call of a new
session. Notes, card state and statistics share a snapshot. If the source goes
offline, the server can still read a matching cache and report its timestamp.

**To update a clean checkout**, run `git pull --ff-only` after publication, then restart the client. Keep your original server arguments. If you already have the updated code, skip the pull. You do not need to register again. For a ZIP install, use the
updated source in the same location. To inspect a Codex registration, run
`codex mcp get ankiagent`. To disconnect it, run `codex mcp remove ankiagent`.
If you want to switch profiles, remove the old registration first and rerun
setup with the new selection. Other clients can replace just their `ankiagent`
entry. Removing a registration leaves your local search cache in place.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Python is missing or too old | Install [Python 3.12+](https://www.python.org/downloads/) or use `uv run --no-project --python 3.12 install_mcp.py --codex` if you have uv. |
| No profile found | Open Anki, sync, and retry. For a custom location pass `--collection` and quote the path. |
| Wrong deck or unexpected count | Check the reported scope. Select the profile explicitly and use `--deck ""` for all decks. One note can generate several cards. |
| Codex CLI missing | Run setup without `--codex` to get the local command and arguments for another client. |
| Server already exists | Inspect the previous entry before replacing it. Repeating setup with identical options is safe. |
| No tools appear | Reconnect after setup. Check the client log and ensure the project folder hasn't moved. Rerun setup if needed. |
| Cards are stale | Sync desktop Anki, then ask for a snapshot refresh. Check `source_available`, `source_changed` and `snapshot_at`. |
| Statistics unavailable | Choose a native `collection.anki2` with scheduling data. |

## Advanced usage

To prepare the index manually or diagnose a client launch, run the generated
command with the same arguments and append `--status`. Add `--rebuild` to
force a fresh index. When using a custom `--cache-dir`, give each profile and
deck scope a separate directory. Indexes contain private study data. The
default installer puts them under the Anki Agent data directory in `mcp-cache`.

For clients that require local HTTP, run the generated command with
`--transport streamable-http --port 8766` and keep that process running. Use
`http://127.0.0.1:8766/mcp`. The server binds only to loopback, checks Host and
Origin, and has no remote authentication. Do not publish or tunnel it.

## Available tools

| Tool | Behavior |
| --- | --- |
| `select_cards` | Select exact card IDs or intersect note, ordinal, tag, deck, Browser, field, due and recall filters. Render clozes and reuse the selection ID. |
| `inspect_collection` | Discover models, named fields, templates, decks, presets and local media inbox. |
| `match_objectives` | Rank exact tags and conceptual candidates separately, map overlaps, retain card states and return a combined selection. |
| `study_report` | Review activity, first-attempt retention, recorded times, new introductions, due workload, FSRS and preset information. |
| `audit_cards` | Flag mechanical issues for review without changing notes. |
| `get_note_images` | Retrieve up to 10 referenced images with a 10 MiB aggregate limit. |
| `build_deck_package` | STDIO only. Export authored notes to a new APKG and test two isolated imports. |
| `preview_changes` | Simulate card or note edits, deck changes, preset assignment or direct authoring on a temporary copy. |
| `inspect_changes` | Page through exact proposed effects or unresolved conflicts. |
| `apply_changes` | Editing only. Requires one-use preview ID, approved counts and explicit confirmation. |
| `change_history` | Editing only. Check batches, backups and uncertain outcomes. |
| `preview_undo` | Editing only. Preview a guarded inverse without deleting new notes, decks or media. |
| `browse_decks` | Browse child decks or search by name. Counts include descendant cards, direct cards and suspended cards. |
| `review_history` | Daily answers, recorded minutes and review pass rates by current deck and tag prefixes, for 1–366 days. |
| `preview_deck_moves` | Build tag-based rules and report counts, exclusions, conflicts and examples. |
| `inspect_deck_moves` | Page through proposed cards and obtain a `cid:` search for the current page. |
| `apply_deck_moves` | Editing mode only. Apply a confirmed move or reversal from an unexpired preview. |
| `deck_change_history` | Editing mode only. List batches, status and local backup directories. |
| `preview_undo_deck_moves` | Editing mode only. Preview restoring the original card locations. |
| `collection_status` | Note count, deck scope, source availability/freshness, and limitations. Set `refresh=true` to refresh a changed snapshot. |
| `collection_stats` | Individual-card counts for mature, young, new, learning and relearning cards, plus availability and stored repetition/lapse counters. Filter by deck subtree and/or whole-level tag prefixes. Includes suspended and buried cards by default; use `include_suspended=false` or `include_buried=false` to exclude them. |
| `lookup_question_ids` | Use up to 100 numeric strings and a `tag_prefix` such as `Practice::SetA` to match immediate child tags. Use `summary_only=true` for per-ID counts and a deduplicated Anki search without note text. |
| `question_block_stats` | Same IDs and parent tag. Counts distinct notes, cards, new, mature and suspended cards for each ID and the full block. |
| `study_gaps` | Give a parent `tag_prefix` to rank child topics by mature-card share. Default minimum is 5 cards. Topics can overlap. |
| `find_leech_cards` | Finds individual cards with at least 8 recorded lapses by default. Adjust `min_lapses` as needed. Independent of Anki’s leech tag. |
| `search_notes` | Up to 8 independent short queries. Searches front, back, supplementary fields, and tags; supports deck-subtree and exact-tag filters. |
| `browse_tags` | Find actual full tag paths by `contains`, or immediate child branches by `prefix` (empty string for roots). Use `id_branches=true` for numeric tag parents and the number of numeric tags under each. Optional deck filter. |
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

For example, ask “How many mature renal cards do I have, excluding suspended
cards?” The assistant can discover your renal tag and call `collection_stats`
with that prefix and `include_suspended=false`.

For “How many reviews did I do today?”, use `review_history(days=1)`. It reads
the local review log on demand. Days start at local midnight, which may differ
from Anki's rollover time. Answers include learning, relearning, review and
filtered study. The review pass rate counts Hard, Good and Easy on review rows
only. Recorded answer time omits breaks. Filters use current decks and tags
and exclude deleted cards. Historical maturity and future due dates are outside
this report. Deck browsing, review history and move previews require the
original collection file. Cached note search and card statistics still work
offline.

Search uses AND between keywords and quoted phrases. It never silently
broadens an empty query to OR. Use separate queries for synonyms or alternative
concepts. Field prefixes include `front:`, `back:`, and `extras:`. `tag:` is a
substring filter; `exact_tags` accepts complete paths discovered by browsing.
This is AnkiAgent's search syntax, not the full native Anki query language.

Search and detailed QID lookup return `total` and `next_offset`; pass that offset to
continue the same request. Limits apply independently to each query/question.
Results retain local note IDs, GUIDs, and `nid:` queries. BM25 scores are ranking
signals, not confidence or medical relevance probabilities.

## Example conversation

> Find relevant notes for these IDs under my Practice::SetA tag: 123, 456, 789. Show the exact
> tagged matches and tell me which IDs are unresolved.

> Here is my own summary of a concept I missed. Find a focused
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
.venv-mcp/bin/python -m unittest discover -s tests -p 'test_mcp*.py' -v
```

These checks cover exact QID matching, isolation between tag branches, supplementary text,
pagination, offline snapshot card states, image containment, failed-build recovery,
coherent WAL snapshots, real SDK tool discovery/calls, and a real STDIO subprocess.

Native tests create disposable collections. Set `ANKI_TEST_PYTHON` to the Anki Python executable to require these tests on machines without automatic detection.
