"""Check the public URLs, search metadata and navigation in the built site."""
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urldefrag, urljoin, urlsplit
from xml.etree import ElementTree

from test_build import site


BASE = "https://ajy25.github.io/anki-agent/"


class Page(site.Links):
    def __init__(self, path):
        super().__init__()
        self.navigation = []
        self.canonical = []
        self.meta = {}
        self.title = ""
        self.schema = ""
        self.capture = None
        self.feed(path.read_text())
        self.close()

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attr = dict(attrs)
        if tag == "a" and "href" in attr:
            self.navigation.append(attr["href"])
        if tag == "link" and attr.get("rel") == "canonical":
            self.canonical.append(attr["href"])
        if tag == "meta":
            self.meta[attr.get("property") or attr.get("name")] = attr.get("content", "")
        if tag == "title":
            self.capture = "title"
        if tag == "script" and attr.get("type") == "application/ld+json":
            self.capture = "schema"

    def handle_data(self, data):
        if self.capture:
            setattr(self, self.capture, getattr(self, self.capture) + data)

    def handle_endtag(self, tag):
        if tag in ("title", "script"):
            self.capture = None


class DiscoveryTests(unittest.TestCase):
    def test_public_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            site.build(output, [])
            pages = {BASE + ("" if p.name == "index.html" else p.name): Page(p)
                     for p in output.glob("*.html")}
            sitemap = ElementTree.parse(output / "sitemap.xml")
            locations = sitemap.findall("s:url/s:loc", {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"})
            self.assertCountEqual([loc.text for loc in locations], pages.keys())
            self.assertEqual(json.loads(pages[BASE].schema)["url"], BASE)
            self.assertEqual(len({p.title for p in pages.values()}), len(pages))
            self.assertEqual(len({p.meta["description"] for p in pages.values()}), len(pages))
            linked = {urldefrag(urljoin(BASE, href)).url for href in pages[BASE].navigation}
            for url, page in pages.items():
                with self.subTest(url=url):
                    self.assertTrue(page.title.strip())
                    self.assertTrue(page.meta["description"].strip())
                    self.assertEqual(page.canonical, [url])
                    self.assertEqual(page.meta["og:url"], url)
                    self.assertNotIn("noindex", page.meta.get("robots", "").lower())
                    self.assertIn(url, linked)
                    for href in page.links:
                        target, fragment = urldefrag(urljoin(url, href))
                        if urlsplit(target).netloc != urlsplit(BASE).netloc:
                            continue
                        target = urlsplit(target)._replace(query="").geturl()
                        if target not in pages:
                            self.assertTrue(target.startswith(BASE), href)
                            self.assertTrue((output / target[len(BASE):]).is_file(), href)
                            continue
                        if fragment:
                            self.assertIn(fragment, pages[target].ids)
