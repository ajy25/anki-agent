# GitHub Pages website

The public site is **https://ajy25.github.io/anki-agent/**. It presents two independent products, Anki Agent MCP and Anki Agent Desktop. Keep both setup paths above the demo and the dated price comparison under Desktop pricing. The demo is a 30-second overview of MCP and Desktop.

The MCP source version comes from `VERSION`. Desktop uses the latest published Mac installer, which can have an earlier version. Keep the assistant setup prompt identical in the README and the MCP section of the site.

## Edit the site

- `site/public/index.html` — page content and layout.
- `site/public/style.css` — responsive styling.
- `site/public/demo.mp4` — a 30-second animated overview of Anki Agent MCP and Desktop.
- `site/public/demo-poster.jpg` and `demo.vtt` — a still from the video and scene captions.
- `site/DEMO.md` — video contents and update notes.
- `site/public/icon.svg` — app logo.
- `site/build.py` — dependency-free Python builder and internal-link checks.
- `site/test_build.py` — tests for public download selection and build validation.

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
