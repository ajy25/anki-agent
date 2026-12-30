"""Check public download selection and project-site paths before deployment."""
import html
import importlib.util
import re
import runpy
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("site_build", Path(__file__).with_name("build.py"))
site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(site)


def release(version="1.3.1", date="2026-11-07T12:00:00Z", **extra):
    name = f"Anki-Agent-{version}-macOS-arm64-preview.dmg"
    return {"published_at": date, "draft": False, "tag_name": f"v{version}",
            "assets": [{"name": name, "browser_download_url":
                f"https://github.com/ajy25/anki-agent/releases/download/v{version}/{name}"}], **extra}


class SiteBuildTests(unittest.TestCase):
    def test_prereleases_can_be_downloaded_but_drafts_cannot(self):
        preview = release(prerelease=True)
        self.assertEqual(site.select_download([preview])["version"], "1.3.1")
        self.assertIsNone(site.select_download([release(draft=True)]))

    def test_latest_published_mac_installer_wins(self):
        older = release("1.3.1", "2026-11-06T12:00:00Z")
        newer = release("1.3.2")
        self.assertEqual(site.select_download([older, newer])["version"], "1.3.2")
        newer["assets"] = []
        self.assertEqual(site.select_download([newer, older])["version"], "1.3.1")

    def test_numeric_version_and_non_preview_preference(self):
        preview = release("1.10.0", "2026-11-06T12:00:00Z")
        final = {k: v.replace("-preview", "") for k, v in preview["assets"][0].items()}
        preview["assets"].append(final)
        releases = [release("1.9.0"), preview]
        self.assertEqual(site.select_download(releases)["url"], final["browser_download_url"])
        with tempfile.TemporaryDirectory() as temporary:
            site.build(Path(temporary), releases)
            self.assertNotIn("Mac preview", (Path(temporary) / "index.html").read_text())

    def test_foreign_or_mismatched_download_urls_are_rejected(self):
        for url in ("javascript:alert(1)", "https://other.example/app.dmg",
                    "https://github.com/other/repo/releases/download/v1/app.dmg",
                    "https://github.com/ajy25/anki-agent/releases/download/v1/wrong.dmg"):
            item = release()
            item["assets"][0]["browser_download_url"] = url
            with self.subTest(url=url):
                self.assertIsNone(site.select_download([item]))

    def test_pending_and_available_pages_build_with_valid_local_links(self):
        for releases, text in (([], "View releases"),
                               ([release()], "Download for Mac")):
            with self.subTest(releases=bool(releases)), tempfile.TemporaryDirectory() as temporary:
                site.build(Path(temporary), releases)
                page = (Path(temporary) / "index.html").read_text()
                self.assertIn(text, page)
                self.assertTrue((Path(temporary) / ".nojekyll").exists())
                self.assertNotIn("__DOWNLOAD_URL__", page)

    def test_new_features_do_not_mislabel_the_existing_download(self):
        for releases, upcoming in (([release()], True), ([release("1.4.0", draft=True), release()], True),
                                    ([release("1.4.0")], True), ([release("1.5.0")], False), ([release("1.7.0")], False)):
            with self.subTest(upcoming=upcoming), tempfile.TemporaryDirectory() as temporary:
                site.build(Path(temporary), releases)
                page = (Path(temporary) / "index.html").read_text()
                self.assertEqual("Requires Desktop 1.5.0 or later." in page, upcoming)
                self.assertEqual("Available in the current download." in page, not upcoming)
                self.assertIn("Version " + site.select_download(releases)["version"], page)
                if upcoming:
                    self.assertNotIn("/releases/download/v1.5.0/", page)
                else:
                    self.assertIn("Add your OpenRouter key", page)

    def test_draft_and_incomplete_assets_keep_previous_download(self):
        old = release("1.4.0")
        incomplete = release("1.5.0")
        incomplete["assets"][0]["state"] = "starter"
        for candidate in (release("1.5.0", draft=True), release("1.5.0", tag_name="v1.4.0"), incomplete):
            with self.subTest(candidate=candidate), tempfile.TemporaryDirectory() as temporary:
                site.build(Path(temporary), [candidate, old])
                page = (Path(temporary) / "index.html").read_text()
                self.assertIn("/releases/download/v1.4.0/", page)
                self.assertNotIn("/releases/download/v1.5.0/", page)
                self.assertIn('href="#mcp"', page)
                self.assertIn("docs/MCP.md", page)

    def test_independent_product_versions_and_install_paths(self):
        source_version = (site.ROOT / "VERSION").read_text().strip()
        with tempfile.TemporaryDirectory() as temporary:
            site.build(Path(temporary), [release("1.5.1"), release("1.6.0", draft=True)])
            page = (Path(temporary) / "index.html").read_text()
            mcp = page.split('id="server-title">', 1)[1].split("</section>", 1)[0]
            desktop = page.split('id="desktop-title">', 1)[1].split("</section>", 1)[0]
            self.assertIn("Anki Agent MCP", mcp)
            self.assertIn(f"Source version {source_version}", mcp)
            self.assertIn('href="#mcp"', mcp)
            self.assertNotIn(".dmg", mcp)
            self.assertIn("Anki Agent Desktop", desktop)
            self.assertIn("Version 1.5.1", desktop)
            self.assertIn("/releases/download/v1.5.1/", desktop)
            self.assertNotIn("/releases/download/v1.6.0/", page)

    def test_mcp_comparison_matches_readme(self):
        readme = (site.ROOT / "README.md").read_text()
        section = readme.split("### Why choose Anki Agent MCP?", 1)[1].split("\n### ", 1)[0]
        rows = [line.strip("|").split("|") for line in section.splitlines() if line.startswith("|")]
        self.assertGreaterEqual(len(rows), 3)
        del rows[1]  # Markdown header separator
        expected = [[re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", cell.strip().replace("**", ""))
                     for cell in row] for row in rows]
        with tempfile.TemporaryDirectory() as tmp:
            site.build(Path(tmp), [release("1.7.1")])
            page = (Path(tmp) / "index.html").read_text()
        comparison = page.split('id="compare"', 1)[1].split("</section>", 1)[0]
        actual = [[html.unescape(re.sub("<[^>]+>", "", cell))
                   for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
                  for row in re.findall("<tr>(.*?)</tr>", comparison, re.S)]
        self.assertEqual(actual, expected)
        self.assertIn('href="https://ankiweb.net/shared/info/124672614"', comparison)
        self.assertIn('href="https://github.com/ankimcp/anki-mcp-server-addon#readme"', comparison)
        self.assertEqual(comparison.count('scope="col"'), 4)
        self.assertEqual(comparison.count('scope="row"'), len(rows) - 1)
        for url in re.findall(r"\]\((https://[^)]+)\)", section):
            self.assertIn(f'href="{url}"', comparison)

    def test_ankiweb_install_code_matches_public_listing(self):
        code = "1115347001"
        url = f"https://ankiweb.net/shared/info/{code}"
        with tempfile.TemporaryDirectory() as tmp:
            site.build(Path(tmp), [release("1.8.0")])
            for name in ("index.html", "anki-mcp-server.html", "anki-ai-tutor.html"):
                page = (Path(tmp) / name).read_text()
                self.assertIn(f'href="{url}"', page, name)
                self.assertIn(f"<code>{code}</code>", page, name)
                self.assertIn("Get Add-ons", page, name)
        for name in ("README.md", "AGENTS.md", "docs/LIVE.md", "docs/MCP.md",
                     "docs/MAC_SETUP.md", "docs/DESKTOP_INSTALL.md"):
            guide = (site.ROOT / name).read_text()
            self.assertIn(url, guide, name)
            self.assertIn("Get Add-ons", guide, name)

    def test_agent_setup_prompt_matches_readme(self):
        readme = (site.ROOT / "README.md").read_text()
        page = (site.ROOT / "site/public/index.html").read_text()
        prompt = re.search(r'<blockquote id="install-prompt">(.*?)</blockquote>', page, re.S)[1]
        for instruction in ("full repo", "Never download individual Python files", "install_mcp.py",
                            "guarded writes enabled", "collection_status", "Leave my cards unchanged",
                            "Offer Live", "exact path", "client restart", "get_reviewer_state"):
            self.assertIn(instruction, prompt)
        self.assertIn("docs/MCP.md", prompt)
        self.assertIn(f"```text\n{prompt}\n```", readme)

    def test_desktop_prompt_matches_the_user_and_agent_guides(self):
        page = (site.ROOT / "site/public/index.html").read_text()
        prompt = re.search(r'<blockquote id="desktop-install-prompt">(.*?)</blockquote>', page, re.S)[1]
        self.assertIn('href="#desktop-agent"', page)
        for instruction in ("Desktop", "docs/DESKTOP_INSTALL.md", "install_desktop.py", "--destination",
                            "Ask where to install", "Verify the download",
                            "OpenRouter key in Setup", "Ambient Tutor", "semantic search",
                            "without paid requests"):
            self.assertIn(instruction, prompt)
        self.assertNotIn("install_mcp.py", prompt)
        for path in ("README.md", "docs/DESKTOP_INSTALL.md"):
            self.assertIn(f"```text\n{prompt}\n```", (site.ROOT / path).read_text())
        self.assertIn("docs/DESKTOP_INSTALL.md", (site.ROOT / "AGENTS.md").read_text())

    def test_optional_features_follow_the_published_download(self):
        for releases, base, lookahead in (
            ([], False, False),
            ([release("1.6.1"), release("1.7.0", draft=True)], False, False),
            ([release("1.7.0", prerelease=True), release("1.7.1", draft=True)], True, False),
            ([release("1.7.1", prerelease=True)], True, True),
            ([release("1.10.0")], True, True),
        ):
            with self.subTest(releases=releases), tempfile.TemporaryDirectory() as temporary:
                site.build(Path(temporary), releases)
                page = (Path(temporary) / "index.html").read_text()
                self.assertEqual("This download includes the features" in page, lookahead)
                self.assertEqual("These options require Desktop 1.7.0" in page, not base)
                self.assertEqual("require Desktop 1.7.1" in page, not lookahead)
                if base and not lookahead:
                    self.assertIn("/releases/download/v1.7.0/", page)
                    self.assertNotIn("/releases/download/v1.7.1/", page)

    def test_published_setup_matches_the_review_and_startup_guides(self):
        with tempfile.TemporaryDirectory() as temporary:
            site.build(Path(temporary), [release("1.7.1", prerelease=True)])
            page = (Path(temporary) / "index.html").read_text()
            self.assertIn('id="startup"', page)
            for text in (page, (site.ROOT / "README.md").read_text(),
                         (site.ROOT / "docs/MAC_SETUP.md").read_text()):
                self.assertIn("Tell them apart", text)
                self.assertIn("several", text)
                self.assertIn("Refresh deck", text)
                self.assertIn("150 words", text)

    def test_standard_prices_match_desktop_and_pricing_guide(self):
        page = (site.ROOT / "site/public/index.html").read_text()
        guide = (site.ROOT / "docs/PRICING.md").read_text()
        # This module uses only the standard library. Site CI has no app dependencies.
        rates = runpy.run_path(str(site.ROOT / "ankiagent/tutor_usage.py"))["RATES"]
        for model, (base, output, cached) in rates.items():
            with self.subTest(model=model):
                url = "https://openrouter.ai/" + model
                row = next(line for line in page.splitlines() if url in line)
                prices = [float(v) for v in re.findall(r"<td>\$([\d.]+)</td>", row)]
                self.assertEqual(prices, [base, cached, output])
                line = next(line for line in guide.splitlines() if url in line)
                self.assertEqual([float(v) for v in re.findall(r"\$([\d.]+)", line)], prices)
        self.assertIn("docs/PRICING.md", page)

    def test_both_demos_have_players_and_readme_links(self):
        readme = (site.ROOT / "README.md").read_text()
        demos = readme.partition("## Demos")[2].partition("\n## ")[0]
        attachments = re.findall(r"https://github.com/user-attachments/assets/[\da-f-]+", demos)
        self.assertGreaterEqual(len(set(attachments)), 2)
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            site.build(output, [release("1.7.1")])
            page = (output / "index.html").read_text()
            for anchor, name in (("demo", "demo"), ("ambient-demo", "ambient-tutor")):
                with self.subTest(anchor=anchor):
                    self.assertIn(f"https://ajy25.github.io/anki-agent/#{anchor}", demos)
                    self.assertIn(f'href="#{anchor}"', page)
                    player = page.split(f'<figure id="{anchor}">', 1)[1].split("</figure>", 1)[0]
                    self.assertIn("<video controls", player)
                    self.assertIn(f'poster="{name}-poster.jpg', player)
                    self.assertIn(f'<source src="{name}.mp4', player)
                    self.assertIn(f'<track kind="captions" src="{name}.vtt', player)
                    with (output / f"{name}.mp4").open("rb") as video:
                        self.assertEqual(video.read(8)[4:], b"ftyp")
                    self.assertTrue((output / f"{name}.vtt").read_text().startswith("WEBVTT"))

    def test_missing_assets_and_anchors_fail_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            for link in ("missing.css", "#missing", "/style.css"):
                (output / "index.html").write_text(f'<a href="{link}">Link</a>')
                with self.subTest(link=link), self.assertRaises(ValueError):
                    site.check_site(output)


if __name__ == "__main__":
    unittest.main()
