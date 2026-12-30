"""Checks for the package submitted through the AnkiWeb add-on form."""
from io import BytesIO
import json
from pathlib import Path
import unittest
from zipfile import ZipFile

from ankiagent.addon_package import ADDON_ID, addon_package

ROOT = Path(__file__).resolve().parents[1]


class AnkiWebTests(unittest.TestCase):
    def test_web_package_contains_only_release_code_and_license(self):
        data = addon_package(ankiweb=True)
        self.assertEqual(data, addon_package(ankiweb=True))
        with ZipFile(BytesIO(data)) as web, ZipFile(BytesIO(addon_package())) as manual:
            self.assertIsNone(web.testzip())
            self.assertCountEqual(web.namelist(), [
                "manifest.json", "LICENSE", "__init__.py", "live.py", "live_addon.py",
                "native_moves.py", "native_material.py", "native_workspace.py",
            ])
            self.assertEqual(web.read("LICENSE"), (ROOT / "LICENSE").read_bytes())
            for name in web.namelist():
                if name.endswith(".py"):
                    self.assertEqual(web.read(name), manual.read(name))
                    compile(web.read(name), name, "exec")
            manifest = json.loads(web.read("manifest.json"))
            self.assertEqual(manifest["human_version"], (ROOT / "VERSION").read_text().strip())
            self.assertEqual(manifest["conflicts"], [ADDON_ID])
            self.assertNotEqual(manifest["package"], ADDON_ID)
            self.assertEqual(manifest["min_point_version"], 250904)
            self.assertNotIn("conflicts", json.loads(manual.read("manifest.json")))
