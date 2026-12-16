# Build and publish Mac downloads

This page is for maintainers. People installing the app should use the **[Mac setup guide](../docs/MAC_SETUP.md)**.

## Release preparation

The source version is **1.6.1**. The [download page](https://ajy25.github.io/anki-agent/#download) shows the latest published installer. A draft leaves that link unchanged.

Use [Mac release draft](../docs/CI_CD.md#prepare-a-release) on `main` with the version from `VERSION` prefixed by `v`. The workflow builds from the selected commit with pinned packages. Keep locally built previews separate. The Apple silicon preview has an ad-hoc signature and lacks Apple notarization.

Before publishing, verify the draft contains the matching DMG, ZIP and manifest. Check the [release notes](RELEASE_NOTES.md), then try a fresh install using the [Mac setup guide](../docs/MAC_SETUP.md). Check first-open prompts, profile selection, saved settings and a cited response. Test a single provider and both providers together. Check local numeric tag lookup with a sample collection. Record the macOS version and chip tested.

After publishing, refresh the [website](../docs/WEBSITE.md) and check the public download while signed out.

`dist/` is ignored by Git. Pushing the source code does **not** upload an installer. Attach the `.dmg` to a Release; do not commit API keys, `.env`, collections, or personal settings. A public download contains the app, not the maintainer's cards or credentials. Each recipient supplies their own key and deck.

## Build a standalone preview

Build on a Mac of the target architecture with Python 3.12:

```sh
python3 -m venv .venv-build
source .venv-build/bin/activate
python -m pip install -r packaging/requirements-macos.txt
python packaging/build_macos.py
```

On a host that cannot attach a disk image, add `--unmounted` to the build command. Use a fresh directory with `--output-dir` for each local preview.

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
