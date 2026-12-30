# Anki Agent | Anki MCP server and AI tutor for Mac

[Anki Agent](https://ajy25.github.io/anki-agent/) lets you search your Anki flashcards, check study progress and create decks from lecture notes. Connect ChatGPT Work, Claude Code or Codex to your collection with the local MCP server, or ask the Mac AI tutor a question and open the cards it cites.

Sync Anki on your computer, then install either product or use both.

| Product | Where you study | Get started |
| --- | --- | --- |
| **Anki Agent MCP** | In your own AI assistant. Search cards, check progress and build decks from lecture notes. | [Install with an assistant](#install-with-an-assistant) |
| **Anki Agent Desktop** | In a Mac app. Browse search results and ask a tutor that cites your cards. | [Download for Mac](https://ajy25.github.io/anki-agent/#download) · [Install with an assistant](#install-desktop-with-an-assistant) |

[How to connect an AI assistant to Anki](https://ajy25.github.io/anki-agent/anki-mcp-server.html) · [How to study with the Anki AI tutor](https://ajy25.github.io/anki-agent/anki-ai-tutor.html)

### Optional Anki add-on for Live and Ambient Tutor

In Anki 25.09.4 or later, choose **Tools → Add-ons → Get Add-ons**, paste [**1115347001**](https://ankiweb.net/shared/info/1115347001) and restart Anki. Already installed from a file? Keep that copy. Standard search and chat work without this add-on.

- **[Live](docs/LIVE.md)** on macOS or Linux lets your assistant see the current card on request. Configure Anki Agent MCP with `--live`, check **Tools → Anki Agent Live** in your profile and restart your assistant with Anki open.
- **[Ambient Tutor](docs/MAC_SETUP.md#review-with-ambient-tutor)** on Apple silicon Macs shows explanations after you flip. Open **Tutor → Ambient** in Anki Agent Desktop. You can leave Live off.

## Demos

| Anki Agent MCP · 60 seconds | Ambient Tutor · 40 seconds |
| --- | --- |
| https://github.com/user-attachments/assets/d3c23c4f-9130-49f9-baca-2dad30285db9 | https://github.com/user-attachments/assets/4b555214-17c3-474b-aa8a-1c3aaed72ecb |
| Compare progress, match lecture topics, add a card and organize missed questions. | Flip a card, compare similar drugs and open a citation to see the source card. |
| [Watch MCP with captions](https://ajy25.github.io/anki-agent/#demo) | [Watch Ambient Tutor with captions](https://ajy25.github.io/anki-agent/#ambient-demo) |

## Anki Agent MCP

The local Model Context Protocol (MCP) server connects your assistant to Anki. You can leave Anki closed and skip the add-on, Desktop app and extra API key.

### Why choose Anki Agent MCP?

Paste the IDs of questions you missed and ask **“Which ones already have cards? Show me what you’d move into my review deck.”** Your assistant can check exact tag matches first, then look for related notes by topic.

| Study task | **Anki Agent MCP** | [AnkiMCP Server add-on](https://ankiweb.net/shared/info/124672614) | [AnkiConnect](https://github.com/FooSoft/anki-connect#anki-connect) |
| --- | --- | --- | --- |
| Connect an assistant | **Local MCP, no add-on required** | MCP inside Anki, with an optional remote tunnel | HTTP API for apps and scripts |
| Search with Anki closed | **Yes, from your synced collection** | Requires Anki open | Requires Anki open |
| Find related cards | **Keyword, tag or optional semantic search** | Anki search syntax | Anki search syntax |
| Match missed questions | **Up to 100 tagged IDs, with gaps listed** | Search by tag | Search by tag |
| Move cards in bulk | **Preview, approve, back up and verify** | Direct move tool and Anki undo | Direct API call |
| Read the card on screen | **Live returns the answer only after you flip** | Answer hidden unless explicitly requested | Current card API |

Anki Agent can search and organize cards with Anki closed. [Live](docs/LIVE.md) requires Anki open and our optional add-on on macOS or Linux. The [AnkiMCP Server add-on](https://github.com/ankimcp/anki-mcp-server-addon#readme) (AnkiWeb 124672614) runs independently of AnkiConnect.

### Install with an assistant

Sync your profile and quit Anki. Paste this message into **ChatGPT Work, Claude Code, Antigravity** or another assistant that can run local commands and connect to MCP servers.

```text
Install Anki Agent MCP from https://github.com/ajy25/anki-agent
Follow docs/MCP.md#setup-instructions-for-an-assistant. Reuse or clone the full repo. Never download individual Python files.
Run install_mcp.py for this client with guarded writes enabled unless I already chose read-only. Ask if the profile or deck is unclear.
Offer Live so I can ask what card I'm on. If I opt in, use --live and walk me through Get Add-ons → 1115347001 and the client restart. Reuse an existing install. For a file install, give me the exact path instead.
Preview optional semantic search separately. Explain the cost and let me choose a local download, OpenRouter or skip.
Leave my cards unchanged. After reconnecting, verify collection_status and, for Live, get_reviewer_state. Report scope, note count and access without showing card text.
```

Choose [Live](docs/LIVE.md#enable-live-for-a-profile) on macOS or Linux to ask **“What card am I on?”** during review. Your assistant will walk you through installing the add-on and restarting your client. Standard MCP works with Anki closed and needs no add-on.

[Optional MCP vector search](docs/MCP.md#optional-vector-search) can find “myocardial infarction” when you ask about a “heart attack.” During setup, choose a local model download, paid OpenRouter embeddings or skip. The installer previews the cost and reuses unchanged notes on updates. Keyword, tag and question ID search work with every option.

Your assistant can see the notes and images it requests. **Local MCP installs can edit Anki by default.** Review each preview before approving a change. Quit Anki before applying it, or pause reviews with [Live](docs/LIVE.md) enabled. For search and previews only, request `--read-only`.

[Manual setup](docs/MCP.md#quick-start) · [Example workflows](docs/MCP_WORKFLOWS.md) · [Profile and deck selection](docs/MCP.md#choose-a-profile-or-deck)

## Anki Agent Desktop

Use **Search** to find cards by keyword, tag or question ID. Ask **Tutor** a question, then click a citation to read the supporting card. You need an Apple silicon Mac, a synced Anki profile and an [OpenRouter API key](https://openrouter.ai/settings/keys). Desktop runs independently of MCP.

### Install Desktop with an assistant

Sync Anki, then paste this into an assistant that can install apps on your Mac. Enter your key directly in the app. The assistant can [verify the download and upgrade an existing copy](docs/DESKTOP_INSTALL.md).

```text
Install Anki Agent Desktop on my Mac using https://github.com/ajy25/anki-agent/blob/main/docs/DESKTOP_INSTALL.md
Ask where to install it, then run install_desktop.py with --destination for that folder.
Verify the download and preserve my settings, cards and MCP configuration.
Let me enter my OpenRouter key in Setup. Ask before adding Ambient Tutor or enabling semantic search.
For Ambient, reuse the existing add-on or guide me through Get Add-ons → 1115347001 and restart Anki.
Check the installed version and local deck access without paid requests or showing card text.
```

### Install Desktop from Terminal

From the repository folder, run `python3 install_desktop.py` and choose where to install. To set the folder in one command, run `python3 install_desktop.py --destination "$HOME/Applications"`. The installer checks the latest published Mac build and leaves it closed. See [the standalone command and upgrade options](docs/DESKTOP_INSTALL.md#2-install-from-terminal) to install without a checkout, request a specific version or replace an existing copy.

### Install Desktop yourself

1. [Download the Mac preview](https://ajy25.github.io/anki-agent/#download). Open the `.dmg` and drag Anki Agent into Applications. For upgrades, quit the old copy first. Your settings carry over.
2. Open Anki Agent. In **Setup**, enter your OpenRouter key, choose your profile and deck, then click **Save & open deck**. A parent deck includes subdecks.
3. Try **Search** or ask **Tutor** your first question. Both work without an add-on or semantic index.

### Study with Desktop 1.8.0

Tutor searches your selected deck before every answer, including follow-ups. **GPT-6 Luna** is the default. Choose **DeepSeek V4.1 Flash 1214** or **Tencent Hy4.1 Flash** for a lower listed token price. The [Effort menu](docs/PRICING.md#reasoning-effort) remembers your choice for each model.

Choose **[OpenRouter Free Router](docs/PRICING.md#free-router)** for free chat with your OpenRouter key. It automatically selects a compatible model per request. Rate limits apply. Optional semantic indexing and query embeddings still use credits.

The first launch builds a local search index. After ordinary reviews, Desktop reuses it and updates the changed card records. After editing or syncing notes, reopen Desktop or choose **Search → Refresh deck**.

#### Optional features

You can add these features individually. Check the [download page](https://ajy25.github.io/anki-agent/#download) for the published version.

- **[Semantic search](docs/MAC_SETUP.md#semantic-search)** finds related notes even when the wording differs. **Set up semantic search** shows a local estimate. **Build index** sends the selected deck’s note fronts and backs to OpenRouter. Vectors stay on your Mac. By default, refreshing after a sync embeds only new or changed text.
- **[Live review](docs/LIVE.md)** lets you see the current card, flip, grade, flag and undo while Anki is open. Use the [shared add-on](#optional-anki-add-on-for-live-and-ambient-tutor). Enable **Tools → Anki Agent Live** once per Anki profile. Uncheck it to turn Live off. MCP users can add `--live` to a local server connection.
- **[Ambient Tutor](docs/MAC_SETUP.md#review-with-ambient-tutor)** reveals each explanation when you flip the matching card. With the [shared add-on](#optional-anki-add-on-for-live-and-ambient-tutor) connected, choose **Tutor → Ambient → Start Ambient** when you’re ready.

**Prepare one card ahead** is on by default in Ambient. As soon as a question appears, Tutor prepares that card and the likely next one in parallel. Clear the checkbox before starting to avoid requests for predicted cards, which can cost credits even if skipped.

After **Again**, Desktop can reuse the explanation and citations until **Good**, **Easy**, the next Anki study day or quitting Desktop. **Undo** can restore the last three explanations. You can [customize each mode’s instructions](docs/MAC_SETUP.md#customize-tutor-and-track-usage) separately.

Ambient searches the deck before each new explanation. It aims for about 150 words and can go longer to cover several drugs. **Pharmacology** covers each drug’s main indications, mechanism, adverse effects and precautions, even when the card tests just one detail. **Pathology** covers the disease, workup and treatment. **Tell them apart** compares similar concepts with a distinguishing clue and citation for each. The last line shows the reviewed note’s AnKing yield tier when tagged.

### What does Desktop cost?

The app is free. **GPT-6 Luna** standard pricing is **$0.10 per million input tokens, $0.01 per million cached input tokens and $0.50 per million output tokens**. One request with 10,000 uncached input and 1,000 billed output tokens costs about **$0.0015**. One card can use multiple requests. See [model rates, cache writes and indexing costs](docs/PRICING.md) for details and sources.

Desktop tracks estimated cost and tokens per chat and Ambient session. Keyword-only and question ID lookups stay local. Tutor and AI search can send questions and card excerpts to OpenRouter. To move cards or undo a move, pause reviews with Live enabled or sync and quit Anki first. Desktop backs up your collection before writing.

[Mac setup and troubleshooting](docs/MAC_SETUP.md) · [Search guide](docs/SEARCH.md) · [Models and pricing](docs/PRICING.md)

## Project

[Changelog](CHANGELOG.md) · [Report a problem](https://github.com/ajy25/anki-agent/issues) · [Development](docs/DEVELOPMENT.md) · [CI and releases](docs/CI_CD.md) · [Mac packaging](packaging/README.md) · [Website](docs/WEBSITE.md)

Developed by [our contributors](CONTRIBUTORS.md) with assistance from Codex and Claude Code.

[![CI](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml)
