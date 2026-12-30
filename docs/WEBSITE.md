# GitHub Pages website

The public site is **https://ajy25.github.io/anki-agent/**. It presents two independent products, Anki Agent MCP and Anki Agent Desktop. Keep both setup paths above the demos and the dated price comparison under Desktop pricing. The MCP card links to the 60-second walkthrough at `#demo`. The Desktop card links to the 40-second Ambient Tutor walkthrough at `#ambient-demo`.

The MCP source version comes from `VERSION`. Desktop selects the highest published version with a valid Mac DMG, even if an older release was published later. For the same version it prefers the regular DMG and labels a `-preview.dmg` as a preview. Keep the MCP and Desktop prompts separate. Each should match its own README code block. The Desktop prompt also appears in the [assistant installation guide](DESKTOP_INSTALL.md). Test both copy buttons and the `#desktop-agent`, `#startup` and `#pricing` links on a narrow screen. Keep the Ambient explanation and review-only startup behavior consistent with the [Mac guide](MAC_SETUP.md).

Keep the [MCP comparison](../README.md#why-choose-anki-agent-mcp) and the homepage table at `#compare` in sync. Check the [AnkiMCP Server add-on documentation](https://github.com/ankimcp/anki-mcp-server-addon#readme) for [AnkiWeb 124672614](https://ankiweb.net/shared/info/124672614) and the [AnkiConnect API](https://github.com/FooSoft/anki-connect#anki-connect) before updating claims.

Before changing prices, check the linked OpenRouter model pages and the [Luna route data](https://openrouter.ai/api/v1/models/openai/gpt-6-luna/endpoints). Update the check date, [pricing guide](PRICING.md), README, website table and [fallback rates](DEVELOPMENT.md#openrouter-compatibility) together. Keep the one-request example distinct from a per-card estimate.

## Edit the site

- `site/public/index.html` — page content and layout.
- `site/public/style.css` — responsive styling.
- `site/public/demo.mp4` — four ways to use Anki Agent MCP in a study session.
- `site/public/demo-poster.jpg` and `demo.vtt` — a still from the video and scene captions.
- `site/public/ambient-tutor.mp4`, `ambient-tutor-poster.jpg` and `ambient-tutor.vtt` — the Ambient Tutor walkthrough, poster and captions.
- `site/DEMO.md` — video contents and update notes.
- `site/public/icon.svg` — app logo.
- `site/build.py` — dependency-free Python builder and internal-link checks.
- `site/test_build.py` — tests for public download selection, prompt consistency, pricing and build validation.

Run locally from the repository root:

```sh
python3 -m unittest discover -s site -p 'test_*.py' -v
python3 site/build.py
python3 -m http.server 8000 --directory build/site
```

Open **http://localhost:8000**. A local build without release metadata shows the upcoming-download state. To preview an available download, save the public releases API response to a JSON file and pass `--releases /path/to/releases.json` to the builder.

## Deployment and downloads

The **Website** workflow builds and deploys changes to `site/`, `VERSION`, or its workflow on `main`. After publishing, editing, or deleting a release, refresh its download link using **Actions → Website → Run workflow** on **main**. Deployments run from `main`, as required by the Pages environment; release tags do not deploy directly.

GitHub Pages must use **GitHub Actions** as its publishing source. The workflow uploads only `build/site`; app code, credentials, Anki data, and local installers are not part of the site. Pages deployment uses GitHub's temporary deployment token, without a personal token or custom domain.

The builder reads GitHub's release metadata during deployment. It selects the newest published release with a matching Apple silicon DMG, including public pre-releases and excluding drafts. The tag, asset filename and URL must agree. Incomplete uploads are skipped. Before a public installer exists, the button links to the Releases page. Once an installer is published, it links directly to that asset. The release status, download version, and setup text follow the published installer metadata. Rebuild the site after publishing a new release to refresh them. No GitHub API request or token is needed in a visitor's browser.

Website checks also run in CI for pull requests and pushes to `main`. They verify internal anchors, relative asset paths, demo media, and release selection. The setup prompt, links and video controls work without JavaScript. A small script adds clipboard copying and opens linked FAQ sections. The page uses relative paths so it works under GitHub Pages' `/anki-agent/` project path.
