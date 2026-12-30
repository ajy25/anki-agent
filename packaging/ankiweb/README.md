# AnkiWeb submission for Anki Agent 1.8.0

Published on December 30, 2026 as [Anki Agent - Live MCP and Ambient AI Tutor](https://ankiweb.net/shared/info/1115347001). The install code is **1115347001**. Sign in with the owner account and [update this listing](https://ankiweb.net/shared/upload?id=1115347001) for future releases so existing users receive updates.

## Form values

| Field | Value |
| --- | --- |
| Title | Anki Agent - Live MCP and Ambient AI Tutor |
| Tags | ankiagent mcp ai tutor reviewer |
| Support page | https://github.com/ajy25/anki-agent/issues |
| Description | Paste the contents of [description.txt](description.txt), including the simple HTML tags. Check links and line breaks in the preview. |
| Branch | One upload for both Live and Ambient, version 1.8.0 |
| File | `dist/ankiweb/AnkiAgent-1.8.0.ankiaddon` (built locally) |
| Minimum Anki version | 25.09.4 (250904 in the manifest) |
| Tested Anki version | 25.09.4 on macOS with a disposable test environment |
| License | MIT, with the copyright notice inside the archive |
| Project | https://github.com/ajy25/anki-agent |

The Anki version range is 25.09.4 to 25.09.4 for this upload. A positive upper value records the tested version and allows newer Anki releases. Use space-separated tags.

## What to verify before saving

- Check [AnkiWeb's terms](https://ankiweb.net/account/terms) under Sharing Add-ons. The code must use AGPLv3 or a compatible license. This upload includes the project's original [MIT notice](../../LICENSE) and readable Python source.
- Follow the [packaging guide](https://docs.ankiweb.net/addons/sharing). Upload only the .ankiaddon. Its root contains six Python files including __init__.py, the manifest and the license. It contains no outer folder, caches, credentials, personal cards, AnkiBench, model or desktop binaries.
- Verify the two demo links, support page and companion requirements. Live requires desktop Anki on macOS or Linux. The Ambient companion is a separate Apple silicon Mac preview and can incur OpenRouter costs.
- Existing file installs should skip the AnkiWeb install. AnkiWeb uses a numeric folder. The manifest marks the old file install as conflicting. Desktop 1.8.0 can report that disabled copy even when the new one is running. If switching channels, identify and remove only the old Anki Agent file install in Tools → Add-ons before switching, then restart Anki.

## Local verification and future updates

Run from the repository root. Use a fresh output path for each build. The builder refuses to overwrite an existing file. The checker uses the existing Anki Python runtime with an isolated temporary home, the published numeric ID and the real add-on manager. It does not start the normal user profile.

```sh
mkdir -p dist/ankiweb
python3 -m ankiagent.addon_package --ankiweb "dist/ankiweb/AnkiAgent-$(cat VERSION).ankiaddon"
python3 -m unittest discover -s tests -p 'test_ankiweb.py'
"$HOME/Library/Application Support/AnkiProgramFiles/.venv/bin/python" -I -B packaging/check_ankiweb.py "dist/ankiweb/AnkiAgent-$(cat VERSION).ankiaddon"
```

Anki 26.11 [source](https://github.com/ankitects/anki/tree/26.11/qt) still defines the relevant reviewer hooks and Qt local server. This was a source check only. Before advertising that version, repeat the installer check and the Live tests on 26.11. For a manual smoke test use a fresh, unsynced profile and synthetic cards. Confirm one Tools → Anki Agent Live item, Live off by default, connection when enabled, answer visibility only after a flip through get_current_card, and disconnection after disabling. Avoid paid calls.

After updating, check the public page and test a download by code in a clean profile. Use **Check for Updates** in Anki for AnkiWeb copies.
