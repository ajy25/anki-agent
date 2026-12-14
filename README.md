# Anki Agent

[![CI](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml)

Search your Anki notes, ask a tutor that cites your cards, or connect your collection to an assistant through MCP.

| How you want to study | Start here |
| --- | --- |
| Find cards and ask follow-up questions in a Mac window | [Get the Apple silicon preview](https://ajy25.github.io/anki-agent/#download) · [Mac setup](docs/MAC_SETUP.md) |
| Search by tag, check maturity or review a block of IDs in your own chat | [Ask your assistant to install it](#install-with-an-assistant) · [Manual setup](#install-the-mcp-server) |

[Watch the demo](https://ajy25.github.io/anki-agent/#demo) · [Search guide](docs/SEARCH.md) · [Changelog](CHANGELOG.md)

## Install with an assistant

Sync Anki on this computer, then give [this repository](https://github.com/ajy25/anki-agent) to **ChatGPT Work, Claude Code, or another assistant with local terminal access**. Copy this whole message into your chat.

```text
Install Anki Agent from https://github.com/ajy25/anki-agent
Follow docs/MCP.md to connect this assistant to my local Anki collection.
Use read-only mode. Ask which profile or deck to use if unclear.
Verify the connection and report the note count without showing card text.
```

The assistant needs a client that supports local MCP servers. If it cannot run commands or change settings, ask it for the exact steps for your computer. You can leave Anki closed. This option needs no Mac app, AnkiConnect, or separate API key.

**After setup**, reconnect or open a new chat and ask “How many mature cards do I have, excluding suspended cards?” Your assistant can see any notes or images it requests, even in read-only mode.

### Setup instructions for the assistant

1. Read the [MCP guide](docs/MCP.md). Reuse an existing checkout or clone the repo into a folder the user will keep. Check for an existing connection before registering another one.
2. Use `python3 install_mcp.py --codex` for a Codex CLI client. For Claude Code, run `python3 install_mcp.py` and pass only the generated `mcpServers.ankiagent` object as JSON to `claude mcp add-json ankiagent` in the intended workspace. For other clients, use the generated command and arguments in their local STDIO settings. Preserve other servers and keep local paths private.
3. Check the installer’s verified tool count, deck scope and note count. After reconnecting, call `collection_status` from the client. If a restart or manual setup is still needed, tell the user what remains.

## Get started with the Mac app

You need **Anki on your Mac**, a synced deck, an internet connection, and an API key from **[Groq](https://console.groq.com/keys)** or **[OpenRouter](https://openrouter.ai/settings/keys)**. An API key connects the app to an AI service using your own account.

1. **Install Anki Agent.** Download the `.dmg` from [Releases](https://github.com/ajy25/anki-agent/releases), open it, and drag **Anki Agent** into **Applications**. The Mac download supports Apple silicon.
2. **Connect an AI service.** In Setup, paste a key into **Groq API key**, **OpenRouter API key**, or both. Click the corresponding **Test key** button. You only need one key to start.
3. **Choose your cards.** Select your Anki profile and deck. Choosing a parent deck includes its subdecks.
4. **Save & open deck.** Leave the window open while the app prepares your cards.
5. **Choose a model and ask a question.** The **AI model** menu shows models from the services you have connected. With both keys saved, you can switch between Groq and OpenRouter directly in this menu.

[Check the current Mac download and version](https://ajy25.github.io/anki-agent/#download). Question IDs, card state filters, multi-selection and **Refresh deck** require 1.5.0 or later. In 1.5.0, Search and Tutor replace the previous three-tab layout. You can still preview manual moves and undo earlier changes from Search.

If macOS blocks the app or your deck is missing, follow the [Mac setup guide](docs/MAC_SETUP.md).

## Install the MCP server

**MCP 1.6.0** adds individual cloze selection, deck and preset previews, lecture coverage, native FSRS reports and image-rich APKG export. The [workflow guide](docs/MCP_WORKFLOWS.md) includes a three-branch routing example, a lecture deck and instructions for upgrading in place. These tools run in the local MCP server, separate from the Mac download.

Search your notes by numeric tag IDs or topic, inspect images, and check card
maturity from your assistant. Anki can stay closed. You only need a synced local
collection, Python 3.12+ (or Python 3 with [uv](https://docs.astral.sh/uv/)),
and a client that runs local MCP servers. No AnkiConnect, desktop Anki Agent
download, or model API key is required.

**For Codex with the CLI installed**, run these commands in Terminal. If you're
already in this repository, run only the last line.

```sh
git clone https://github.com/ajy25/anki-agent.git
cd anki-agent
python3 install_mcp.py --codex
```

**For other local clients**, run `python3 install_mcp.py` without `--codex` and
merge the printed JSON into your client's MCP settings.

Setup finds your profile, installs the server in a private environment, and
checks the connection. Confirm the note count and deck scope. Reconnect or open
a new session and ask **“How many mature Anki cards do I have, excluding suspended
cards?”**

You can also ask “How much did I review this week?” or “Preview sorting my
cards by topic tag and leave my priority deck alone.” The default server
is read-only. [Enable approved collection edits](docs/MCP.md#organize-cards-by-tag)
for confirmed changes, backups and undo. See the [MCP guide](docs/MCP.md)
for profile selection, upgrades and troubleshooting.

**Upgrading an existing MCP installation?** Keep your registration, update the same checkout and reconnect your client. Existing edit-enabled clients also gain card, field and preset operations. Confirm the scope and permissions with `collection_status` before editing. Ask it to discover numeric tag branches with `browse_tags(id_branches=true)`. ID lookups now use the exact `tag_prefix` from your collection.

## Study with your deck

In **1.5.0**, open **Search → Question IDs**, select a branch from your local tags and enter up to 100 numeric IDs. For a note tagged `Practice::SetA::123`, choose `Practice::SetA` and enter `123`. Use **Copy full block** to get one deduplicated Anki search. The desktop lookup works locally with any compatible tag hierarchy. No decks, questions or third-party mappings are included.

Use only material you have permission to process. The assistant and AI features can receive note content. Local keyword and ID searches make no model calls.

- **Search:** use keywords when you know a term. **AI assist** turns a description into a keyword-and-tag search. **Deep search** adds an AI review of short excerpts from the cards it finds, keeping those judged relevant. [See how the search options work](docs/SEARCH.md).
- **Tutor:** ask a question about your cards, then ask follow-up questions in the same conversation. Replies appear as they are generated. Click a citation such as **[1]** to inspect the supporting card.
- **Thinking:** expand this panel to see search activity and any reasoning text returned by the model. Availability varies by model.
- **Move to deck** lets you move cards for the checked notes or the displayed results. Only cards inside the source deck and its subdecks move. Choose the destination yourself, preview the cards and confirm. Open **Recent changes** in the same dialog to undo a move. This optional desktop feature requires Anki to be open with [AnkiConnect](https://ankiweb.net/shared/info/2055492159) installed.
- **Clear chat** starts a new Tutor conversation. Tutor settings let you choose whether to keep your chat between launches.
- **Adjust your experience:** change text size or tutor instructions in Tutor settings. Return to **Setup** to add or replace a key or choose another deck. Leave a saved key's field blank to keep it.

## Which search option should I use?

| Option | Example request | What it does |
| --- | --- | --- |
| Question IDs (1.5.0) | `123, 456` under `Practice::SetA` | Finds numeric tags under that exact branch and reports any missing IDs. |
| Keyword search — all options off | `sucralfate` | Matches words and tags locally, without an AI call. |
| AI assist | “Find cards about drugs that protect gastric ulcers.” | Explores deck tags and tries keywords, then returns cards matching the search it builds. |
| Deep search | “Gastric ulcer treatments that protect the mucosa rather than suppress acid.” | Finds possible matches, screens short card excerpts for relevance, and gives a reason for each card kept. |

Deep search uses more AI calls and may take longer. It asks you to narrow searches with more than 120 candidates and reviews at most 400 candidates per search. It does not scan every full card in the deck. [Read the search guide](docs/SEARCH.md) for the steps, examples, and how to interpret results.

## Models and pricing

We recommend **GPT-6 Luna on OpenRouter** or **GPT-OSS 120B on Groq** for low-cost everyday studying. Luna has the lowest listed token prices; GPT-OSS 120B combines low prices with Groq’s fast inference. Both offer fast, streaming replies for quick back-and-forth studying and are defaults for their respective services.

Anki Agent is free, and the recommended models can cost fractions of a cent for modest requests. For example, **10,000 input tokens plus 1,000 output tokens in total** cost about **$0.0015 (0.15¢) with Luna** or **$0.0021 (0.21¢) with GPT-OSS 120B**. These are illustrative token totals, not measured costs per question.

| Model | Service | Input / 1M tokens | Output / 1M tokens |
| --- | --- | ---: | ---: |
| [GPT-6 Luna](https://openrouter.ai/openai/gpt-6-luna) **Recommended** | OpenRouter | $0.10 | $0.50 |
| [GPT-OSS 120B](https://console.groq.com/docs/model/openai/gpt-oss-120b) **Recommended** | Groq | $0.15 | $0.60 |
| [Qwen 3.8 27B](https://console.groq.com/docs/model/qwen/qwen3.8-27b) | Groq | $0.80 | $4.00 |
| [Gemini 3.8 Flash](https://openrouter.ai/google/gemini-3.8-flash) | OpenRouter | $1.50 | $7.50 |
| [Gemini 3.5 Flash Lite](https://openrouter.ai/google/gemini-3.5-flash-lite) | OpenRouter | $0.30 | $2.50 |

Prices are USD per **1 million tokens**, checked **November 13, 2026**, from the linked providers’ model pages. Input is text sent to the model; output includes generated answers and billable reasoning. The table uses standard list prices for uncached text. Routing, long-context rates, fees, and future price changes can affect your bill.

One study question can make several model calls. Longer chats, retries, and Deep search increase usage. Keyword search makes no AI calls. Check your provider dashboard for actual charges and set a spending limit that suits you.

Connect either service or both. The model dropdown shows only the models available through your saved keys. [Set up Anki Agent](docs/MAC_SETUP.md).

## Your cards and data

Searching and chatting with Tutor leave your deck unchanged. Desktop changes require a manual move or undo through AnkiConnect. AI requests send your question, conversation context, and relevant card text to the service for your selected model; OpenRouter forwards requests to its model providers. Check answers against the cited cards and your course materials.

API keys are saved in a local `.env` file in `~/Library/Application Support/Anki Agent/`, restricted to your Mac account. They are stored separately from the app and retained when you update it.

## Development acknowledgements

Developed with assistance from **Codex** and **Claude Code**. See [Contributors](CONTRIBUTORS.md) for the project contributors.

## Project information

- [MCP: search your collection from an AI assistant](docs/MCP.md)
- [Contributors](CONTRIBUTORS.md)
- [Mac setup and troubleshooting](docs/MAC_SETUP.md)
- [Search options and examples](docs/SEARCH.md)
- [Model comparison and pricing](#models-and-pricing)
- [Changelog](CHANGELOG.md)
- [Report a problem](https://github.com/ajy25/anki-agent/issues)
- [Development instructions](docs/DEVELOPMENT.md)
- [Automated checks and releases](docs/CI_CD.md)
- [Mac packaging](packaging/README.md)
- [Website maintenance](docs/WEBSITE.md)
