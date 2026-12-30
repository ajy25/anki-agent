# Anki Agent 1.8.0

## Optional Live review

Use **Tutor → Live** to follow the current card, reveal the answer, choose a grade, flag the card, undo the last eligible grade or open the card in Anki's Browser. Approved changes can run while Anki stays open. The existing closed-Anki workflow still works without the add-on.

## Organize decks

MCP can [rename up to 500 decks](https://github.com/ajy25/anki-agent/blob/v1.8.0/docs/MCP_WORKFLOWS.md#rename-multiple-decks) in a single preview and undo the batch together. MCP and Desktop can move cards across presets while preserving due dates, intervals, flags and review history. Undo checks recorded deck IDs to avoid moving cards into a replacement deck with the same name.

Desktop also checks that a cached index belongs to the selected profile and deck before using it offline.

## Enable Live

Install or update the shared add-on from **Tutor → Ambient** and restart Anki. In Anki choose **Tools → Anki Agent Live** once. Each profile remembers the setting until you uncheck it. You can leave Ambient off. For a local MCP client, add `--live` to the existing server arguments and reconnect. Read-only connections get four additional read tools. See the [Live guide](https://github.com/ajy25/anki-agent/blob/v1.8.0/docs/LIVE.md) for standalone add-on installation and permissions.

Pause reviews before previewing and applying a batch. Close the Browser and note editors before applying. Approve the specific preview as usual. If the connection drops during an edit, check change history before trying again.

## Install or upgrade

Quit Anki Agent before replacing the app. Your existing settings and indexes carry over. This Apple silicon preview uses an ad-hoc signature and lacks Apple notarization.

[Mac setup](https://github.com/ajy25/anki-agent/blob/v1.8.0/docs/MAC_SETUP.md) · [Terminal installation](https://github.com/ajy25/anki-agent/blob/v1.8.0/docs/DESKTOP_INSTALL.md) · [Changelog](https://github.com/ajy25/anki-agent/blob/v1.8.0/CHANGELOG.md)
