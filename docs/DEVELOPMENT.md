# Run or develop Anki Agent from source

Use this guide to run and develop the source code. To install a packaged app, follow the [Mac setup guide](MAC_SETUP.md) or the [instructions for an assistant](DESKTOP_INSTALL.md).

## Install dependencies

Use Python 3.12 for the Mac packaging environment. From a checkout of this repository:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Desktop development on macOS

```sh
python launcher.py
```

The setup screen accepts an OpenRouter key, Anki profile, and deck selection. It saves the key in a private, plaintext `.env` file (mode `0600`) and preferences in `~/Library/Application Support/Anki Agent/`. The desktop app does not access Keychain. A preexisting `.env` can supply initial settings, but once settings have been saved, use the setup screen to change them.

To create a double-clickable development shortcut:

```sh
python create_shortcut.py
```

This creates **Anki Agent.app** in the project folder. It points to this checkout and Python environment; keep both in place or rerun the command after moving them. Startup output is saved in `logs/desktop.log` in the checkout. This shortcut is different from the portable app made by the [Mac packaging workflow](../packaging/README.md).

The optional desktop shortcut defaults to **Control + Option + Space**. Native hotkey registration and disposal must run on the macOS main thread; the launcher queues changes from setup workers onto that thread.

## Browser development

Copy the example configuration:

```sh
cp .env.example .env
```

Edit `.env` with your own values:

| Setting | Value |
| --- | --- |
| `OPENROUTER_API_KEY` | Your [OpenRouter key](https://openrouter.ai/settings/keys), required for AI features. |
| `LLM_MODEL` | Optional override; omit to use the provider default. See [available models and prices](PRICING.md#model-rates). |
| `LLM_REASONING_EFFORT` | Optional initial effort. The [picker](PRICING.md#reasoning-effort) stores valid per-model overrides locally. |
| `DECK_PATH` | The local `collection.anki2` path. On a typical Mac: `~/Library/Application Support/Anki2/User 1/collection.anki2`. Replace `User 1` with the actual profile name. |
| `DECK_NAME` | Exact deck name from Anki; use `::` between parent and child names. Leave blank to include the entire collection. |

Run:

```sh
python run.py
```

Open **http://127.0.0.1:5050** in your browser. The initial launch builds a search index. These `.env` settings apply to the source browser app; users of the downloaded desktop app use Setup instead.

Never commit `.env`, API keys, collections, or personal logs. See [`.env.example`](../.env.example) for optional settings.

## OpenRouter compatibility

Set `OPENROUTER_API_KEY` for the source browser app. Desktop users save their OpenRouter key in [Setup](MAC_SETUP.md). The chat model picker is independent of the embedding model.

Optional semantic search stores normalized float32 vectors in a separate SQLite file per collection, configured deck, embedding model and text format under the cache directory. The index includes a hash of the normalized front and back for each note GUID. A refresh drops stale rows before retrieval. Two workers send at most 128 texts per request to OpenRouter. Pending hashes and completed batches persist across restarts. The estimate uses approximately four UTF-8 bytes per token. Timing assumes one to three seconds per batch. Search combines keyword and cosine rankings using reciprocal rank fusion after applying metadata filters. See [semantic search](MAC_SETUP.md#semantic-search).

The OpenAI-compatible client targets `https://openrouter.ai/api/v1`; it never uses `OPENAI_API_KEY` for OpenRouter. Key testing uses authenticated `GET /key` because `/models` is public. Client routing and request options are selected from each request’s model, without changing the process provider for concurrent requests. All chat requests use the same request adapter, which translates token limits and omits temperature for GPT-6 Luna, DeepSeek and `openrouter/free`. The [Free Router](PRICING.md#free-router) uses the picker’s Auto setting and sends no reasoning override. Every tool round keeps the router ID even if OpenRouter reports a specific model in the response. Each request captures its own model and reasoning effort, including retries and parallel Deep search batches. The tool loop preserves OpenRouter `reasoning_details` and provider tool metadata between rounds, while showing only readable model-returned text in Thinking. Some models return no readable reasoning.

`TutorUsage` in [tutor_usage.py](../ankiagent/tutor_usage.py) prefers OpenRouter's reported `usage.cost`, including zero. The fallback uses `RATES` in USD per million tokens ordered by input, output and cache read. The [pricing guide](PRICING.md) explains cache writes, service tiers and long prompts. Keep the dated rates in that guide, the README and the website aligned with `RATES` and `semantic.PRICE` (USD per token). Query embeddings used by Tutor count toward both the active session and the index.

Regression tests use the actual OpenAI SDK with mock HTTP/SSE responses, including streamed search → tool result → cited answer, provider/key isolation, and Setup UI races. They make no paid requests; test actual provider availability with your own account before a release.

## Study features

- **MCP** exposes note retrieval, deck browsing, daily review statistics and tag-based move previews. Local STDIO editing is on by default for native collections. With Anki closed it delegates verified moves to Anki’s native Python in an isolated process. Use `--read-only` to disable writes. Standard MCP tools need no model key. The [optional vector tool](MCP.md#optional-vector-search) accepts a local seed GUID or a query embedded by local MiniLM or OpenRouter. Only `install_mcp.py --index local` adds `requirements-mcp-local.txt` to the MCP environment and permits a pinned model download. The server opens cached weights offline. See [MCP setup and tool reference](MCP.md). Install `requirements-mcp.txt` separately from the desktop dependencies.
- **Keyword-only search** runs the local indexed text/tag search without a model call. **Include similar notes** can add semantic candidates for plain queries. See the [search guide](SEARCH.md) for the user-facing comparison.
- **AI assist** (`assisted_search`) uses a tool loop to discover tags, browse the tag tree, and probe keyword searches. It returns an AND/OR keyword-and-tag plan, which is executed locally against the selected deck. An enabled semantic index adds candidates by meaning to both AI search modes. AI assist skips per-result model screening. The UI endpoint returns matches up to its 100,000-result safety bound.
- **Deep search** (`deep_search`) first builds a broader plan and retrieves up to `DEEP_SCREEN_HARD_MAX` (400) candidates. When no candidates match, it tries relaxed tag-only or keyword-only plans. Above `DEEP_SCREEN_THRESHOLD` (120), it asks for refinement or confirmation before screening. Screening sends short front/back summaries (280-character text budget plus topic tags), in batches of 12 with up to four concurrent calls, and keeps the cards the model selects with brief reasons. It does not read full cards or evaluate the entire collection. Failed screening batches are reported as incomplete results.
- **Tutor** (`/api/tutor`, `tutor_chat`) streams replies that cite source cards. It is read-only: its tools are `search_deck` and `read_note`. A named `search_deck` call is required before an answer. If a provider ignores the requirement, the app withholds its text and performs the scoped search itself. Failed responses retry up to three times after the initial attempt, for at most four attempts.
- **Ambient Tutor** is optional on macOS and Linux. Use **Tools → Add-ons → Get Add-ons** with [**1115347001**](https://ankiweb.net/shared/info/1115347001) for the published build. For development, use **Download add-on** in a browser and install the local build via **Tools → Add-ons → Install from file** instead. Keep only one copy enabled. Restart Anki, then choose **Start Ambient**. The add-on uses Anki’s reviewer hooks and a user-local Unix socket. Desktop matches each event to its scoped index and provides the exact card as the first source. Desktop preloads related notes using the current vector or keywords. When the card text names a drug in its AnKing Library pharmacology tags, a local lookup also finds notes under the same drug’s clinical use, mechanism, adverse effects and contraindications. The app prioritizes indications across drugs, merges duplicates and sends up to six related excerpts from the selected deck. Cards without these tags use the same per-drug instructions and regular deck search. This step is logged as `review_card`. The first model call still requires `search_deck`, with a scoped fallback if the provider skips the call. For **Tell them apart**, the first bullet must cite `[1]`. Each additional bullet must cite at least one other note retrieved by `search_deck` or `read_note` in this turn. Desktop buffers the section, checks each bullet’s source IDs and retains every valid alternative. The section requires a valid first bullet and at least one valid alternative. The reader can check the factual match by opening the cited notes. Add-on 1.8.0 uses protocol 4. Protocol 3 retains lookahead. When the question appears it reads two entries from Anki's scheduler and reports the second only if the first matches the current card. With lookahead enabled, Desktop checks scope, note ID and ordinal before preparing a single independent turn. A matching question adopts its pending stream or completed reply. A mismatch cancels the prediction. Each concurrent stream tracks its own cumulative usage until settlement. Older add-ons still support basic review. Desktop prompts users to upgrade for question-side lookahead.
- **[Live](LIVE.md)** uses a separate per-profile Unix socket and random session token. The local profile stores only the Live preference in `ankiagent_live_enabled`. The profile open hook starts a fresh session when enabled, and closing the profile removes credentials without changing the preference. The add-on serializes collection operations using Anki’s QueryOp and CollectionOp. Live snapshots use VACUUM INTO, then the existing read and preview code. The apply request references a single-use journal and its SHA-256 digest. The native worker and add-on share verification and rollback code. Only a missing connection before dispatch can fall back to the worker. Run `tests/test_mcp_live.py` with a disposable native runtime containing Anki and PyQt6 via `ANKI_TEST_PYTHON`.
- **Review memory** matches card ID, indexed text, deck, model, effort, Anki day and review count. The three-entry undo cache uses the count before grading and clears when Ambient stops. Again keeps a completed first reply and its cited sources under the post-grade count. Hard updates the count. Good and Easy release the reply. This separate cache stays in memory across Ambient sessions in the same window and expires at Anki's day cutoff. Saving Ambient instructions clears both caches and cancels pending lookahead. The UI buffers the reply until the matching answer event. The final yield line uses only the exact note’s recognized `#Low/HighYield` tags. See [review setup and API usage](MAC_SETUP.md#review-with-ambient-tutor).
- Tutor, AI assist, and Deep search expose model-returned reasoning and tool activity in a collapsible **Thinking** panel. If no reasoning is returned, the panel states that. Keyword-only search does not invoke the model.
- The model picker is available in both desktop and browser views. **Settings → AI model…** focuses it on Mac. The menu remembers the selected model for subsequent requests.
- **Tutor → Settings** (also **Settings → Tutor settings…** on Mac) edits the Tutor system prompt and first-reply instructions through `/api/tutor/settings`. Regular and Ambient instructions are stored separately in `tutor-settings.json` and `ambient-tutor-settings.json` in the app data folder and read for each new request. The Tutor toolbar's text-size control is stored locally in the browser and scales conversation text and the composer.
- **Move to deck** lets the user choose the destination for checked notes across pages or the current page if none are checked, preview the affected cards and confirm the move. Expandable rows load notes in batches of 50 through `/api/notes`. Manual moves and undo use Anki’s own runtime after Anki quits. Each change has a verified backup and worker record under `desktop-changes/`. The desktop app records original decks in `move_history.json` in the app data folder. **Recent changes** also supports undo for earlier suspension changes.
- Card images load from `collection.media` beside the collection. For another media location, set `MEDIA_DIR`. Clicking an image opens a larger view.

Only cards within the chosen source deck and its subdecks move. The desktop app binds previews to the resolved collection path and fingerprint. The native worker rechecks card IDs, note GUIDs, source decks and suspension before writing. Confirming a move requires a single-use preview that expires after ten minutes. Changing the selection requires a new preview. Undo records are tied to their original collection. Older records without a collection identity cannot be safely undone through the app. If Anki's response is lost or a change cannot be verified, its recovery record remains in **Recent changes**, marked **Outcome unconfirmed**, even beyond the normal history limit. Check Anki or use Undo before trying the action again.

Desktop AI features have read-only access to the collection. AI features send questions and relevant card text to the selected provider; OpenRouter routes these requests to its underlying providers. Citations help verify answers; they do not guarantee correctness.

## Refresh the source app's index

Desktop checks the index once per startup or profile switch. If the collection file or WAL changed, a read-only SQLite transaction compares the scoped card identities, deck paths, ordered note fields and tags with the cache. When only scheduling data changed, Desktop commits changed card states and snapshot metadata together in the local index. A later Anki write remains visible as a change. Searchable edits, scope changes and manual refreshes trigger a full build.

Restart after changing or syncing a collection. For the `.env`-configured browser app, force a rebuild with:

```sh
python -m ankiagent.ingest --force
```

A TSV export (`.txt`) can also be used as `DECK_PATH` in the source browser app. The desktop setup screen expects an Anki collection.

## Tests

```sh
DECK_PATH=/unused/collection.anki2 python -m unittest discover -s tests
node --test tests/test_*_ui.cjs
```

The JavaScript checks use Node's built-in test runner. Node is for development checks, not a requirement for end users.

Pushes to `main` and pull requests run these suites and build a smoke-tested Mac installer automatically. CI uses Python 3.12, Node 24, and `packaging/requirements-macos.txt`. See [automated checks and releases](CI_CD.md) for the exact checks and tagged-release workflow. Set the app version in the root `VERSION` file.

## Common source configuration errors

| Problem | Check |
| --- | --- |
| `DECK_PATH is not set` | Create `.env` and set `DECK_PATH`. |
| Deck file not found | Confirm the collection path and profile name. |
| No deck with the configured name | Use the exact deck name, including `::` separators, or leave `DECK_NAME` blank. |
| AI requests fail | Check the key, connection, model availability, and your provider’s account limits or credits. |
| Missing images | Check `collection.media` beside the collection, or set `MEDIA_DIR` and restart. |

## Code map

```text
run.py                  Source browser entry point
launcher.py             macOS desktop launcher and native menus
desktop_entry.py        Packaged desktop entry point and smoke test
create_shortcut.py      Source-backed .app shortcut and icon generation
ankiagent/
  desktop.py            Setup routes and background deck preparation
  settings.py           Per-user preferences and app-managed .env credentials
  hotkeys.py            Native macOS hotkey registration
  app.py                Study UI server and APIs
  tutor_usage.py        Count tokens and estimate costs across model calls
  ambient.py            Match review events to indexed cards
  addon_package.py      Package the shared Ambient and Live add-on
  ambient_addon.py      Add-on entry point and Anki review hooks
  live.py               Local session transport and collection snapshots
  live_addon.py         Optional reviewer commands and batch edits inside Anki
  ingest.py             Search-index creation
  parse.py              Anki collection and TSV reading
  search.py             Keyword and tag search
  llm.py                AI search and tutor
  llm_client.py         OpenRouter client
  semantic.py           Background embeddings and cosine retrieval
  providers.py          Desktop provider metadata and credential names
  anki_runtime.py       Locate and check Anki’s Python interpreter
  collection_source.py  Read-only collection snapshots shared by Desktop and MCP
  desktop_collection.py Desktop previews and isolated native changes
  organize.py           Desktop move preview, confirmation and undo history
  study.py              Numeric tag branches, block summaries and study statistics
  mcp_server.py         MCP registration and CLI
  mcp_setup.py          Installer verification and client settings
  mcp_live.py           Reviewer tools for local MCP connections
  mcp_workspace.py      Card selection, previews, changes and undo
  mcp_semantic.py       Optional MCP vector lookup and installer builds
  mcp_local.py          Offline MiniLM embeddings for MCP
  mcp_collection.py     Read-only deck and daily review queries
  mcp_organize.py       Tag-based preview, inspection and change history
  native_moves.py       Isolated Anki worker for backups, moves and reversal
  native_workspace.py   Apply and verify batches of collection changes
  native_material.py    Validate note content and stage local media
  templates/            HTML pages
  static/               Styles and scripts
packaging/              Standalone Mac builds and release instructions
```
