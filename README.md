# Anki Agent

Anki Agent offers **two independent products**. Sync Anki on your computer, then install either one or use both.

| Product | Where you study | Get started |
| --- | --- | --- |
| **Anki Agent MCP** | In your own AI assistant. Search cards, check progress and build decks from lecture notes. | [Install with an assistant](#install-with-an-assistant) |
| **Anki Agent Desktop** | In a Mac app. Browse search results and ask a tutor that cites your cards. | [Download for Mac](https://ajy25.github.io/anki-agent/#download) |

## Anki Agent MCP

The local Model Context Protocol (MCP) server connects your assistant to Anki. It works with Anki closed. You don’t need Anki Agent Desktop, AnkiConnect or a separate model API key.

### Install with an assistant

Give [this GitHub link](https://github.com/ajy25/anki-agent) and the following message to **ChatGPT Work, Claude Code** or another assistant that can run local commands and connect to MCP servers.

```text
Install Anki Agent MCP from https://github.com/ajy25/anki-agent
Follow docs/MCP.md to connect this assistant to my local Anki collection.
Use read-only mode. Ask which profile or deck to use if unclear.
Verify the connection and report the note count without showing card text.
```

Reconnect your assistant and ask **“How many mature cards do I have, excluding suspended cards?”**

Your assistant can see the notes and images it requests. Collection edits require separate setup, a preview and approval. If you already enabled edits, check the expanded permissions in the [1.6.0 upgrade guide](docs/MCP_WORKFLOWS.md#upgrade-without-replacing-your-settings).

[Manual setup](docs/MCP.md#quick-start) · [Example workflows](docs/MCP_WORKFLOWS.md) · [Profile and deck selection](docs/MCP.md#choose-a-profile-or-deck)

## Anki Agent Desktop

Use **Search** to find cards by keyword, tag or question ID. Ask **Tutor** a question, then click a citation to read the supporting card. The app runs independently of MCP.

1. [Download the Apple silicon Mac preview](https://ajy25.github.io/anki-agent/#download). Open the `.dmg` and drag Anki Agent into Applications.
2. In **Setup**, add and test a [Groq](https://console.groq.com/keys) or [OpenRouter](https://openrouter.ai/settings/keys) API key.
3. Choose your Anki profile and deck, then click **Save & open deck**.

Keyword and ID searches stay local. Tutor and AI search can send questions and card text to your provider. Moving cards and undoing moves require [AnkiConnect](https://ankiweb.net/shared/info/2055492159).

[Watch the demo](https://ajy25.github.io/anki-agent/#demo) · [Mac setup and troubleshooting](docs/MAC_SETUP.md) · [Search guide](docs/SEARCH.md) · [Models and pricing](https://ajy25.github.io/anki-agent/#pricing)

## Project

[Changelog](CHANGELOG.md) · [Report a problem](https://github.com/ajy25/anki-agent/issues) · [Development](docs/DEVELOPMENT.md) · [CI and releases](docs/CI_CD.md) · [Mac packaging](packaging/README.md) · [Website](docs/WEBSITE.md)

Developed by [our contributors](CONTRIBUTORS.md) with assistance from Codex and Claude Code.

[![CI](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml)
