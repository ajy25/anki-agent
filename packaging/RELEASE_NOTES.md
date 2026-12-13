# Anki Agent 1.5.0 — Mac preview

Find the notes for a block of IDs, see what you have already studied, and copy a single search into Anki.

**Install on Apple silicon** — Download the `.dmg` under Assets, open it and drag **Anki Agent** into **Applications**. The app ZIP is an alternative. GitHub’s source archives contain code only. [First-open instructions](https://github.com/ajy25/anki-agent/blob/main/docs/MAC_SETUP.md)

## What’s new

- Choose **Question IDs** in Search to match numeric tags in a branch of your own collection. Copy an entire block as one Anki search.
- Filter by card state, check individual notes across pages and refresh the index after syncing. Search and Tutor now apply deck filters before limiting results.
- Search and Tutor are the two desktop tabs. We retired Organize. Manual moves stay within the selected source, with preview and undo available through AnkiConnect.
- The separate [MCP server](https://github.com/ajy25/anki-agent/blob/main/docs/MCP.md) now supports tag-based block statistics, maturity by topic and high-lapse cards. It requires no AnkiConnect. Reconnect after updating and use `tag_prefix` for ID lookups.

## Try it

If your notes have tags such as `Practice::SetA::123`, choose **Search → Question IDs**, select `Practice::SetA`, and enter `123`. Up to 100 IDs can be searched at once. The lookup uses your own tags and makes no model request.

## Updating from 1.4.0

Quit the old app, open the disk image or extract the ZIP, and drag Anki Agent into Applications. Replace the previous copy and reopen. Your saved keys and preferences live outside the app bundle.

## Mac compatibility

Apple silicon only. The local preview passed packaged headless checks on macOS 26.6.2. It has an ad-hoc signature and has not been notarized by Apple. See the [Mac setup guide](https://github.com/ajy25/anki-agent/blob/main/docs/MAC_SETUP.md) for first-open instructions.

[Setup guide](https://github.com/ajy25/anki-agent/blob/main/docs/MAC_SETUP.md) · [Search guide](https://github.com/ajy25/anki-agent/blob/main/docs/SEARCH.md) · [Full changelog](https://github.com/ajy25/anki-agent/blob/main/CHANGELOG.md)

Contributors: Andrew Yang, Saajan Patel, and Kevin Zhang.
