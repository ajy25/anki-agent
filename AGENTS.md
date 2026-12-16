# Installing Anki Agent MCP for a user

When asked to install or connect MCP, follow [the assistant setup guide](docs/MCP.md#setup-instructions-for-an-assistant).

- Use a complete checkout in a permanent location. Never fetch separate Python scripts or install packages into Anki’s environment.
- Run `python3 install_mcp.py` from the repository root with the requested client option. Use `--claude` for Claude Code, `--antigravity` for Antigravity or `--codex` for Codex. Without a client option the installer prints the verified local configuration.
- Preserve existing client entries and explicit permission choices. Local native access allows guarded writes by default. Add `--read-only` if requested.
- Verify with `collection_status` after reconnecting. Report the deck scope, note count and write access. Never apply a collection change to test the installation.
