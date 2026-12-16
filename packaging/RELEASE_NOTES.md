# Anki Agent 1.6.1

## Anki Agent Desktop

- Fixed blank Tutor messages for questions, streaming responses and saved chats.
- Move and Undo now use Anki’s own runtime. **Sync and quit Anki first.** Anki Agent verifies a collection backup before each change and checks the result afterward.
- Mac builds now check that the launcher and Settings menu load before the installer is distributed.

## Anki Agent MCP

**Local native collections now allow edits by default.** This includes existing STDIO connections without an access flag. To keep read-only access, add `--read-only` and remove any `--enable-edits` flag before restarting. HTTP and text exports stay read-only.

Review each preview before approving a change or undo. Keep client approval prompts enabled. The installer checks the connection without editing cards.

For a new installation, use the full repository. Run `python3 install_mcp.py --claude` for Claude Code, `--antigravity` for Antigravity or `--codex` for Codex. See the [setup guide](https://github.com/ajy25/anki-agent/blob/v1.6.1/docs/MCP.md#quick-start) for other clients. Existing users can update their checkout, reconnect and verify `collection_status`.

## Apple silicon Mac preview

The desktop app and MCP server install separately. For the Mac app, quit the previous copy, open the DMG under Assets and drag Anki Agent into Applications. The ZIP is an alternative. Saved keys and preferences live outside the app. This Apple silicon preview uses an ad-hoc signature and is not notarized by Apple. See the [first-open instructions](https://github.com/ajy25/anki-agent/blob/v1.6.1/docs/MAC_SETUP.md).

[Changelog](https://github.com/ajy25/anki-agent/blob/v1.6.1/CHANGELOG.md) · [Search guide](https://github.com/ajy25/anki-agent/blob/v1.6.1/docs/SEARCH.md)

Contributors include Andrew Yang, Saajan Patel and Kevin Zhang.
