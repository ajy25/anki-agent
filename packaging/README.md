# Build and publish Mac downloads

This page is for maintainers. For installation, see [Mac setup](../docs/MAC_SETUP.md) or [Desktop installation for assistants](../docs/DESKTOP_INSTALL.md).

For the shared Live and Ambient add-on, use the [AnkiWeb build and submission checklist](ankiweb/README.md).

## Release preparation

The source version is **1.8.0**. The [download page](https://ajy25.github.io/anki-agent/#download) shows the latest published installer. A draft leaves that link unchanged.

Use [Mac release draft](../docs/CI_CD.md#prepare-a-release) on `main` with the version from `VERSION` prefixed by `v`. The workflow builds from the selected commit with pinned packages. Keep locally built previews separate. The Apple silicon preview has an ad-hoc signature and lacks Apple notarization.

Before publishing, verify the draft contains the matching DMG, ZIP and manifest. Test the [command-line installer](../docs/DESKTOP_INSTALL.md#2-install-from-terminal) with `--archive` and follow the [manual verification steps](../docs/DESKTOP_INSTALL.md#manual-download-and-verification) on the app ZIP. Check the [release notes](RELEASE_NOTES.md) and [model rates](../docs/PRICING.md), then try a fresh DMG install using the [Mac setup guide](../docs/MAC_SETUP.md). Check first-open prompts, profile selection, saved settings and a cited response. Test OpenRouter setup with a new key and a previously saved key. Confirm that skipping semantic search makes no embedding requests. Check the estimate, incremental indexing, and deletion with a disposable deck. Check local numeric tag lookup with a sample collection. Verify that the three fixed models offer their supported effort levels, that OpenRouter Free Router shows Auto and zero chat cost, that follow-ups search the selected deck and that the yield line matches an exact tag on the test note. Record the macOS version and chip tested.

Check both first-run paths with a test profile. Leave **Set up Ambient Tutor next** unchecked and verify Search and Tutor work without an add-on or an installation prompt. Then choose **Tutor → Ambient**. Verify that **Not now** returns to Tutor. Install through Anki, restart Anki, and check that **Connected to Anki** appears automatically. After **Start Ambient**, verify that the first explanation stays hidden until you flip the matching card. Repeat with the checkbox selected during a fresh setup and verify the app opens the guide without starting a session.

Also test an upgrade from the previous release with a saved key, profile and deck. Verify the version and local search without starting a paid session. Check the toolbar resets for a new chat and a new Ambient session using a test account.

For an Ambient upgrade, check the prompt to update the add-on to 1.8.0. With a test profile and mocked replies, confirm that showing a question starts work on at most one future card. Each reply should stay hidden until its own flip. Turn off **Prepare one card ahead** and verify that the preference survives a restart. Check that **Again** reuses a completed explanation and **Good** clears it.

On a disposable Anki profile, run the [Live checks](../docs/LIVE.md) with the actual Anki GUI. Verify that Live starts off, follows the current side, refuses a stale grade, supports grade undo, filters Browser selection and applies a previewed move. Close the profile and check the session disappears. Verify a second profile starts off. Reopen the first profile and verify a fresh session starts automatically. Uncheck Live, restart Anki, confirm Live stays off and repeat a move with Anki closed. Confirm read-only MCP never exposes controls.

After publishing, refresh the [website](../docs/WEBSITE.md) and check the public download while signed out.

`dist/` is ignored by Git. Pushing the source code does **not** upload an installer. Attach the matching DMG, app ZIP and JSON manifest to the same release. Keep keys, `.env`, collections and personal settings out of Git. A public download contains the app, not the maintainer's cards or credentials. Each recipient supplies their own key and deck.

## Build a standalone preview

Build on a Mac of the target architecture with Python 3.12:

```sh
python3 -m venv .venv-build
source .venv-build/bin/activate
python -m pip install -r packaging/requirements-macos.txt
python packaging/build_macos.py
```

On a host that cannot attach a disk image, add `--unmounted` to the build command. Use a fresh directory with `--output-dir` for each local preview.

When a pinned version is unavailable, an existing build environment can produce a local-only preview. Leave both signing environment variables unset and keep the release pins unchanged.

```sh
python packaging/build_macos.py --local-preview --unmounted --output-dir dist/local
python packaging/release_checks.py --artifacts dist/local --allow-local-preview
```

The manifest records installed versions and differences from the pins. These builds require an explicit `--archive` and cannot pass release validation. The default build requires every pinned version.

The output is a standalone `Anki Agent.app` inside a drag-to-Applications DMG, a ZIP of the app, and a JSON manifest containing the architecture, SHA-256 checksums, notarization status, and smoke-test results. Python, native WebKit support, UI assets, and inference dependencies are included. Anki collections, caches, `.env`, settings, and API keys are excluded.

Build the Apple silicon app on an arm64 Mac; do not rename it as universal. Both CI and the manual **Build Mac downloads** workflow run the same tests and upload verified preview artifacts. Tagged releases use those checks to prepare a draft with the assets attached. Workflow artifacts are build outputs, not a user-facing GitHub Release.

The package smoke test runs the built executable with an empty data directory, checks setup routes and packaged assets, indexes a synthetic collection, changes the selected deck, and verifies the original collection is unchanged. It makes no model requests and saves a synthetic key in a temporary `.env` using the same credential store as the desktop app, including checking owner-only permissions. Test actual first-open behavior separately on the intended Mac configurations.

## Optional: Developer ID signing and Apple notarization

The default build uses an ad-hoc signature and has `-preview` in its filename. Label this status clearly when sharing. Direct recipients to the setup guide's per-app security approval steps; do not tell them to disable Gatekeeper or strip quarantine.

For a signed and notarized build, a maintainer needs an Apple Developer ID Application certificate in their signing keychain and a saved `notarytool` credential profile. Configure those using Apple's [Developer ID](https://developer.apple.com/developer-id/) and [notarization documentation](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution), then set the two names (these names themselves are not passwords):

```sh
export MACOS_CODESIGN_IDENTITY='Developer ID Application: Your Name (TEAMID)'
export MACOS_NOTARY_PROFILE='AnkiAgentNotary'
python packaging/build_macos.py --require-notarization
```

The builder signs the app, submits it to Apple, staples and validates the app's notarization ticket, creates the installer, signs and notarizes the DMG, and checks Gatekeeper assessment. `--require-notarization` fails before building if the signing configuration is absent. This flag selects the notarized build path; it does not prevent distributing a default preview build. Certificates and credentials are never copied into the app. The manifest explicitly records notarization status.

Test the installer on the intended Mac configurations before publishing it, and state the macOS versions actually checked. The workflows build previews and prepare release drafts; a maintainer publishes the draft. They do not provision signing credentials.
