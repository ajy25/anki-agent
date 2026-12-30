# Install Anki Agent Desktop for a user

[Manual Mac setup](MAC_SETUP.md) · [Desktop pricing](PRICING.md) · [MCP setup](MCP.md#setup-instructions-for-an-assistant)

Use this guide when the user wants the **standalone Mac app**. If they want to search Anki inside their existing assistant, use the MCP guide. If the request is ambiguous, ask which experience they want. Install both only if requested.

## Prompt for the user to copy

```text
Install Anki Agent Desktop on my Mac using https://github.com/ajy25/anki-agent/blob/main/docs/DESKTOP_INSTALL.md
Ask where to install it, then run install_desktop.py with --destination for that folder.
Verify the download and preserve my settings, cards and MCP configuration.
Let me enter my OpenRouter key in Setup. Ask before adding Ambient Tutor or enabling semantic search.
For Ambient, reuse the existing add-on or guide me through Get Add-ons → 1115347001 and restart Anki.
Check the installed version and local deck access without paid requests or showing card text.
```

## 1. Check the Mac and the existing installation

- Work on the user's Mac. Confirm Apple silicon in **About This Mac** or with `sysctl -n hw.optional.arm64` (expect `1`). A translated terminal can report `x86_64`. If you only have a remote shell on a different machine, provide the [manual steps](MAC_SETUP.md) and describe what remains.
- Confirm that Anki has been opened on this Mac and that the user has synced the intended profile. Leave account sign-in, import and sync conflict decisions to the user. You can install the app before a collection is ready.
- Look for `Anki Agent.app` in `/Applications`, `~/Applications`, `~/Desktop` and any location the user mentioned. Check its version with the `plutil` command below. Ask where to install unless the user already chose a location. Offer **Applications for just you** (`~/Applications`), **Applications for all users** (`/Applications`), **Desktop** or another folder. For upgrades, suggest the existing location. Resolve multiple copies, local builds or possible downgrades with the user. Two previews can share the same version number. For an approved upgrade, use `--replace` with the intended package. The installer checks the executable and signed resources, verifies and skips an identical build, and keeps a backup when replacing a different build.
- Leave `~/Library/Application Support/Anki Agent/` intact. It holds private keys, settings, history, indexes and collection backups. Never print or request the contents of `.env`. Leave Anki's Python environment, collection files and MCP client configuration alone. Desktop does not need a checkout or `install_mcp.py`.

## 2. Install from Terminal

Use [install_desktop.py](../install_desktop.py) with Python 3.9 or later on the user's Mac. The script works by itself. It requires no Python packages, Anki add-on or MCP installation. If you have the source checkout, run this command from its root with the chosen **parent folder**.

```sh
python3 install_desktop.py --destination "$HOME/Applications"
```

Without a checkout, download the [standalone installer](https://raw.githubusercontent.com/ajy25/anki-agent/main/install_desktop.py) from the project's official repository. The following command saves the installer to a temporary file and runs it. Substitute the chosen folder before running it.

```sh
(installer="$(mktemp)" && trap 'rm -f "$installer"' EXIT && /usr/bin/curl -qfsSL --proto '=https' https://raw.githubusercontent.com/ajy25/anki-agent/main/install_desktop.py -o "$installer" && python3 -I "$installer" --destination "$HOME/Applications")
```

- Omit `--destination` in an interactive terminal to choose a folder at the prompt. An assistant running noninteractively should ask first and supply the folder. Use `--destination "$HOME/Desktop"` for the Desktop. If a folder needs administrator approval, let the user authorize it or choose a different folder.
- The installer selects the highest published Mac version with a matching ZIP and manifest, including previews. Add `--version 1.8.0` to require that exact version once published. For a trusted local build use `--archive "/path/to/Anki-Agent-1.8.0-macOS-arm64-preview.zip"` with its matching JSON file beside it. This avoids GitHub entirely.
- For an approved upgrade, have the user finish active work and quit Anki Agent with **Command-Q**. Use the same folder and append `--replace`. A fresh install never replaces an existing copy by default. The installer refuses downgrades, prints a rollback path and restores the previous app if verification fails after replacement. After verification, it keeps the latest rollback and prunes older, inactive backups it can verify in that folder. It leaves manual copies and collection backups alone.
- The installer verifies the manifest, ZIP size and SHA-256, bundle identifier, version and signature. It checks Gatekeeper for notarized builds. An ad hoc preview signature does not establish publisher identity. Stop if verification fails. Leave the app closed until the user is ready, since an existing automatic indexing preference may cause paid updates on launch.
- On success, record the verified location, version and signing status. Continue with [first launch](#4-help-with-first-launch). If Python or the GitHub API is unavailable, follow the manual process below.

## Manual download and verification

Open the [official GitHub releases](https://github.com/ajy25/anki-agent/releases). Use the requested version or the newest published Mac build compatible with the user's requirements. Check public prereleases for previews. The repository version can be newer than the public installer. If a specific release is missing, tell the user before substituting another build.

Download the **app ZIP** and matching **JSON manifest** from the same release. For tag `vX.Y.Z` the preview files are `Anki-Agent-X.Y.Z-macOS-arm64-preview.zip` and `Anki-Agent-X.Y.Z-macOS-arm64-preview.json`. A notarized build omits `-preview`. Skip GitHub's source archives. The [manual guide](MAC_SETUP.md#2-install-anki-agent) also covers the DMG.

Set `archive` to the absolute path of the downloaded app ZIP. Run these checks on the Mac before extracting it.

```sh
manifest="${archive%.zip}.json"
/usr/bin/plutil -p "$manifest"
/usr/bin/basename "$archive"
/usr/bin/stat -f%z "$archive"
/usr/bin/shasum -a 256 "$archive"
```

Match the tag to `version`, check `architecture` is `arm64` and `smoke_test.ok` is true. Under `files`, find the **exact ZIP filename** and compare both `bytes` and `sha256` to the output. Record `notarized`. A manifest with `local_preview` set to `true` belongs only to an explicitly selected local archive. Stop on a missing or mismatched value. The manifest checks download integrity. A preview's ad hoc signature does not establish publisher identity, so use only the official release or a local build the user explicitly selected.

Extract to a fresh directory. Run the checks below again on the installed copy by setting `app` to its final path.

```sh
stage="$(mktemp -d)" || exit 1
/usr/bin/ditto -x -k "$archive" "$stage" || exit 1
app="$stage/Anki Agent.app"
/usr/bin/codesign --verify --deep --strict "$app"
/usr/bin/plutil -extract CFBundleIdentifier raw -o - "$app/Contents/Info.plist"
/usr/bin/plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist"
```

Require successful signature verification, identifier `org.ankiagent.desktop` and the matching version. For a notarized build, also check `spctl --assess --type execute --verbose "$app"`. If verification fails, stop and leave the existing app in place.

## 3. Manual installation or upgrade

1. Use the location the user chose. Let the user handle macOS authorization directly.
2. For upgrades, have the user finish any active chat or indexing work and quit **Anki Agent** with **Command-Q**. Keep the existing bundle as a separate rollback copy outside the destination. Never merge app bundles.
3. Copy the entire verified app to the empty destination with Finder or `/usr/bin/ditto "$app" "$destination"` where `destination` includes `Anki Agent.app`. Recheck the installed signature, identifier and version. Restore the old copy if replacement fails. Keep the backup until the upgrade works.
4. Before opening an existing installation, check whether the user previously enabled automatic semantic updates. Opening the app or refreshing the deck can submit new or changed notes for paid embedding. If verification must be free and this is uncertain, verify the bundle offline and leave online launch to the user.
5. Open the installed copy. If macOS cannot verify the developer of a trusted preview, let the user decide whether to use [Privacy & Security → Open Anyway](https://support.apple.com/en-us/102445). Never remove quarantine or disable Gatekeeper. Stop on a damaged-app or malware warning.

## 4. Help with first launch

Open the installed copy when the user is ready. For trusted previews blocked by macOS, follow the [first-open steps](MAC_SETUP.md#if-macos-blocks-the-first-open). These labels apply to Desktop 1.8.0. For older releases, use the controls available in the installed version.

- Have the user enter their [OpenRouter key](https://openrouter.ai/settings/keys) **directly in Setup**, outside chat and screenshots. Leave an existing key blank to keep it. **Test** checks the credential without sending cards or consuming model credits. Users migrating from Groq need an OpenRouter key.
- Keep the user's profile and deck selection. Ask if unclear. A parent deck includes subdecks. Select **All decks in this profile** only if intended. Click **Save & open deck** and let local preparation finish.
- On a fresh install, leave both optional features off unless requested. Preserve existing preferences on upgrades. The two options are independent.

| User choice | What to do |
| --- | --- |
| Search and Tutor | Skip both extras. Regular use needs no add-on. |
| [Semantic search](MAC_SETUP.md#semantic-search) | **Set up semantic search** opens a local estimate. Show the scope, price, time and **Update automatically** setting. **Build index** sends note fronts and backs to OpenRouter for paid embedding. Only build with the user's approval. Otherwise choose **Skip for now**. |
| [Ambient Tutor](MAC_SETUP.md#review-with-ambient-tutor) | Reuse the existing add-on. For a new install, choose **Tools → Add-ons → Get Add-ons** in Anki and paste [**1115347001**](https://ankiweb.net/shared/info/1115347001). The bundled **Tutor → Ambient → Install in Anki…** is an alternative. Use one method. Let the user confirm and restart Anki. Verify **Connected to Anki**. Explain that **Prepare one card ahead** defaults on and predictions may cost credits even if skipped. Preserve the user's preference and leave **Start Ambient** to them. |

## 5. Verify and report

Open **Search** and check the selected deck and note count. If a search is needed, use a local keyword with **Include similar notes**, **AI assist** and **Deep search** off. Keep card content private. Do not test Tutor, trigger an index build, start a review session or move cards as an installation check.

Report the installed path, version, preview or notarization status, verified deck scope and note count, and the state of each optional feature. Distinguish completed checks from pending steps such as user approval, key entry or sync. Never include keys, card text or private screenshots.
