# Automated checks and releases

## What runs automatically

Every pull request and push to `main` runs **CI**:

An independent **MCP protocol and retrieval** job runs the installer on Linux
with a synthetic export, validates the generated client JSON, and runs the
retrieval, STDIO, HTTP and image-access checks. A separate Anki Python environment
tests tag-based deck moves, rollback and undo on disposable collections. The Mac
desktop tests do not require the optional MCP dependency.

The independent **Website checks** job also tests public download selection and the two assistant prompts, builds the static site and checks internal links and demo media files. The separate **Website** workflow deploys the site to GitHub Pages; see [website maintenance](WEBSITE.md).

1. **Tests (macOS):** installs the pinned Mac environment, checks dependencies and the version file, runs the Python suite, checks JavaScript syntax, and runs the browser tests.
2. **Mac installer:** runs only after the tests pass. Builds the Apple silicon app, verifies its signature, checks that private files are excluded, and smoke-tests the launcher, Settings menu, setup, indexing, deck changes, and read-only collection access with synthetic data. It then verifies the installer checksums, exact dependency versions and source revision and installs the local ZIP in a temporary folder with `install_desktop.py`.
3. The verified `.dmg`, app `.zip`, and JSON manifest are saved together as **Anki-Agent-macOS-arm64-preview** in the run's **Artifacts** for 14 days.

Open **[Actions → CI](https://github.com/ajy25/anki-agent/actions/workflows/ci.yml)** to inspect a run. Failed tests prevent the packaging job from running. A packaging or verification failure fails CI; it does not produce a release.

Release validation rejects local-only builds and mismatches against `packaging/requirements-macos.txt`. See the [local preview instructions](../packaging/README.md#build-a-standalone-preview) for testing with an existing environment.

The checks need no OpenRouter key, Anki profile, or signing credentials. Model calls are mocked and sample collections are generated in temporary folders. Python 3.12 and Node 24 are selected explicitly; Mac dependencies are pinned in `packaging/requirements-macos.txt`. The Mac package includes the OpenRouter client. OpenRouter tests exercise the real SDK with mock HTTP/SSE responses; the packaged smoke test also builds a synthetic semantic index and runs a hybrid query using mocked embeddings.

Older CI runs on the same branch or pull request are canceled when a newer run starts. Jobs have time limits and cache downloaded Python packages. The workflows run on GitHub-hosted machines, not a developer's Mac.

## Build on demand

Use **[Actions → Build Mac downloads](https://github.com/ajy25/anki-agent/actions/workflows/macos-build.yml) → Run workflow** to test and package a selected branch without making a release. It calls the same checks as CI, so the manual and automatic builds stay aligned.

Workflow artifacts require GitHub access and expire. Share a published **Release asset** with app users, rather than a workflow artifact or the source-code ZIP.

## Prepare a release

The release workflow creates an unpublished draft with a DMG, app ZIP and verification manifest. The two ways to start it are alternatives. Use one per version.

1. Merge the changes into `main`. Check the root `VERSION`, `CHANGELOG.md` and `packaging/RELEASE_NOTES.md` for the intended version. Verify CI passed for the intended commit.
2. Open [Actions → Mac release draft](https://github.com/ajy25/anki-agent/actions/workflows/release.yml). Select **Run workflow** on **main**. Enter the exact version with a leading `v`, such as `v1.7.1`. The draft targets the tested commit. It leaves tag creation for publication.
3. As an alternative, push an annotated tag matching `VERSION` at the verified commit. This makes the tag public immediately. It triggers the same draft workflow with `--verify-tag`.
4. The workflow validates the version, tests and builds the tagged or selected revision, and checks the downloaded files against the manifest and commit SHA. It stops on duplicate releases or drafts. A manual run also stops if the tag already exists.
5. Open [Releases](https://github.com/ajy25/anki-agent/releases). Check the draft target, notes and three assets. Test the DMG on a clean Apple silicon account and follow the [Desktop assistant guide](DESKTOP_INSTALL.md) to verify the ZIP and manifest before publication. A draft is visible only to people with the appropriate repository access.
6. When ready, publish the prerelease and run **Actions → Website → Run workflow** on **main**. Verify the public download and setup guide from a signed-out browser. Check that the version heading in `CHANGELOG.md` links to the published release and shows the intended date. Group entries under **Anki Agent MCP** and **Anki Agent Desktop**, omitting products that did not change.

The current automated workflow produces an Apple silicon preview with an ad-hoc signature. Apple notarization is not configured or required to create that preview. For the separate signed/notarized build path, see the [packaging instructions](../packaging/README.md#optional-developer-id-signing-and-apple-notarization).

## Permissions and maintenance

- Test and build jobs have read-only repository access. Only the final release-draft job receives `contents: write`, and its token is supplied only to the release command. Checkout does not persist Git credentials.
- Pull requests run through `pull_request`, with no inherited application or signing secrets. There is no privileged `pull_request_target` workflow.
- Actions are pinned to exact commit revisions. Dependabot proposes monthly updates for Actions and the pinned Mac dependencies; those proposals run through the same CI checks.
- To require green checks before merging, configure a GitHub rule for `main` requiring **Tests (macOS)**, **Mac installer**, and **Website checks**. Workflow files do not enable branch protection themselves; choose the repository's merge policy in **Settings → Rules → Rulesets** after the checks have appeared.
- CI smoke tests exercise saving and reading a synthetic key from the app-managed `.env`; they do not exercise real inference or every first-open security prompt. Test those user-facing steps before publishing a release.

## Run the checks locally

On an Apple silicon Mac, create a Python 3.12 environment, install `packaging/requirements-macos.txt`, and use Node 24 for the browser checks:

```sh
python -m pip check
python packaging/release_checks.py
DECK_PATH=/unused/collection.anki2 python -m unittest discover -s tests -v
node --check ankiagent/static/app.js
node --check ankiagent/static/setup.js
node --test tests/test_*_ui.cjs
python packaging/build_macos.py --output-dir /tmp/anki-agent-ci-dist
python packaging/release_checks.py --artifacts /tmp/anki-agent-ci-dist
```

Use a fresh output directory for each build; the release verifier rejects unexpected files, including older installers. To validate workflow edits locally, run [actionlint](https://github.com/rhysd/actionlint) against `.github/workflows/*.yml`.
