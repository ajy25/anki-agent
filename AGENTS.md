# Installing Anki Agent for a user

For a standalone Mac app, follow Desktop below. For Anki tools inside an assistant, follow MCP. If the intended product is unclear, ask which one the user wants. Install both only when requested.

## Anki Agent Desktop

Follow the [Desktop installation guide for assistants](docs/DESKTOP_INSTALL.md) for first installs and upgrades.

- Ask for the install folder unless already specified. Check existing copies, then use `python3 install_desktop.py --destination "$HOME/Applications"` with the selected parent folder. Follow the [standalone command](docs/DESKTOP_INSTALL.md#2-install-from-terminal) if there is no checkout. Add `--replace` only for an approved upgrade of the intended copy.
- Verify Apple silicon compatibility and the official app archive against its release manifest. Check the signature, bundle ID and version before replacing an existing copy. Preserve settings and a rollback copy.
- Leave MCP configuration and Anki's environment alone. Have the user enter their OpenRouter key directly in Setup.
- Semantic search and the Ambient add-on are separate choices. Preserve existing preferences and get consent before enabling either. Do not trigger paid requests as a test.
- Verify the installed version and local deck scope and count without revealing card text or changing the collection. Report any pending user steps.

## Anki Agent MCP

When asked to install or connect MCP, follow [the assistant setup guide](docs/MCP.md#setup-instructions-for-an-assistant).

- Use a complete checkout in a permanent location. Never fetch separate Python scripts or install packages into Anki’s environment.
- Run `python3 install_mcp.py` from the repository root with the requested client option. Use `--claude` for Claude Code, `--antigravity` for Antigravity or `--codex` for Codex. Without a client option the installer prints the verified local configuration.
- Preserve existing client entries and explicit permission choices. Local native access allows guarded writes by default. Add `--read-only` if requested.
- During MCP setup or an index update only, run `python3 install_mcp.py --index preview` with the selected scope unless the user declined. Explain how [semantic search](docs/MCP.md#optional-vector-search) finds differently worded notes, report pending counts and the OpenRouter estimate, and offer local MiniLM, OpenRouter or skip. Respect an existing choice.
- With approval, run the installer with `--index local` for a model download or `--index openrouter` for paid embeddings of plain fronts, backs and future queries. Append `--index-plan PLAN` with the matching `local.plan` or `openrouter.plan` from the approved preview. Preview again if the scope or pending text changes. If needed, have the user enter the key privately via `python3 install_mcp.py --save-openrouter-key`. Never request secrets in chat. Use `--index skip` for standard search. Keep registration flags off an index-only update.
- Verify with `collection_status` after reconnecting. Report the deck scope, note count and write access. Never apply a collection change to test the installation.
