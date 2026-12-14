# Anki Agent 1.6.0

This update expands the local MCP server for working with Anki from an assistant.

- Select individual clozes, reuse a card list across tools and resolve overlapping tag rules before moving cards.
- Preview changes to flags, suspension, fields, tags, deck names and preset assignments.
- Build lecture decks with embedded images and test them in isolation. Update generated notes by stable external ID.
- Check lecture coverage, possible duplicates, first-attempt retention, due counts and Anki’s FSRS estimates.

## Upgrade the MCP server

Keep your existing configuration, update the source in place and reconnect your client. Existing edit-enabled connections gain new write tools. Keep approval prompts enabled and review each preview. For collection reads only, omit `--enable-edits`. The [MCP workflow guide](https://github.com/ajy25/anki-agent/blob/main/docs/MCP_WORKFLOWS.md) covers setup, usage, limitations and recovery.

## Apple silicon Mac preview

The desktop app and MCP server install separately. For the Mac app, quit the previous copy, open the DMG under Assets and drag Anki Agent into Applications. The ZIP is an alternative. Saved keys and preferences live outside the app. This Apple silicon preview uses an ad-hoc signature and is not notarized by Apple. See the [first-open instructions](https://github.com/ajy25/anki-agent/blob/main/docs/MAC_SETUP.md).

[Changelog](https://github.com/ajy25/anki-agent/blob/main/CHANGELOG.md) · [Search guide](https://github.com/ajy25/anki-agent/blob/main/docs/SEARCH.md)

Contributors include Andrew Yang, Saajan Patel and Kevin Zhang.
