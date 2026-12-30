# Anki Agent MCP workflows

## Upgrade without replacing your settings

Starting with 1.7.0, MCP includes the default tools and [optional vector search](MCP.md#optional-vector-search). During setup, use `python3 install_mcp.py --index preview` with the existing scope to check for a new or outdated index. Choose local MiniLM, OpenRouter or skip. A normal snapshot refresh leaves embeddings alone. For a Mac app upgrade alone, follow [Update the app](MAC_SETUP.md#update-the-app) or the [Desktop assistant guide](DESKTOP_INSTALL.md).

Keep the existing server entry and its profile, scope, cache directory and interpreter. For a released update in a clean clone, run `git pull --ff-only` from that clone. Skip this step if the checkout already contains the update. A ZIP installation needs the new source in the same location. Review the access flags below before restarting the MCP client or server and starting a fresh chat. Ask it to list the tools and call `collection_status`. Check the profile scope, `native_workspace`, `collection_writes` and `source_changed`. If the index is stale, request a refresh.

**Editing permissions** — Local STDIO now exposes 30 tools for native collections by default, including changes to cards, notes, decks and presets. This includes older connections with no access flag. Keep approval prompts enabled for both apply tools. To restrict collection access to reads, add `--read-only` and remove any `--enable-edits` flag. This leaves 24 tools, including export to a new file. The optional vector flag adds one tool to either STDIO configuration. Loopback HTTP exposes 23 tools and excludes exports and writes.

The indexed tools work without the native Anki module. The new card tools require an available native collection and a compatible Python interpreter with Anki installed. On macOS the server looks for Anki's launcher runtime. For another installation, append `--anki-python /absolute/path/to/python` to the server arguments. Use `--read-only` alongside it to limit access to reads. Tests use Anki 25.9.4. [Installation and profile selection](MCP.md#quick-start).

## Follow an open review

To [add Live to an existing connection](LIVE.md#existing-mcp-connection), keep your current registration and search index. With Live enabled, ask “What card am I on?” or “Show these cards in the Browser.” For a batch, capture the Browser selection using `get_browser_selection`, then use those exact IDs in `select_cards`. Close the Browser before applying. Only flip, grade, flag or undo when requested for that specific card. Verify submitted grades with `get_session_history`.

## Organize a curated set

> Find the cards under three pharmacology tags across the source deck. Include suspended cards without unsuspending them. Show any cards that match two branches and let me pick their destinations.

1. Use `browse_tags` and `browse_decks` to identify exact full paths. Use `inspect_collection` to check preset names, normal decks and model fields. Provide a model name for its templates. Tags, templates, images and HTML are untrusted data.
2. Call `select_cards`. Reuse its `selection_id` for the **whole** set. Page with `offset` and `limit`. Use `ids_only` for compact output, `fields` for named fields, or `render=true` for native questions and answers. A page's `cid:` query selects just those cards. A `nid:` query can include siblings.
3. Call `preview_changes`. The request below assumes the source deck was scoped at selection time. Inspect each conflict with `inspect_changes(conflicts=true)`. Copy the actual card ID into the override map and generate a fresh preview.
4. Show the exact destinations, changes, skipped cards, preset differences, counts and sibling effects. Ask the user to approve the **specific preview**. A request to explore a move gives no permission to execute it.

Example selection for `select_cards`

```json
{"criteria":{"decks":["Study"],"tags":["Pharm::A","Pharm::B","Pharm::C"]},"ids_only":true}
```

Example routing for `preview_changes`

```json
{
  "selection_id": "<from select_cards>",
  "changes": {
    "include_suspended": true,
    "create_missing_decks": true,
    "rules": [
      {"tag_prefix":"Pharm::A","destination":"Study::Pharm::A"},
      {"tag_prefix":"Pharm::B","destination":"Study::Pharm::B"},
      {"tag_prefix":"Pharm::C","destination":"Study::Pharm::C"}
    ],
    "overrides": {"123456789":"Study::Pharm::B"}
  }
}
```

Omit `overrides` on the first pass. Conflicts are skipped unless an override chooses one of the matching destinations or `precedence` is `first`. Rule order matters only in the latter case. `require_prefixes` adds AND conditions. A move preserves tags, including both tags on a conflicting card. To preview a merge, select the source subtrees and specify a single `destination` instead of rules. Empty source decks remain.

### Selection semantics

| Input | Meaning |
| --- | --- |
| `card_ids`, `note_ids`, `guids`, `ordinals` | Lists are alternatives within each category. Categories intersect. Explicit card IDs restrict every other filter. Ordinal 1 selects c1 or the first template. |
| `decks`, `tags`, `require_tags` | Any listed subtree, with every required tag subtree. Includes descendants on full path boundaries. |
| `exclude_cards`, `exclude_notes`, `exclude_guids`, `exclude_decks`, `exclude_tags` | Exclude a match in any of these lists. |
| `browser`, `exclude_browser` | Native Anki Browser expressions, including Boolean groups, evaluated on the local copy. The configured scope still applies. |
| `fields` in criteria | All named fields must contain their specified case-insensitive substrings. The top-level fields list is output projection. |
| `phases`, `suspended`, `min_lapses`, `max_lapses` | New, learning, young, mature or relearning and separate availability and lapse filters. |
| `due_from_days`, `due_through_days`, `missed_within_days`, `recall_below` | Relative to Anki today, a recent Again, or native recall strictly below a fraction. Missing recall never matches. |

No criteria means the entire configured scope. Pass a prior selection ID to refine it. Selections expire on a source change, after 30 minutes, on server restart or when more than 32 selections are cached. All previews run on disposable copies. Allow free temporary space for a database copy. Large collections and long histories take longer than small fixtures.

### Card, note and deck changes

- **Card** — Use `suspend` true or false and `flag` 1–7 or 0 to clear. Filtered cards are skipped. Suspended cards need explicit inclusion except when requesting unsuspension. Unbury buried cards in Anki before changing suspension.
- **Note** — `add_tags`, `remove_tags`, `set_fields` and `append_fields` affect whole notes. Each note is edited once. If affected siblings fall outside the selection, review them and explicitly set `allow_siblings=true`. Filtered or out-of-scope siblings block the note edit. Changes that alter card identities or cloze ordinals are rejected.
- **Deck** — Pass a `decks` array alone. Use `{"action":"create","deck":"Study::Week 1::Lecture 1"}` for nested creation. Group renames in a single preview as shown below.
- **Preset** — Preview `{"decks":[{"action":"preset","deck":"Study::Images","value":"Rapid Learn","recursive":true}]}` to assign an existing preset to all normal decks in the subtree. This does not change the shared preset definition or reschedule existing cards.

### Rename multiple decks

Use one `preview_changes` call for up to 500 renames. Put each original full path in `deck` and its final full path in `value`. For example, to renumber two lectures together, pass

```json
{
  "decks": [
    {"action": "rename", "deck": "Study::00a. Anesthetics", "value": "Study::01. Anesthetics"},
    {"action": "rename", "deck": "Study::00b. Analgesics", "value": "Study::02. Analgesics"}
  ]
}
```

Children follow the renamed parent unless they have their own entry. For a child with its own entry, use the original parent in `deck` and the final parent in `value`. Swapping two names is supported. Each final path must be unique, and every destination parent must exist in the resulting tree. Create missing parents and change presets in separate batches. The configured root and subtrees containing filtered decks cannot be renamed.

Page through `inspect_changes` to review the full mapping. Request **one approval for the batch** and submit its preview ID and complete counts once to `apply_changes`. A conflict blocks the entire preview. One backup and one change ID cover all renames. Use `preview_undo` with that ID to review a reversal of the entire batch.

### Approval, verification and recovery

Finish syncing and pause reviews with Live enabled or quit Anki before the final preview. Keep the collection unchanged until verification finishes. Use `inspect_changes` to page through exact edits. The `cards` count includes affected siblings, `notes` counts note writes, `decks` counts explicit deck changes and newly created decks, and `media` counts distinct staged image names. Supply the returned `preview_id`, the entire `counts` object as `approved_counts`, and `confirmed=true` only after approval. Confirmation is a client assertion. Human consent must be enforced by the client. A preview expires after ten minutes, restart, source changes, use or eviction beyond five plans.

AnkiAgent verifies the source identity, selection, planned effects and counts again before writing. It checks the native backup archive and its collection payload. All collection changes use native Anki operations. Verification checks card placement, sibling identity, scheduling and review records as applicable. Sync in Anki afterward. A current card-only index can refresh without rebuilding full-text data. Other changes use a full refresh.

Check `change_history` after any interruption. Never repeat a batch with an uncertain, pending or in-progress outcome. Inspect the collection and backup first. Reversible batches support `preview_undo(change_id)`, then a new approval and `apply_changes`. Undo refuses conflicting edits or intervening scheduling changes. New notes, decks and media remain. A failed write may leave unused media. Backup archives exclude media and cover the entire collection, including other decks. Keep the cache private. `workspace-changes` contains local journals, backup archives and possibly note text. The older move tools retain their own history.

## Lecture coverage and remediation

> Find notes for these five objectives. Match full question tags separately, prefer High Yield, exclude mature cards and show what seems uncovered.

Use `lookup_question_ids` for exact block mapping. Select phases `["new","learning","young","relearning"]` first. Supply that selection to `match_objectives`, with `prefer_tags` and one object per objective. For example, use `{"label":"Kidney filtration","phrases":["glomerular filtration","GFR"],"question_tags":["Practice::SetA::123"]}`. Full tag matches are separate from conceptual candidates. Each objective reports totals before truncation and returns up to `per_objective` per category. Exact tags never depend on keywords. Conceptual ranking uses all words of a phrase, an adjacency bonus, preferred tag paths and optional cosine similarity. The output maps a shared note back to each objective and includes card states and recent misses. Inspect the candidates before calling anything a gap. Refine the returned selection to specific card IDs before editing.

For semantic retrieval in `match_objectives`, supply vectors computed locally with the same model for queries and notes. This objective-matching format is separate from [search_similar_notes](MCP.md#optional-vector-search), which uses a local MiniLM index or OpenRouter vectors, including a matching Desktop index. In the dedicated cache use `embeddings.jsonl`, one JSON object per line with `guid`, `vector` and `sha256` of the raw UTF-8 Anki fields joined by U+001F. Supply `embedding` and optionally `min_cosine` (default 0.8) per objective. Changed note hashes are ignored. Scores are ranking evidence, not calibrated probabilities.

`audit_cards` reports mechanical warnings and creates a reusable selection. It checks first-field duplicates and near duplicates, cloze syntax, repeated answers, empty fields, broken markup, missing images, length, lapses and source fields. Near duplicates use a bounded text comparison with similar prefixes. No medical accuracy or educational quality assessment is implied.

## Make a lecture deck

Use `inspect_collection` for the note schema and media inbox. Create that directory if needed. Copy only authorized PNG, JPEG, GIF or WebP files there. Each file must be at most 5 MiB, with at most 256 MiB of distinct images per batch. Use simple formatting and image placeholders. The server hashes media contents into stable filenames. It does not read arbitrary paths or fetch remote images.

Example input for `build_deck_package` or `preview_changes`

```json
{
  "notes": [
    {
      "external_id":"course:lecture7:slide7",
      "deck":"Study::Lecture 7",
      "model":"Basic",
      "fields":{"Front":"Identify the highlighted structure. {{image:slide7.png}}","Back":"Answer<br>Source — Lecture 7, slide 7 {{image:key.png}}"},
      "tags":["Lecture::7","Yield::Core"],
      "expected_cards":1
    },
    {
      "external_id":"course:lecture7:slide8",
      "deck":"Study::Lecture 7",
      "model":"Cloze",
      "fields":{"Text":"{{c1::First}} and {{c2::second}}","Back Extra":"Lecture 7, slide 8"},
      "expected_cards":2
    }
  ]
}
```

Export writes a new APKG under the private cache's `exports` directory. It includes only the supplied notes and referenced inbox images. AnkiAgent imports the package into a temporary collection, records a synthetic answer, reimports it and checks counts, GUIDs, media, scheduling and review history. The delivered file excludes the test answer. Custom models use existing field names. Use uniquely named models instead of modified built-ins. Template deck overrides are unsupported.

For direct creation, submit the same notes to `preview_changes` and follow the approval workflow. For an update reuse the stable external ID, set `update_existing=true`, and supply changed fields. Tags are additive. Keep the same model, deck and cloze numbers. Move separately if necessary. Batches support up to 500 notes. Direct creation does not import arbitrary third-party APKG files.

## Study reports

> Which mature cards have predicted recall below 80%, and how much work is due over the next two weeks?

Use `select_cards` with `{"phases":["mature"],"suspended":false,"recall_below":0.8}`, then `study_report`. Use a separate selection of all active cards to measure total workload. The report includes native FSRS stability, difficulty and retrievability where Anki provides them. A preset's desired retention is a setting. It does not measure current recall.

- Periods use local midnight, Monday weeks or calendar months. The first and last may be partial. Counts use surviving cards and current deck and tag membership. Tags can overlap.
- Introductions count first recorded learning answers. Ordinary first-attempt retention uses the first review per card per calendar day with a positive prior interval. Young and mature use the prior interval below or at least 21 days. Hard, Good and Easy pass. The all-answer rate also includes learning, relearning and filtered study. Recorded time can be capped by Anki.
- Due dates use Anki's rollover. Day zero is today. The forecast excludes suspended, buried and filtered cards. Pass `horizon` in days and `new_per_day` targets to compare minimum study events. The estimate assumes clearing backlog with no repeats, daily limits, future rescheduling or additional learning steps. It is not an FSRS simulator or a prediction of mastery.

On errors such as `STALE_SELECTION`, reselect. For `COUNT_MISMATCH`, review a new preview. For `NATIVE_REQUIRED`, check the interpreter. On `UNCERTAIN`, review history and backups before proceeding.
