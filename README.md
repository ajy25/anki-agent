# Anki Agent

Anki Agent offers **two independent products**. Sync Anki on your computer, then install either one or use both.

| Product | Where you study | Get started |
| --- | --- | --- |
| **Anki Agent MCP** | In your own AI assistant. Search cards, check progress and build decks from lecture notes. | [Install with an assistant](#install-with-an-assistant) |
| **Anki Agent Desktop** | In a Mac app. Browse search results and ask a tutor that cites your cards. | [Download for Mac](https://ajy25.github.io/anki-agent/#download) |

https://github.com/user-attachments/assets/367494e2-0ae3-4fb4-9343-569ca17b3f0e

[Watch the 30-second demo with captions](https://ajy25.github.io/anki-agent/#demo)

## Anki Agent MCP

The local Model Context Protocol (MCP) server connects your assistant to Anki. It works with Anki closed. You don’t need Anki Agent Desktop or a separate model API key.

### Install with an assistant

Give [this GitHub link](https://github.com/ajy25/anki-agent) and the following message to **ChatGPT Work, Claude Code, Antigravity** or another assistant that can run local commands and connect to MCP servers.

```text
Install Anki Agent MCP from https://github.com/ajy25/anki-agent
Follow docs/MCP.md#setup-instructions-for-an-assistant. Reuse or clone the full repo. Never download individual Python files.
Run install_mcp.py for this client with guarded writes enabled. Ask if the profile or deck is unclear.
Leave my cards unchanged. Verify collection_status and report the scope, note count and write access without showing card text.
```

Reconnect your assistant and ask **“How many mature cards do I have, excluding suspended cards?”**

Your assistant can see the notes and images it requests. **Local MCP installs can edit Anki by default.** Review each preview before approving a change. Quit Anki before applying it. For search and previews only, request `--read-only`.

[Manual setup](docs/MCP.md#quick-start) · [Example workflows](docs/MCP_WORKFLOWS.md) · [Profile and deck selection](docs/MCP.md#choose-a-profile-or-deck)

## Anki Agent Desktop

Use **Search** to find cards by keyword, tag or question ID. Ask **Tutor** a question, then click a citation to read the supporting card. The app runs independently of MCP.

1. [Download the Apple silicon Mac preview](https://ajy25.github.io/anki-agent/#download). Open the `.dmg` and drag Anki Agent into Applications.
2. In **Setup**, add and test a [Groq](https://console.groq.com/keys) or [OpenRouter](https://openrouter.ai/settings/keys) API key.
3. Choose your Anki profile and deck, then click **Save & open deck**.

Keyword and ID searches stay local. Tutor and AI search can send questions and card text to your provider. In Desktop 1.6.1 and later, finish syncing and quit Anki before moving cards or undoing a move. Desktop backs up your collection first.

[Mac setup and troubleshooting](docs/MAC_SETUP.md) · [Search guide](docs/SEARCH.md) · [Models and pricing](https://ajy25.github.io/anki-agent/#pricing)

## Project

[Changelog](CHANGELOG.md) · [Report a problem](https://github.com/ajy25/anki-agent/issues) · [Development](docs/DEVELOPMENT.md) · [CI and releases](docs/CI_CD.md) · [Mac packaging](packaging/README.md) · [Website](docs/WEBSITE.md)

Developed by [our contributors](CONTRIBUTORS.md) with assistance from Codex and Claude Code.

[![CI](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml)
