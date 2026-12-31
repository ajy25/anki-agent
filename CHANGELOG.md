# Changelog

Anki Agent MCP and Anki Agent Desktop install separately. Each version lists the products that changed. Published versions link to their GitHub release.

## Unreleased

### Anki Agent Desktop

- Ambient Tutor has an optional **Preceptor** style. After you flip, it asks you to explain the answer, then points out gaps and gives hints. **Show full explanation** is always available. Use it on every card, or choose **Preceptor when I ask** and click **Precept this card** so other cards send nothing to your model. Full explanation remains the default. [Choose a style](docs/MAC_SETUP.md#review-with-ambient-tutor).

## [1.8.0](https://github.com/ajy25/anki-agent/releases/tag/v1.8.0) — 2026-12-30

### Anki Agent MCP

- Add `--live` to a local STDIO connection to ask about the current card, recent grades or Browser selection. Read-only connections get four Live reads. Editing connections also get six controls. [Set up Live](docs/LIVE.md) on macOS or Linux.
- [Rename up to 500 decks](docs/MCP_WORKFLOWS.md#rename-multiple-decks) with one preview, approval and undo. With Live connected, approved batches run inside Anki after you pause reviews and close editors.
- Move cards across study presets while keeping due dates, intervals, flags and review history. Matching FSRS settings preserve memory estimates. When settings differ, Anki can rebuild them from review history.
- Undo checks the deck IDs saved with new moves and renames. If another deck takes the original name, Anki Agent refuses to restore cards to the replacement.

### Anki Agent Desktop

- Open **Tutor → Live** to follow the displayed card, start a deck, flip, grade, flag, check recent grades, undo or open the Browser. Search moves and undo support the same open-collection workflow and deck checks as MCP.
- Desktop checks the profile and deck before reusing a cached index when the collection is unavailable. A damaged index signature triggers a rebuild when the source is available.
- Older Ambient add-ons can start a session while an update is available. Live refreshes the displayed card after edits and undo.

**Upgrading to Live?** Install or update the shared add-on from **Tutor → Ambient**, restart Anki and check **Tools → Anki Agent Live** in the intended profile. Ambient and Live work independently. Standard MCP still works with Anki closed and no add-on.

## [1.7.1](https://github.com/ajy25/anki-agent/releases/tag/v1.7.1) — 2026-12-27

### Anki Agent Desktop

- Ambient Tutor starts preparing the current and likely next card together when the question appears. Each explanation stays hidden until you flip its card. **Prepare one card ahead** defaults on and remembers your choice. Skipped predictions can still cost credits.
- Rating a card **Again** saves its completed explanation and citations in memory. **Hard** keeps them available until **Good**, **Easy**, the next Anki study day or quitting Desktop. Undo still has its own three-card history.
- Ambient now looks up related pharmacology notes in the selected deck. Its default instructions cover each drug’s indications, mechanism, adverse effects and precautions, even on cards that test just one detail.
- Desktop cleans up unused temporary files from interrupted search index builds. After a verified upgrade, the command-line installer keeps one rollback copy and removes older inactive copies it can verify.

**Upgrading Ambient?** In **Tutor → Ambient**, choose **Update add-on…** if prompted, confirm in Anki and restart Anki. [Add-on 1.2](docs/MAC_SETUP.md#review-with-ambient-tutor) enables question-side preparation and same-day reuse after Again.

## [1.7.0](https://github.com/ajy25/anki-agent/releases/tag/v1.7.0) — 2026-12-26

### Anki Agent MCP

- Added [opt-in vector search](docs/MCP.md#optional-vector-search) by note GUID or text. During MCP setup, preview pending notes and cost, then choose local MiniLM, OpenRouter or skip. Updates reuse existing vectors, including matching Desktop entries.

### Anki Agent Desktop

- Added a [command-line installer](docs/DESKTOP_INSTALL.md#2-install-from-terminal) with a folder prompt, release verification and rollback on failed upgrades.
- Ambient can restore up to three previous explanations and their sources after an undo without another model request.
- Regular and Ambient Tutor require a deck search before each new reply. Ambient can compare several alternatives in **Tell them apart** and checks each bullet’s citations separately.
- Desktop reuses the local search index after ordinary reviews and updates the changed card records at startup.
- Added OpenRouter Free Router as an optional chat model for Tutor, Ambient, AI assist and Deep search. It uses automatic reasoning settings and tracks token counts at zero chat cost.
- Added per-model reasoning effort. DeepSeek V4.1 Flash 1214 and Tencent Hy4.1 Flash replace Gemini. GPT-6 Luna remains the default.
- Weighted front and back text above tags and supplementary mentions. Repeated semantic queries reuse similarity scores across filters and pages.
- Switched to OpenRouter for all AI features. Existing OpenRouter keys and deck choices carry over.
- Added optional semantic search to Search, Tutor and Ambient, with a cost preview, resumable local index, incremental updates and per-deck controls.
- Added optional Ambient Tutor with guided add-on installation, connection checks and explanations that appear on the matching card flip. Choose **Show prompt** to read the original card text.
- Added separate system prompts and first-reply instructions for regular and Ambient Tutor.
- Ambient now targets about 150 words, prioritizes a relevant pharmacology or pathology section and ends with the current note’s tagged yield.
- Added cumulative input tokens, output tokens and estimated USD cost for each chat or Ambient session, including tool calls and retries.
- Added [Desktop installation instructions for assistants](docs/DESKTOP_INSTALL.md) and a [pricing guide](docs/PRICING.md) covering GPT-6 Luna, session estimates and index updates.
- Updated Setup and the half-screen layout. The window opens on the right and resizes down to 360 pixels wide. Sources and deck filters expand on demand in narrow windows.

## [1.6.1](https://github.com/ajy25/anki-agent/releases/tag/v1.6.1) — 2026-12-15

### Anki Agent MCP

- **Changed** — Local native collections allow edits by default. Use `--read-only` to disable writes, including on existing connections. Changes still require a preview and approval.
- **Added** — The installer can register verified connections with Claude Code and Antigravity. The assistant setup guide covers full checkouts and connection checks.

### Anki Agent Desktop

- **Fixed** — Tutor displays questions, streamed replies and saved conversations again. Citations remain clickable.
- **Fixed** — The Mac package check now loads the launcher and Settings menu so an incomplete build fails before distribution.
- **Changed** — Move and Undo use the native Anki runtime and back up the collection before writing. Sync and quit Anki first.

## [1.6.0](https://github.com/ajy25/anki-agent/releases/tag/v1.6.0) — 2026-12-14

### Anki Agent MCP

- **Added** — Select individual cards and cloze ordinals, narrow the results with Anki Browser expressions or named fields, and reuse the selection across searches, reports and previews.
- **Added** — Preview moves, flags, suspension, note edits, nested decks, renames and preset assignments. Resolve overlapping tag rules per card. Approved changes use single-use confirmations, verified backups and guarded undo.
- **Added** — Build and test APKG files with images. Update notes by external ID while retaining card identity and review history.
- **Added** — Match lecture objectives with exact tags, keywords or optional local vectors. Audit notes and check retention, upcoming workload and native FSRS data.
- **Upgrade** — Update the existing checkout and reconnect your client. If you previously enabled editing, the new write tools become available on restart. [Review permissions and workflows](docs/MCP_WORKFLOWS.md).

## [1.5.1](https://github.com/ajy25/anki-agent/releases/tag/v1.5.1) — 2026-12-14

### Anki Agent Desktop

- **Changed** — Choosing a destination deck now shows the move summary automatically. **Move cards** and **Close** stay at the top while you scroll. Changing the destination requires a fresh summary.
- **Fixed** — AI assist and Deep search now respect selected sidebar tags, including High Yield, before ranking, broadening and screening results. Tags containing commas work across all four search modes.

## [1.5.0](https://github.com/ajy25/anki-agent/releases/tag/v1.5.0) — 2026-12-13

### Anki Agent MCP

- **Added** — Run `python3 install_mcp.py` to choose a profile, install dependencies and verify the connection. Add `--codex` to register with the Codex CLI.
- **Added** — Browse tags and decks, search notes, inspect images and check daily activity. Compare maturity by topic, count cards for a block of IDs or find cards with frequent lapses.
- **Added** — Preview moves by tag in read-only mode. Optional editing uses Anki’s native API with a backup, verification and a separate undo preview.
- **Upgrade** — Restart the client. Use `browse_tags(id_branches=true)` and pass a matching `tag_prefix` to `lookup_question_ids`. This replaces the old `exam` and `bank` parameters.

### Anki Agent Desktop

- **Added** — Look up as many as 100 numeric IDs under a tag branch. Copy one Anki search for the block and see which IDs had no matches.
- **Added** — Filter notes by card state, select across pages and refresh after syncing. Search and Tutor apply deck and tag filters before limiting results.
- **Changed** — Search and Tutor are now the two desktop tabs. Organize chat was retired. Use **Search → Move to deck** to preview manual moves or **Recent changes** to undo one. Moves respect the source deck and its subdecks.

## [1.4.0](https://github.com/ajy25/anki-agent/releases/tag/v1.4.0) — 2026-11-13

### Anki Agent Desktop

- **Added** — OpenRouter support for GPT-6 Luna, Gemini 3.8 Flash and Gemini 3.5 Flash Lite alongside Groq. Both services support streaming, citations and search. Setup accepts one or both keys with separate tests. The model menu groups models by provider.
- **Added** — Experimental Organize actions. Preview cards and images before moving, suspending or unsuspending cards. Move search results to another deck and undo actions in **Recent changes**. Setup guidance includes a connection check.
- **Added** — Tutor text size, custom instructions, restore defaults and a chat history preference that also applies to the global shortcut. Search modes now have explanations and a comparison guide.
- **Changed** — Keys moved from Keychain to a plaintext `.env` file restricted to your Mac account. Keys persist across updates. The native AI model menu now focuses the in-app dropdown.
- **Changed** — Built-in examples use generic topics. The website and guides cover both providers, pricing, search, release status and troubleshooting. The license and contributors file credit Andrew Yang, Saajan Patel and Kevin Zhang.
- **Fixed** — Clearing a chat cancels pending replies. Tutor retries inappropriate forced tool calls with a relaxed tool choice. OpenRouter preserves Gemini reasoning metadata, and concurrent requests keep provider settings separate.
- **Fixed** — Organize verifies the active profile and requires a fresh single-use preview. Undo stays tied to the original collection, and uncertain outcomes remain visible for recovery.
- **Upgrade** — From 1.3.1, paste your Groq key into Setup once if prompted. Existing local `.env` keys are retained. [Mac setup guide](docs/MAC_SETUP.md) · [1.4.0 Mac installer](https://github.com/ajy25/anki-agent/releases/download/v1.4.0/Anki-Agent-1.4.0-macOS-arm64-preview.dmg)

## [1.3.1](https://github.com/ajy25/anki-agent/releases/tag/v1.3.1) — 2026-11-07

### Anki Agent Desktop

- **Added** — First public Apple silicon Mac preview. Setup selects a profile and deck and stores the Groq key in Keychain. This preview is not notarized by Apple. [First-open instructions](docs/MAC_SETUP.md)
- **Added** — Streaming Tutor answers with GPT-OSS 120B and Qwen 3.8 27B through Groq. AI requests send relevant card text to Groq. The collection stays read-only.
- **Added** — Expandable Thinking panels for Tutor, AI assist and Deep search, a card image viewer, and ready-to-paste Anki searches for notes and groups.
- **Added** — Mac setup documentation, a website with a recorded demo, automated tests, verified installer builds, dependency checks and tagged release drafts through GitHub Actions.
- **Fixed** — Registering the optional global shortcut on the main UI thread prevents a crash after saving Setup.
- **Fixed** — Empty or failed replies retry up to three times before showing an error. Late responses can no longer overwrite a new search or conversation.
- **Fixed** — Deck counts exclude duplicate notes across parent decks and subdecks. Indexing preserves images.
